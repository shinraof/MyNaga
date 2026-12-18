"""Create frame-ordered forwarding plans without performing output I/O."""

import logging
from dataclasses import dataclass

from naga_control.adapters.evdev.frames import (
    EV_KEY,
    EV_MSC,
    EV_REL,
    MSC_SCAN,
    REL_WHEEL,
    REL_WHEEL_HI_RES,
    LogicalControlEvent,
    ParsedFrame,
    RawInputEvent,
)
from naga_control.domain.intents import (
    ActionIntent,
    DeviceActionIntent,
    DpiClutchIntent,
    KeyOutputIntent,
    LaunchIntent,
    MacroIntent,
    MouseButtonOutputIntent,
    ScrollOutputIntent,
    TextOutputIntent,
    TurboIntent,
)
from naga_control.service.action_dispatcher import ActionDispatcher
from naga_control.service.sensor_rotation import SensorRotator

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ForwardingPlan:
    forwarded_events: tuple[RawInputEvent, ...]
    key_intents: tuple[KeyOutputIntent, ...] = ()
    mouse_button_intents: tuple[MouseButtonOutputIntent, ...] = ()
    scroll_intents: tuple[ScrollOutputIntent, ...] = ()
    text_intents: tuple[TextOutputIntent, ...] = ()
    device_intents: tuple[DeviceActionIntent, ...] = ()
    turbo_intents: tuple[TurboIntent, ...] = ()
    dpi_clutch_intents: tuple[DpiClutchIntent, ...] = ()
    launch_intents: tuple[LaunchIntent, ...] = ()
    macro_intents: tuple[MacroIntent, ...] = ()
    resync_required: bool = False
    active_key_codes: tuple[int, ...] = ()
    active_abs_values: tuple[tuple[int, int], ...] = ()
    flush_outputs: bool = False
    unsafe: bool = False


class FramePlanner:
    """Suppress only handled scan/key pairs and retain all unrelated source events."""

    def __init__(self, dispatcher: ActionDispatcher) -> None:
        self._dispatcher = dispatcher
        self._rotator = SensorRotator(dispatcher.sensor_rotation_angle)

    def release_all(self) -> tuple[ActionIntent, ...]:
        """Clear resolved held actions during source or output failure cleanup."""
        self._rotator.reset()
        return self._dispatcher.release_all()

    def plan(self, frame: ParsedFrame) -> ForwardingPlan:
        logger.debug(
            "frame events=%d controls=%s reset=%s",
            len(frame.events),
            [control.control_id for control in frame.controls],
            frame.resync_required,
        )
        if not _has_valid_provenance(frame):
            return self._unsafe_plan(frame, self._dispatcher.release_all())

        suppressed: set[int] = set()
        intents: list[ActionIntent] = []
        unsafe = False
        for control in frame.controls:
            result = self._dispatcher.dispatch(control.control_id, control.value)
            intents.extend(result.intents)
            if result.handled:
                suppressed.add(control.key_event_index)
                if control.scan_event_index is not None:
                    suppressed.add(control.scan_event_index)
                suppressed.update(control.extra_event_indices)
            if result.unsafe:
                unsafe = True
                break
        if unsafe:
            return self._make_plan(frame, intents, suppressed, unsafe=True)

        intents.extend(self._dispatcher.release_controls(frame.reset_controls))
        return self._make_plan(frame, intents, suppressed)

    def _unsafe_plan(self, frame: ParsedFrame, intents: tuple[ActionIntent, ...]) -> ForwardingPlan:
        return self._make_plan(frame, intents, set(), unsafe=True)

    def _make_plan(
        self,
        frame: ParsedFrame,
        intents: list[ActionIntent] | tuple[ActionIntent, ...],
        suppressed: set[int],
        *,
        unsafe: bool = False,
    ) -> ForwardingPlan:
        keys, mouse_buttons, scrolls, texts, devices, turbos, clutches, launches, macros = (
            _split_intents(intents)
        )
        self._rotator.set_angle(self._dispatcher.sensor_rotation_angle)
        forwarded = self._rotator.rotate_frame(
            tuple(event for index, event in enumerate(frame.events) if index not in suppressed)
        )
        return ForwardingPlan(
            forwarded_events=forwarded,
            key_intents=keys,
            mouse_button_intents=mouse_buttons,
            scroll_intents=scrolls,
            text_intents=texts,
            device_intents=devices,
            turbo_intents=turbos,
            dpi_clutch_intents=clutches,
            launch_intents=launches,
            macro_intents=macros,
            resync_required=frame.resync_required,
            active_key_codes=frame.active_key_codes,
            active_abs_values=frame.active_abs_values,
            flush_outputs=bool(frame.events) or bool(keys) or bool(mouse_buttons) or bool(scrolls),
            unsafe=unsafe,
        )


def _has_valid_provenance(frame: ParsedFrame) -> bool:
    seen_keys: set[int] = set()
    for control in frame.controls:
        if control.control_id in {"scroll_up", "scroll_down"}:
            if control.scan_event_index is not None or not _is_rel(
                frame.events, control.key_event_index, REL_WHEEL
            ):
                return False
            if not all(
                _is_rel(frame.events, idx, REL_WHEEL_HI_RES) for idx in control.extra_event_indices
            ):
                return False
            continue
        if control.key_event_index in seen_keys or not _is_key(frame.events, control):
            return False
        seen_keys.add(control.key_event_index)
        if control.scan_event_index is not None and not _is_scan(frame.events, control):
            return False
    return True


def _is_rel(events: tuple[RawInputEvent, ...], index: int, code: int) -> bool:
    return (
        0 <= index < len(events)
        and events[index].event_type == EV_REL
        and events[index].code == code
    )


def _is_key(events: tuple[RawInputEvent, ...], control: LogicalControlEvent) -> bool:
    return (
        0 <= control.key_event_index < len(events)
        and events[control.key_event_index].event_type == EV_KEY
    )


def _is_scan(events: tuple[RawInputEvent, ...], control: LogicalControlEvent) -> bool:
    index = control.scan_event_index
    return (
        index is not None
        and 0 <= index < control.key_event_index
        and events[index].event_type == EV_MSC
        and events[index].code == MSC_SCAN
    )


def _split_intents(
    intents: list[ActionIntent] | tuple[ActionIntent, ...],
) -> tuple[
    tuple[KeyOutputIntent, ...],
    tuple[MouseButtonOutputIntent, ...],
    tuple[ScrollOutputIntent, ...],
    tuple[TextOutputIntent, ...],
    tuple[DeviceActionIntent, ...],
    tuple[TurboIntent, ...],
    tuple[DpiClutchIntent, ...],
    tuple[LaunchIntent, ...],
    tuple[MacroIntent, ...],
]:
    keys: list[KeyOutputIntent] = []
    mouse_buttons: list[MouseButtonOutputIntent] = []
    scrolls: list[ScrollOutputIntent] = []
    texts: list[TextOutputIntent] = []
    devices: list[DeviceActionIntent] = []
    turbos: list[TurboIntent] = []
    clutches: list[DpiClutchIntent] = []
    launches: list[LaunchIntent] = []
    macros: list[MacroIntent] = []
    for intent in intents:
        if isinstance(intent, KeyOutputIntent):
            keys.append(intent)
        elif isinstance(intent, MouseButtonOutputIntent):
            mouse_buttons.append(intent)
        elif isinstance(intent, ScrollOutputIntent):
            scrolls.append(intent)
        elif isinstance(intent, TextOutputIntent):
            texts.append(intent)
        elif isinstance(intent, TurboIntent):
            turbos.append(intent)
        elif isinstance(intent, DpiClutchIntent):
            clutches.append(intent)
        elif isinstance(intent, LaunchIntent):
            launches.append(intent)
        elif isinstance(intent, MacroIntent):
            macros.append(intent)
        else:
            devices.append(intent)
    return (
        tuple(keys),
        tuple(mouse_buttons),
        tuple(scrolls),
        tuple(texts),
        tuple(devices),
        tuple(turbos),
        tuple(clutches),
        tuple(launches),
        tuple(macros),
    )
