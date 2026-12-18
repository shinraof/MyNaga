"""Synapse-standard live macro recorder (keyboard + mouse clicks + delays only)."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from importlib import import_module
from typing import Protocol, cast

from naga_control.adapters.uinput.keyboard import (
    VIRTUAL_KEYBOARD_NAME,
    resolve_key_codes,
)
from naga_control.adapters.uinput.mouse import VIRTUAL_MOUSE_NAME
from naga_control.domain.macros import (
    DelayStep,
    KeyStep,
    MacroDefinition,
    MacroStep,
    MouseButtonStep,
    MouseMoveStep,
)

logger = logging.getLogger(__name__)

EV_KEY = 1
EV_REL = 2
REL_X = 0
REL_Y = 1
_MOVE_COALESCE_NS = 16_000_000
_MAX_MOVE_DELTA = 10_000
_MAX_STEPS = 1000
_MAX_DELAY_MS = 60_000


def resolve_mouse_button_codes(ecodes: object) -> dict[int, str]:
    """Map evdev mouse button codes (including side/extra aliases) to domain button names."""
    mapping: dict[int, str] = {}
    candidates = (
        ("BTN_LEFT", "left"),
        ("BTN_RIGHT", "right"),
        ("BTN_MIDDLE", "middle"),
        ("BTN_BACK", "back"),
        ("BTN_SIDE", "back"),
        ("BTN_FORWARD", "forward"),
        ("BTN_EXTRA", "forward"),
    )
    for attr, token in candidates:
        code = getattr(ecodes, attr, None)
        if isinstance(code, int):
            mapping[code] = token
    return mapping


class MacroRecorder:
    """Record EV_KEY keyboard and mouse click transitions with inter-event delays."""

    def __init__(
        self,
        key_code_map: Mapping[int, str] | None = None,
        mouse_code_map: Mapping[int, str] | None = None,
    ) -> None:
        if key_code_map is None or mouse_code_map is None:
            ecodes = import_module("evdev.ecodes")
            if key_code_map is None:
                key_code_map = {code: token for token, code in resolve_key_codes(ecodes).items()}
            if mouse_code_map is None:
                mouse_code_map = resolve_mouse_button_codes(ecodes)
        self._key_codes = dict(key_code_map)
        self._mouse_codes = dict(mouse_code_map)
        self._recording = False
        self._record_mouse_move = False
        self._steps: list[MacroStep] = []
        self._last_event_ns: int | None = None
        self._pending_dx = 0
        self._pending_dy = 0
        self._pending_move_ns: int | None = None
        self._held: list[tuple[str, str]] = []

    @property
    def recording(self) -> bool:
        return self._recording

    def start(self, *, record_mouse_move: bool = False) -> None:
        self._recording = True
        self._record_mouse_move = record_mouse_move
        self._steps.clear()
        self._last_event_ns = None
        self._pending_dx = 0
        self._pending_dy = 0
        self._pending_move_ns = None
        self._held.clear()

    def _flush_pending_move(self) -> None:
        dx, dy, move_ns = self._pending_dx, self._pending_dy, self._pending_move_ns
        self._pending_dx = 0
        self._pending_dy = 0
        self._pending_move_ns = None
        if move_ns is None or (dx == 0 and dy == 0) or len(self._steps) >= _MAX_STEPS:
            return
        if self._last_event_ns is not None and len(self._steps) + 1 < _MAX_STEPS:
            delay_ms = (move_ns - self._last_event_ns) // 1_000_000
            if delay_ms >= 1:
                self._steps.append(DelayStep(min(delay_ms, _MAX_DELAY_MS)))
        self._last_event_ns = move_ns
        clamped_dx = max(-_MAX_MOVE_DELTA, min(_MAX_MOVE_DELTA, dx))
        clamped_dy = max(-_MAX_MOVE_DELTA, min(_MAX_MOVE_DELTA, dy))
        self._steps.append(MouseMoveStep(clamped_dx, clamped_dy))

    def feed_event(self, event_type: int, code: int, value: int, timestamp_ns: int) -> None:
        if not self._recording:
            return
        if (
            self._record_mouse_move
            and event_type == EV_REL
            and code in {REL_X, REL_Y}
            and value != 0
        ):
            if (
                self._pending_move_ns is not None
                and timestamp_ns - self._pending_move_ns >= _MOVE_COALESCE_NS
            ):
                self._flush_pending_move()
            if self._pending_move_ns is None:
                self._pending_move_ns = timestamp_ns
            if code == REL_X:
                self._pending_dx = max(
                    -_MAX_MOVE_DELTA, min(_MAX_MOVE_DELTA, self._pending_dx + value)
                )
            else:
                self._pending_dy = max(
                    -_MAX_MOVE_DELTA, min(_MAX_MOVE_DELTA, self._pending_dy + value)
                )
            return
        if event_type != EV_KEY or value not in {0, 1}:
            return
        if len(self._steps) >= _MAX_STEPS:
            return
        pressed = value == 1
        step: MacroStep | None = None
        kind_token: tuple[str, str] | None = None
        if code in self._key_codes:
            token = self._key_codes[code]
            step = KeyStep(token, pressed)
            kind_token = ("key", token)
        elif code in self._mouse_codes:
            button = self._mouse_codes[code]
            step = MouseButtonStep(button, pressed)
            kind_token = ("mouse", button)
        if step is None or kind_token is None:
            return

        self._flush_pending_move()
        if len(self._steps) >= _MAX_STEPS:
            return
        if self._last_event_ns is not None and len(self._steps) + 1 < _MAX_STEPS:
            delay_ms = (timestamp_ns - self._last_event_ns) // 1_000_000
            if delay_ms >= 1:
                self._steps.append(DelayStep(min(delay_ms, _MAX_DELAY_MS)))
        self._last_event_ns = timestamp_ns
        self._steps.append(step)
        self._track_held(kind_token, pressed)

    def stop(self, display_name: str = "Recorded Macro") -> MacroDefinition | None:
        if not self._recording:
            return None
        self._flush_pending_move()
        self._recording = False
        while self._held and len(self._steps) < _MAX_STEPS:
            kind, token = self._held.pop()
            if kind == "key":
                self._steps.append(KeyStep(token, False))
            else:
                self._steps.append(MouseButtonStep(token, False))
        self._held.clear()
        if not self._steps:
            return None
        return MacroDefinition(display_name=display_name, steps=tuple(self._steps))

    def _track_held(self, item: tuple[str, str], pressed: bool) -> None:
        if pressed:
            self._held.append(item)
            return
        for index in range(len(self._held) - 1, -1, -1):
            if self._held[index] == item:
                del self._held[index]
                return


class _RawEvent(Protocol):
    sec: int
    usec: int
    type: int
    code: int
    value: int


class _ReadableInputDevice(Protocol):
    name: str

    def async_read_loop(self) -> AsyncIterator[_RawEvent]: ...

    def close(self) -> None: ...


class EvdevMacroRecorderSession:
    """Passive non-grabbing evdev listener feeding MacroRecorder."""

    def __init__(
        self,
        recorder: MacroRecorder | None = None,
        *,
        device_lister: Callable[[], list[_ReadableInputDevice]] | None = None,
    ) -> None:
        self._recorder = recorder or MacroRecorder()
        self._device_lister = device_lister or _default_input_devices
        self._devices: list[_ReadableInputDevice] = []
        self._tasks: list[asyncio.Task[None]] = []

    @property
    def recording(self) -> bool:
        return self._recorder.recording

    async def begin(self, *, record_mouse_move: bool = False) -> bool:
        if self._recorder.recording:
            return True
        if record_mouse_move:
            self._recorder.start(record_mouse_move=True)
        else:
            self._recorder.start()
        self._devices = [
            dev
            for dev in self._device_lister()
            if getattr(dev, "name", "") not in {VIRTUAL_KEYBOARD_NAME, VIRTUAL_MOUSE_NAME}
        ]
        self._tasks = [asyncio.create_task(self._read_device(dev)) for dev in self._devices]
        return True

    async def end(self, display_name: str = "Recorded Macro") -> MacroDefinition | None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for dev in self._devices:
            with contextlib.suppress(Exception):
                dev.close()
        self._devices.clear()
        return self._recorder.stop(display_name=display_name)

    async def _read_device(self, device: _ReadableInputDevice) -> None:
        try:
            async for event in device.async_read_loop():
                timestamp_ns = int(event.sec) * 1_000_000_000 + int(event.usec) * 1_000
                self._recorder.feed_event(
                    int(event.type), int(event.code), int(event.value), timestamp_ns
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("macro recorder device %s stopped: %s", getattr(device, "name", "?"), exc)


def _default_input_devices() -> list[_ReadableInputDevice]:
    evdev_mod = import_module("evdev")
    devices: list[_ReadableInputDevice] = []
    for path in cast(list[str], evdev_mod.list_devices()):
        with contextlib.suppress(OSError, PermissionError):
            devices.append(cast(_ReadableInputDevice, evdev_mod.InputDevice(path)))
    return devices
