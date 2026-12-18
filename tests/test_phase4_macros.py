"""Tests for Phase 4 Macro Engine, Synapse-standard recorder, IPC, and GUI helpers."""

import asyncio
import json
import random
from dataclasses import replace
from typing import cast

import pytest
import tomli_w

from naga_control.adapters.evdev.frames import ParsedFrame, RawInputEvent
from naga_control.config import dump_toml, parse_toml, to_toml_data
from naga_control.domain import ConfigValidationError, default_configuration
from naga_control.domain.actions import MacroAction, MacroPlayMode
from naga_control.domain.intents import KeyOutputIntent, MacroIntent, MouseButtonOutputIntent
from naga_control.domain.macros import DelayStep, KeyStep, MacroDefinition, MouseButtonStep
from naga_control.domain.profiles import Binding
from naga_control.gui.actions_view import action_kind, format_action_detail, parse_action
from naga_control.gui.macro_editors import delete_macro, upsert_macro
from naga_control.ipc.macros_service import NagaMacrosInterface
from naga_control.ipc.service import ServiceSnapshotProvider
from naga_control.service.action_dispatcher import ActionDispatcher
from naga_control.service.frame_planner import FramePlanner
from naga_control.service.macro_recorder import EV_KEY, MacroRecorder
from naga_control.service.macro_scheduler import MacroScheduler
from naga_control.service.source_frame_consumer import SourceFrameConsumer


class _FakeKeyboard:
    def __init__(self) -> None:
        self.intents: list[KeyOutputIntent] = []

    def emit(self, intent: KeyOutputIntent) -> None:
        self.intents.append(intent)

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeMouse:
    def __init__(self) -> None:
        self.intents: list[MouseButtonOutputIntent] = []

    def emit(self, intent: MouseButtonOutputIntent) -> None:
        self.intents.append(intent)

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeClock:
    def __init__(self) -> None:
        self.now_ns = 0

    def __call__(self) -> int:
        self.now_ns += 5_000_000
        return self.now_ns


def _sample_macro() -> MacroDefinition:
    return MacroDefinition(
        display_name="Quick Combo",
        steps=(
            KeyStep("left_ctrl", True),
            DelayStep(10),
            KeyStep("c", True),
            MouseButtonStep("left", True),
            MouseButtonStep("left", False),
            KeyStep("c", False),
            KeyStep("left_ctrl", False),
        ),
    )


def test_macro_domain_validation_and_unknown_ref() -> None:
    with pytest.raises(ConfigValidationError, match="unsupported key token"):
        KeyStep("f25", True)
    with pytest.raises(ConfigValidationError, match="supported mouse button"):
        MouseButtonStep("side", True)
    with pytest.raises(ConfigValidationError, match="60000"):
        DelayStep(0)
    with pytest.raises(ConfigValidationError, match="macro ID"):
        MacroAction("Bad ID")
    with pytest.raises(ConfigValidationError, match="play_mode"):
        MacroAction("combo", play_mode=cast(MacroPlayMode, "forever"))

    base = default_configuration()
    profile = base.profile("default")
    bad_bindings = replace(
        profile.bindings,
        plate_12=(
            *(b for b in profile.bindings.plate_12 if b.control_id != "side_12_1"),
            Binding("side_12_1", MacroAction("missing_macro")),
        ),
    )
    with pytest.raises(ConfigValidationError) as err:
        replace(base, profiles=(("default", replace(profile, bindings=bad_bindings)),))
    assert err.value.field_path == "profiles.default.bindings.side_12_1.macro_id"


def test_toml_round_trip_with_macros_and_empty_omission() -> None:
    base = default_configuration()
    assert "macros" not in to_toml_data(base)

    profile = base.profile("default")
    bindings = replace(
        profile.bindings,
        plate_12=(
            *(b for b in profile.bindings.plate_12 if b.control_id != "side_12_1"),
            Binding("side_12_1", MacroAction("combo", play_mode="repeat_n", repeat_count=3)),
        ),
    )
    cfg = replace(
        base,
        profiles=(("default", replace(profile, bindings=bindings)),),
        macros=(("combo", _sample_macro()),),
    )
    parsed = parse_toml(dump_toml(cfg))
    assert parsed == cfg
    assert parsed.macro("combo") == _sample_macro()

    bad = to_toml_data(cfg)
    cast(dict[str, object], cast(dict[str, object], bad["macros"])["combo"])["delay_mode"] = "bad"
    with pytest.raises(ConfigValidationError) as err:
        parse_toml(tomli_w.dumps(bad))
    assert err.value.field_path == "macros.combo.delay_mode"


@pytest.mark.asyncio
async def test_macro_scheduler_modes_delays_and_cancellation_release() -> None:
    kb = _FakeKeyboard()
    mouse = _FakeMouse()
    clock = _FakeClock()
    fast_macro = MacroDefinition(
        display_name="Fast",
        delay_mode="none",
        steps=(
            KeyStep("a", True),
            DelayStep(500),
            MouseButtonStep("left", True),
            MouseButtonStep("left", False),
            KeyStep("a", False),
        ),
    )
    scheduler = MacroScheduler(
        kb, mouse, {"fast": fast_macro}, clock_ns=clock, rng=random.Random(0)
    )

    scheduler.handle(MacroIntent("side_12_1", "fast", "once", 1, True))
    await asyncio.sleep(0.02)
    assert kb.intents == [KeyOutputIntent("a", 1), KeyOutputIntent("a", 0)]
    assert mouse.intents == [MouseButtonOutputIntent("left", 1), MouseButtonOutputIntent("left", 0)]

    kb.intents.clear()
    mouse.intents.clear()
    scheduler.handle(MacroIntent("side_12_1", "fast", "repeat_n", 2, True))
    await asyncio.sleep(0.02)
    assert kb.intents.count(KeyOutputIntent("a", 1)) == 2
    assert kb.intents.count(KeyOutputIntent("a", 0)) == 2

    # while_held: cancel mid-delay and verify held key is released in finally.
    slow_macro = MacroDefinition(
        display_name="Slow",
        delay_mode="fixed",
        fixed_delay_ms=500,
        steps=(KeyStep("left_shift", True), DelayStep(10), KeyStep("left_shift", False)),
    )
    scheduler.set_macros({"slow": slow_macro})
    kb.intents.clear()
    scheduler.handle(MacroIntent("side_12_2", "slow", "while_held", 1, True))
    await asyncio.sleep(0.01)
    assert kb.intents == [KeyOutputIntent("left_shift", 1)]
    scheduler.handle(MacroIntent("side_12_2", "slow", "while_held", 1, False))
    await asyncio.sleep(0.01)
    assert kb.intents == [KeyOutputIntent("left_shift", 1), KeyOutputIntent("left_shift", 0)]

    # toggle: press starts, second press cancels and releases.
    kb.intents.clear()
    scheduler.handle(MacroIntent("side_12_3", "slow", "toggle", 1, True))
    await asyncio.sleep(0.01)
    scheduler.handle(MacroIntent("side_12_3", "slow", "toggle", 1, True))
    await asyncio.sleep(0.01)
    assert kb.intents == [KeyOutputIntent("left_shift", 1), KeyOutputIntent("left_shift", 0)]

    # jitter delay execution completes cleanly
    jitter_macro = MacroDefinition(
        display_name="Jitter",
        delay_mode="jitter",
        jitter_ms=5,
        steps=(KeyStep("c", True), DelayStep(10), KeyStep("c", False)),
    )
    scheduler.set_macros({"jitter": jitter_macro})
    kb.intents.clear()
    scheduler.handle(MacroIntent("side_12_4", "jitter", "once", 1, True))
    await asyncio.sleep(0.03)
    assert kb.intents == [KeyOutputIntent("c", 1), KeyOutputIntent("c", 0)]
    await scheduler.close()


@pytest.mark.asyncio
async def test_dispatcher_planner_and_consumer_wire_macro_execution() -> None:
    base = default_configuration().profile("default")
    bindings = replace(
        base.bindings,
        plate_12=(
            *(b for b in base.bindings.plate_12 if b.control_id != "side_12_1"),
            Binding("side_12_1", MacroAction("tap", play_mode="once")),
        ),
    )
    profile = replace(base, bindings=bindings)
    kb = _FakeKeyboard()
    mouse = _FakeMouse()
    macro = MacroDefinition(
        display_name="Tap",
        delay_mode="none",
        steps=(KeyStep("b", True), KeyStep("b", False)),
    )
    scheduler = MacroScheduler(kb, mouse, {"tap": macro})
    dispatcher = ActionDispatcher(profile)
    planner = FramePlanner(dispatcher)

    class _NoopSource:
        def revalidate(self) -> None:
            pass

        def drain_pending_frames(self) -> None:
            pass

        def active_keys(self) -> tuple[int, ...]:
            return ()

        def grab(self) -> None:
            pass

        def ungrab(self) -> None:
            pass

        def close(self) -> None:
            pass

    class _NoopProxy:
        def forward(self, events: tuple[RawInputEvent, ...]) -> None:
            pass

        def sync_state(
            self, key_codes: tuple[int, ...], abs_values: tuple[tuple[int, int], ...]
        ) -> None:
            pass

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

    class _NoopDevices:
        def submit(self, intent: object) -> None:
            pass

    consumer = SourceFrameConsumer(
        planner,
        _NoopSource(),  # type: ignore[arg-type]
        lambda: _NoopProxy(),  # type: ignore[arg-type, return-value]
        kb,
        mouse,
        _NoopDevices(),  # type: ignore[arg-type]
        macro_scheduler=scheduler,
    )
    consumer.start()
    from naga_control.adapters.evdev.frames import LogicalControlEvent

    frame = ParsedFrame(
        events=(RawInputEvent(EV_KEY, 2, 1),),
        controls=(LogicalControlEvent("side_12_1", 1, 0, None),),
    )
    consumer.consume(frame)
    await asyncio.sleep(0.02)
    assert kb.intents == [KeyOutputIntent("b", 1), KeyOutputIntent("b", 0)]
    await scheduler.close()


def test_macro_recorder_captures_keys_clicks_delays_and_balances_unclosed() -> None:
    recorder = MacroRecorder(key_code_map={30: "a", 29: "left_ctrl"}, mouse_code_map={272: "left"})
    recorder.start()
    recorder.feed_event(EV_KEY, 29, 1, 100_000_000)
    recorder.feed_event(EV_KEY, 29, 2, 120_000_000)  # repeat ignored
    recorder.feed_event(2, 0, 15, 130_000_000)  # EV_REL ignored
    recorder.feed_event(EV_KEY, 30, 1, 150_000_000)  # +50ms delay
    recorder.feed_event(EV_KEY, 272, 1, 175_000_000)  # +25ms delay
    recorder.feed_event(EV_KEY, 272, 0, 185_000_000)  # +10ms delay
    # Leave left_ctrl and a unclosed; stop() must balance them in LIFO order.
    recorded = recorder.stop("Test Rec")
    assert recorded is not None
    assert recorded.steps == (
        KeyStep("left_ctrl", True),
        DelayStep(50),
        KeyStep("a", True),
        DelayStep(25),
        MouseButtonStep("left", True),
        DelayStep(10),
        MouseButtonStep("left", False),
        KeyStep("a", False),
        KeyStep("left_ctrl", False),
    )


def test_gui_macro_helpers_and_ipc_recording() -> None:
    action = MacroAction("combo", play_mode="repeat_n", repeat_count=4)
    assert action_kind(action) == "macro"
    assert format_action_detail(action) == "combo:repeat_n:4"
    assert parse_action("macro", "combo:repeat_n:4") == action
    assert parse_action("macro", "combo") == MacroAction("combo", play_mode="once")

    base_doc = dump_toml(default_configuration())
    with_macro = upsert_macro(base_doc, "combo", _sample_macro())
    assert parse_toml(with_macro).macro("combo") == _sample_macro()
    deleted = delete_macro(with_macro, "combo")
    assert parse_toml(deleted).macros == ()

    class _FakeService:
        def __init__(self) -> None:
            self.released = False

        def snapshot(self) -> dict[str, object]:
            return {}

        def release_all(self) -> None:
            self.released = True

        def configuration_document(self) -> str:
            return base_doc

        def configuration_revision(self) -> int:
            return 0

        async def apply_configuration(self, expected_revision: int, document: str) -> int:
            return expected_revision + 1

        async def select_profile(self, profile_id: str) -> int:
            return 0

        async def begin_calibration(self) -> bool:
            return True

        async def end_calibration(self) -> bool:
            return True

    class _FakeRecorderSession:
        async def begin(self) -> bool:
            return True

        async def end(self) -> MacroDefinition | None:
            return MacroDefinition("Rec", (KeyStep("a", True), KeyStep("a", False)))

    svc = _FakeService()
    iface = NagaMacrosInterface(
        cast(ServiceSnapshotProvider, svc),
        macro_recorder=_FakeRecorderSession(),  # type: ignore[arg-type]
    )
    assert asyncio.run(iface.begin_macro_recording_state()) is True
    payload = asyncio.run(iface.end_macro_recording_state())
    assert json.loads(payload)["display_name"] == "Rec"
    iface.stop_all_macros()
    assert svc.released is True
