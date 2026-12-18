"""Non-blocking desktop OSD notifications for DPI stage, profile, and plate switches."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Protocol

from dbus_next.aio.message_bus import MessageBus
from dbus_next.constants import MessageType
from dbus_next.message import Message
from dbus_next.signature import Variant

from naga_control.domain.hardware import HardwareState
from naga_control.domain.profiles import Configuration

logger = logging.getLogger(__name__)


class OsdNotifier(Protocol):
    def notify(self, category: str, summary: str, body: str) -> None: ...


def format_profile_notification(display_name: str, plate_layout: int) -> tuple[str, str]:
    return "Naga Profile", f"{display_name} ({plate_layout}-button plate)"


def format_dpi_notification(state: HardwareState) -> tuple[str, str] | None:
    if state.dpi is None or state.active_dpi_stage is None:
        return None
    dpi_text = (
        f"{state.dpi.x} DPI" if state.dpi.x == state.dpi.y else f"{state.dpi.x} x {state.dpi.y} DPI"
    )
    return "Naga DPI", f"Stage {state.active_dpi_stage}: {dpi_text}"


def format_plate_notification(plate_layout: int) -> tuple[str, str]:
    return "Naga Side Plate", f"{plate_layout}-button plate attached"


def notify_dpi_change(
    notifier: OsdNotifier | None, prev: HardwareState | None, current: HardwareState
) -> None:
    if notifier is None or prev is None:
        return
    if (prev.active_dpi_stage, prev.dpi) == (current.active_dpi_stage, current.dpi):
        return
    if (msg := format_dpi_notification(current)) is not None:
        notifier.notify("dpi", msg[0], msg[1])


def notify_profile_or_plate(
    notifier: OsdNotifier | None,
    config: Configuration,
    *,
    profile_changed: bool,
    plate_layout: int,
) -> None:
    if notifier is None:
        return
    if profile_changed:
        prof = config.profile(config.active_profile)
        summary, body = format_profile_notification(prof.display_name, prof.plate_layout)
        notifier.notify("profile", summary, body)
        return
    summary, body = format_plate_notification(plate_layout)
    notifier.notify("plate", summary, body)


class LowBatteryAlertTracker:
    """Emit one low-battery OSD warning with hysteresis until charged or recovered."""

    def __init__(self) -> None:
        self._alerted = False

    def check(
        self,
        notifier: OsdNotifier | None,
        state: HardwareState | None,
        config: Configuration | None,
    ) -> None:
        if (
            notifier is None
            or state is None
            or state.status != "available"
            or state.battery_percent is None
            or config is None
        ):
            return
        threshold = config.profile(config.active_profile).power.low_battery_threshold
        if state.charging or threshold <= 0 or state.battery_percent >= threshold + 5:
            self._alerted = False
            return
        if not self._alerted and state.battery_percent <= threshold:
            self._alerted = True
            notifier.notify(
                "battery",
                "Naga Low Battery",
                f"Battery at {round(state.battery_percent)}% (warning threshold {threshold}%)",
            )


class DesktopNotifier:
    """Send transient freedesktop notifications over D-Bus without blocking remapping."""

    def __init__(self, expire_timeout_ms: int = 1800) -> None:
        self._expire_timeout_ms = expire_timeout_ms
        self._replaces_id: dict[str, int] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._bus: MessageBus | None = None

    def notify(self, category: str, summary: str, body: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._send(category, summary, body))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(self, category: str, summary: str, body: str) -> None:
        try:
            if self._bus is None or not self._bus.connected:
                self._bus = await MessageBus().connect()
            msg = Message(
                destination="org.freedesktop.Notifications",
                path="/org/freedesktop/Notifications",
                interface="org.freedesktop.Notifications",
                member="Notify",
                signature="susssasa{sv}i",
                body=[
                    "Naga Control",
                    self._replaces_id.get(category, 0),
                    "input-mouse",
                    summary,
                    body,
                    [],
                    {"transient": Variant("b", True)},
                    self._expire_timeout_ms,
                ],
            )
            reply = await self._bus.call(msg)
            if reply is not None and reply.message_type == MessageType.METHOD_RETURN and reply.body:
                self._replaces_id[category] = int(reply.body[0])
        except Exception as exc:
            logger.debug("OSD notification failed (%s): %s", category, exc)

    async def close(self) -> None:
        for task in tuple(self._tasks):
            task.cancel()
        self._tasks.clear()
        bus, self._bus = self._bus, None
        if bus is not None:
            with contextlib.suppress(Exception):
                bus.disconnect()
