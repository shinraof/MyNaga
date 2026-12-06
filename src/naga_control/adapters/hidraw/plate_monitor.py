"""Live hidraw monitor for Naga V3 Pro magnetic side-plate swap reports."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from importlib import import_module
from typing import Protocol, cast

from naga_control.adapters.evdev.discovery import PRODUCT_TRANSPORTS, VENDOR_ID, UdevContext
from naga_control.domain.profiles import LogicalControlId, PlateLayout

logger = logging.getLogger(__name__)

PLATE_EVENT_INTERFACE = "01"
PLATE_EVENT_REPORT_ID = 0x05
PLATE_EVENT_TYPE = 0x0E
PLATE_EVENT_CODES: dict[int, PlateLayout | None] = {
    0x00: None,
    0x01: 2,
    0x03: 12,
    0x04: 6,
}
VENDOR_KEY_REPORT_ID = 0x04
VENDOR_KEY_CODES: dict[int, LogicalControlId] = {
    0x20: "dpi_up",
    0x21: "dpi_down",
    0x50: "profile_button",
    0x54: "top_front",
    0x59: "ring_finger",
    0xD2: "top_rear",
}


class PlateEventService(Protocol):
    async def handle_plate_attached(
        self, plate_layout: PlateLayout, *, allow_profile_switch: bool = True
    ) -> int | None: ...


def parse_vendor_key_report(data: bytes) -> set[LogicalControlId] | None:
    """Return pressed vendor controls for Report ID 0x04, or ``None`` for other reports."""
    if len(data) < 2 or data[0] != VENDOR_KEY_REPORT_ID:
        return None
    return {VENDOR_KEY_CODES[b] for b in data[1:] if b in VENDOR_KEY_CODES}


def parse_plate_event(data: bytes) -> tuple[bool, PlateLayout | None]:
    """Return ``(True, plate_layout_or_None)`` for a plate-swap report, else ``(False, None)``."""
    if len(data) < 3 or data[0] != PLATE_EVENT_REPORT_ID or data[1] != PLATE_EVENT_TYPE:
        return False, None
    code = data[2]
    if code not in PLATE_EVENT_CODES:
        return False, None
    return True, PLATE_EVENT_CODES[code]


def discover_plate_event_hidraw_paths(context: UdevContext | None = None) -> tuple[str, ...]:
    """Return interface-01 ``/dev/hidraw*`` nodes for connected Naga V3 Pro devices."""
    if context is None:
        context_factory = cast("type[UdevContext]", import_module("pyudev").Context)
        active_context = context_factory()
    else:
        active_context = context

    paths: list[str] = []
    for device in active_context.list_devices(subsystem="hidraw"):
        node = device.device_node
        if not node or not device.is_initialized:
            continue
        usb_device = device.find_parent("usb", "usb_device")
        usb_interface = device.find_parent("usb", "usb_interface")
        if usb_device is None or usb_interface is None:
            continue
        vid = _text(usb_device.attributes.get("idVendor"))
        pid = _text(usb_device.attributes.get("idProduct"))
        iface = _text(usb_interface.attributes.get("bInterfaceNumber"))
        if vid is None or pid is None or iface is None:
            continue
        if (
            vid.lower().zfill(4) == VENDOR_ID
            and pid.lower().zfill(4) in PRODUCT_TRANSPORTS
            and iface.lower().zfill(2) == PLATE_EVENT_INTERFACE
        ):
            paths.append(node)
    return tuple(sorted(set(paths)))


class HidrawPlateMonitor:
    """Watch interface-01 hidraw interrupt reports and update plate/profile state."""

    def __init__(self, service: PlateEventService, *, poll_interval_s: float = 2.0) -> None:
        self._service = service
        self._poll_interval_s = poll_interval_s
        self._pinned = False
        self._held_vendor_controls: set[LogicalControlId] = set()
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    @property
    def pinned(self) -> bool:
        return self._pinned

    def set_pinned(self, pinned: bool) -> None:
        self._pinned = pinned

    def _handle_vendor_report(self, data: bytes) -> bool:
        pressed = parse_vendor_key_report(data)
        if pressed is None:
            return False
        handler = getattr(self._service, "handle_vendor_control", None)
        newly_pressed = pressed - self._held_vendor_controls
        released = self._held_vendor_controls - pressed
        self._held_vendor_controls = pressed
        if callable(handler):
            for cid in newly_pressed:
                handler(cid, 1)
            for cid in released:
                handler(cid, 0)
        return bool(newly_pressed or released)

    async def handle_report(self, data: bytes) -> bool:
        if parse_vendor_key_report(data) is not None:
            return self._handle_vendor_report(data)
        matched, layout = parse_plate_event(data)
        if not matched or layout is None:
            return False
        await self._service.handle_plate_attached(
            layout, allow_profile_switch=not self._pinned
        )
        return True

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _run_loop(self) -> None:
        loop = asyncio.get_running_loop()
        fds: dict[int, str] = {}
        try:
            while not self._stop.is_set():
                if not fds:
                    self._open_discovered(loop, fds)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self._poll_interval_s)
                except TimeoutError:
                    if not fds:
                        continue
        finally:
            self._close_all(loop, fds)

    def _open_discovered(self, loop: asyncio.AbstractEventLoop, fds: dict[int, str]) -> None:
        for path in discover_plate_event_hidraw_paths():
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as exc:
                logger.debug("Could not open plate hidraw %s: %s", path, exc)
                continue
            fds[fd] = path
            loop.add_reader(fd, self._on_readable, loop, fds, fd)

    def _on_readable(
        self, loop: asyncio.AbstractEventLoop, fds: dict[int, str], fd: int
    ) -> None:
        try:
            data = os.read(fd, 64)
        except BlockingIOError:
            return
        except OSError:
            self._close_fd(loop, fds, fd)
            return
        if not data:
            self._close_fd(loop, fds, fd)
            return
        if parse_vendor_key_report(data) is not None:
            self._handle_vendor_report(data)
            return
        matched, layout = parse_plate_event(data)
        if matched and layout is not None:
            task = asyncio.create_task(self._dispatch_plate(layout))
            task.add_done_callback(_consume_task_error)

    async def _dispatch_plate(self, layout: PlateLayout) -> None:
        await self._service.handle_plate_attached(
            layout, allow_profile_switch=not self._pinned
        )

    @staticmethod
    def _close_fd(loop: asyncio.AbstractEventLoop, fds: dict[int, str], fd: int) -> None:
        fds.pop(fd, None)
        with contextlib.suppress(Exception):
            loop.remove_reader(fd)
        with contextlib.suppress(OSError):
            os.close(fd)

    def _close_all(self, loop: asyncio.AbstractEventLoop, fds: dict[int, str]) -> None:
        for fd in list(fds):
            self._close_fd(loop, fds, fd)


def _consume_task_error(task: asyncio.Task[None]) -> None:
    if not task.cancelled():
        exc = task.exception()
        if exc is not None:
            logger.warning("Plate swap handling failed", exc_info=exc)


def _text(value: object) -> str | None:
    if isinstance(value, bytes):
        return value.decode("ascii", errors="replace")
    if isinstance(value, str):
        return value
    return None
