"""Tests for MouseMoveStep, EV_REL recording/playback, and MacrosPage controls."""

from __future__ import annotations

import asyncio
from typing import cast

import pytest
from PySide6.QtWidgets import QApplication

from naga_control.adapters.uinput.mouse import VirtualMouse
from naga_control.config.macros_toml import macro_definition_from_dict, macro_definition_to_dict
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.intents import KeyOutputIntent, MacroIntent, MouseButtonOutputIntent
from naga_control.domain.macros import DelayStep, KeyStep, MacroDefinition, MouseMoveStep
from naga_control.gui.macros_page import MacrosPage
from naga_control.gui.models import ServiceModel
from naga_control.gui.presenter import GuiPresenter
from naga_control.gui.worker import CoroFactory
from naga_control.ipc.macros_service import NagaMacrosInterface
from naga_control.ipc.service import ServiceSnapshotProvider
from naga_control.service.macro_recorder import EV_KEY, EV_REL, REL_X, REL_Y, MacroRecorder
from naga_control.service.macro_scheduler import MacroScheduler


class _FakeUInput:
    def __init__(self) -> None:
        self.events: list[tuple[int, int, int] | str] = []
        self.closed = False

    def write(self, event_type: int, code: int, value: int) -> None:
        self.events.append((event_type, code, value))

    def syn(self) -> None:
        self.events.append("syn")

    def close(self) -> None:
        self.closed = True


class _FakeKeyboard:
    def __init__(self) -> None:
        self.events: list[KeyOutputIntent] = []

    def emit(self, intent: KeyOutputIntent) -> None:
        self.events.append(intent)

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeMouse:
    def __init__(self) -> None:
        self.buttons: list[MouseButtonOutputIntent] = []
        self.moves: list[tuple[int, int]] = []

    def emit(self, intent: MouseButtonOutputIntent) -> None:
        self.buttons.append(intent)

    def emit_move(self, dx: int, dy: int) -> None:
        self.moves.append((dx, dy))

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_mouse_move_step_validation_and_toml_roundtrip() -> None:
    with pytest.raises(ConfigValidationError):
        MouseMoveStep(0, 0)
    with pytest.raises(ConfigValidationError):
        MouseMoveStep(10_001, 0)

    macro = MacroDefinition(
        display_name="Move Shot",
        steps=(MouseMoveStep(15, -8), DelayStep(10), KeyStep("a", True), KeyStep("a", False)),
    )
    raw = macro_definition_to_dict(macro)
    assert macro_definition_from_dict(raw) == macro


def test_virtual_mouse_emit_move_writes_ev_rel_and_syn() -> None:
    dev = _FakeUInput()
    mouse = VirtualMouse(dev, event_type=1, button_codes={"left": 272})
    mouse.emit_move(12, -5)
    assert dev.events == [(2, 0, 12), (2, 1, -5), "syn"]


async def test_macro_scheduler_executes_mouse_move_step() -> None:
    kb = _FakeKeyboard()
    mouse = _FakeMouse()
    macro = MacroDefinition(
        "Flick",
        (MouseMoveStep(25, -10), KeyStep("a", True), KeyStep("a", False)),
    )
    sched = MacroScheduler(kb, mouse, {"flick": macro})
    sched.handle(MacroIntent("side_12_1", "flick", "once", 1, True))
    await asyncio.sleep(0.02)
    await sched.close()
    assert mouse.moves == [(25, -10)]
    assert kb.events == [KeyOutputIntent("a", 1), KeyOutputIntent("a", 0)]


def test_macro_recorder_coalesces_ev_rel_only_when_enabled() -> None:
    rec = MacroRecorder({30: "a"}, {272: "left"})
    rec.start()
    rec.feed_event(EV_REL, REL_X, 5, 1_000_000)
    rec.feed_event(EV_KEY, 30, 1, 2_000_000)
    rec.feed_event(EV_KEY, 30, 0, 3_000_000)
    without_move = rec.stop("No Move")
    assert without_move is not None
    assert not any(isinstance(s, MouseMoveStep) for s in without_move.steps)

    rec.start(record_mouse_move=True)
    rec.feed_event(EV_REL, REL_X, 4, 10_000_000)
    rec.feed_event(EV_REL, REL_Y, -3, 15_000_000)
    rec.feed_event(EV_REL, REL_X, 6, 30_000_000)
    rec.feed_event(EV_KEY, 30, 1, 35_000_000)
    rec.feed_event(EV_KEY, 30, 0, 40_000_000)
    with_move = rec.stop("With Move")
    assert with_move is not None
    assert with_move.steps == (
        MouseMoveStep(4, -3),
        DelayStep(20),
        MouseMoveStep(6, 0),
        DelayStep(5),
        KeyStep("a", True),
        DelayStep(5),
        KeyStep("a", False),
    )


async def test_macros_interface_forwards_record_mouse_move_flag() -> None:
    seen: list[bool] = []

    class _FakeService:
        def snapshot(self) -> dict[str, object]:
            return {}

        def release_all(self) -> None:
            pass

        def configuration_document(self) -> str:
            return ""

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

    class _FakeRecorder:
        async def begin(self, *, record_mouse_move: bool = False) -> bool:
            seen.append(record_mouse_move)
            return True

        async def end(self) -> MacroDefinition | None:
            return None

    iface = NagaMacrosInterface(
        cast(ServiceSnapshotProvider, _FakeService()),
        macro_recorder=_FakeRecorder(),  # type: ignore[arg-type]
    )
    assert await iface.begin_macro_recording_state(record_mouse_move=True) is True
    assert seen == [True]


def test_macros_page_displays_mouse_move_and_removes_selected_step() -> None:
    app = QApplication.instance() or QApplication([])
    del app
    recorded_flags: list[bool] = []

    class _FakePresenter:
        async def begin_macro_recording(self, *, record_mouse_move: bool = False) -> bool:
            recorded_flags.append(record_mouse_move)
            return True

        async def end_macro_recording(self) -> str:
            return ""

    def _run(fn: CoroFactory) -> None:
        asyncio.run(fn())

    page = MacrosPage(cast(GuiPresenter, _FakePresenter()), ServiceModel(), _run)
    page.record_mouse_move_cb.setChecked(True)
    page._toggle_recording()  # type: ignore[attr-defined]
    assert recorded_flags == [True]

    macro = MacroDefinition("Test", (MouseMoveStep(5, 5), KeyStep("a", True), KeyStep("a", False)))
    page._macros["test"] = macro  # type: ignore[attr-defined]
    page.id_edit.setText("test")
    page._show_steps(macro)  # type: ignore[attr-defined]
    assert page.steps_list.item(0).text() == "Mouse move (+5, +5)"

    page.steps_list.setCurrentRow(0)
    page.remove_step_button.click()
    assert page.steps_list.count() == 2
