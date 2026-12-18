"""Synchronous composition of a parsed source frame into safe output operations."""

from collections.abc import Callable
from contextlib import suppress

from naga_control.adapters.evdev.frames import ParsedFrame
from naga_control.domain.intents import DeviceActionIntent, DpiClutchIntent
from naga_control.ports.forwarding import ForwardingProxy
from naga_control.ports.hardware import DeviceActionSubmitter
from naga_control.ports.output import KeyboardOutput, MouseOutput
from naga_control.service.frame_planner import FramePlanner
from naga_control.service.macro_scheduler import MacroScheduler
from naga_control.service.source_forwarding import ManagedSource, SourceForwarder
from naga_control.service.system_actions import launch_detached
from naga_control.service.text_typer import TextTyper
from naga_control.service.turbo_scheduler import TurboScheduler


class SourceFrameConsumer:
    """Keep source forwarding and generated output fail-open as one lifecycle."""

    def __init__(
        self,
        planner: FramePlanner,
        source: ManagedSource,
        prepare_proxy: Callable[[], ForwardingProxy],
        keyboard: KeyboardOutput,
        mouse: MouseOutput,
        device_actions: DeviceActionSubmitter,
        *,
        turbo_scheduler: TurboScheduler | None = None,
        macro_scheduler: MacroScheduler | None = None,
        text_typer: TextTyper | None = None,
        launch_runner: Callable[[str], None] = launch_detached,
    ) -> None:
        self._planner = planner
        self._keyboard = keyboard
        self._mouse = mouse
        self._device_actions = device_actions
        self._turbo = turbo_scheduler or TurboScheduler(keyboard, mouse)
        self._macros = macro_scheduler or MacroScheduler(keyboard, mouse)
        self._text_typer = text_typer or TextTyper(keyboard)
        self._launch_runner = launch_runner
        self._forwarder = SourceForwarder(source, prepare_proxy, self._release_outputs)
        self._failed = False

    def start(self) -> None:
        self._forwarder.start()

    def consume(self, frame: ParsedFrame) -> None:
        if self._failed:
            return
        try:
            plan = self._planner.plan(frame)
            if plan.unsafe:
                self._forwarder.forward(plan)
            for intent in plan.key_intents:
                self._keyboard.emit(intent)
            for intent in plan.mouse_button_intents:
                self._mouse.emit(intent)
            emit_scroll = getattr(self._mouse, "emit_scroll", None)
            if callable(emit_scroll):
                for scroll_intent in plan.scroll_intents:
                    emit_scroll(scroll_intent.direction, scroll_intent.ticks)
            self._forwarder.forward(plan)
            for turbo_intent in plan.turbo_intents:
                self._turbo.handle(turbo_intent)
            for macro_intent in plan.macro_intents:
                self._macros.handle(macro_intent)
            for text_intent in plan.text_intents:
                self._text_typer.handle(text_intent)
            for clutch_intent in plan.dpi_clutch_intents:
                self._submit_hardware_intent(clutch_intent)
            for device_intent in plan.device_intents:
                self._submit_hardware_intent(device_intent)
            for launch_intent in plan.launch_intents:
                self._launch_runner(launch_intent.command)
        except Exception:
            self._failed = True
            with suppress(Exception):
                self._forwarder.stop()
            raise

    def _submit_hardware_intent(self, intent: DeviceActionIntent | DpiClutchIntent) -> None:
        submit = getattr(self._device_actions, "submit_hardware", None)
        if callable(submit):
            submit(intent)
        elif isinstance(intent, DeviceActionIntent):
            self._device_actions.submit(intent)

    def stop(self) -> None:
        self._failed = True
        self._turbo.stop_all()
        self._macros.stop_all()
        self._text_typer.stop_all()
        self._forwarder.stop()

    def _release_outputs(self) -> None:
        first_error: Exception | None = None
        for release in (
            self._turbo.stop_all,
            self._macros.stop_all,
            self._text_typer.stop_all,
            self._planner.release_all,
            self._keyboard.release_all,
            self._mouse.release_all,
        ):
            try:
                release()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error
