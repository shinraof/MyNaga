"""Unit tests for Part 3: unified HypershiftState, D-Bus SetHypershiftActive, TextAction, lighting."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from dataclasses import replace
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from naga_control.config import dump_toml, parse_toml
from naga_control.domain.actions import DeviceAction, HypershiftAction, KeyAction, TextAction
from naga_control.domain.defaults import default_configuration
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.hardware import HardwareDpiStage, HardwareState
from naga_control.domain.intents import DeviceActionIntent, KeyOutputIntent, TextOutputIntent
from naga_control.domain.profiles import Binding, Bindings
from naga_control.gui.synapse_drawer import SynapseBindingDrawer
from naga_control.ipc.service import NagaControlInterface, ServiceConfigurationProvider
from naga_control.service.action_dispatcher import ActionDispatcher, HypershiftState
from naga_control.service.device_action_executor import ActionHardwareWorker, DeviceActionExecutor
from naga_control.service.text_typer import TextTyper


class _FakeKeyboard:
    def __init__(self) -> None:
        self.events: list[KeyOutputIntent] = []

    def emit(self, intent: KeyOutputIntent) -> None:
        self.events.append(intent)

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture(scope="module")
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    yield cast(QApplication, app)


def test_shared_hypershift_state_and_dbus_external_hypershift() -> None:
    cfg = default_configuration()
    base = cfg.profile(cfg.active_profile)
    shifted = Bindings(
        common=(), plate_2=(), plate_6=(), plate_12=(Binding("side_12_1", KeyAction("f5")),)
    )
    profile = replace(
        base,
        bindings=replace(
            base.bindings,
            common=(Binding("ring_finger", HypershiftAction("hold")),),
            hypershift=shifted,
        ),
    )
    shared = HypershiftState()
    vendor_disp = ActionDispatcher(profile, hypershift_state=shared)
    side_disp = ActionDispatcher(profile, hypershift_state=shared)

    # Holding vendor ring_finger shifts side_12_1 on the separate interface dispatcher.
    vendor_disp.dispatch("ring_finger", 1)
    assert side_disp.dispatch("side_12_1", 1).intents == (KeyOutputIntent("f5", 1),)
    side_disp.dispatch("side_12_1", 0)
    vendor_disp.dispatch("ring_finger", 0)
    assert side_disp.dispatch("side_12_1", 1).intents == (KeyOutputIntent("1", 1),)
    side_disp.dispatch("side_12_1", 0)

    # D-Bus SetHypershiftActive forwards external state.
    calls: list[bool] = []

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

        def set_hypershift_active(self, active: bool) -> bool:
            calls.append(active)
            shared.external_active = active
            return active

    iface = NagaControlInterface(cast(ServiceConfigurationProvider, _FakeService()), ready=True)
    assert iface.set_hypershift_active(True) is True
    assert calls == [True]
    assert side_disp.dispatch("side_12_1", 1).intents == (KeyOutputIntent("f5", 1),)
    side_disp.dispatch("side_12_1", 0)
    assert iface.set_hypershift_active(False) is False


def test_text_action_validation_toml_and_drawer(qapp: QApplication) -> None:
    with pytest.raises(ConfigValidationError):
        TextAction("")
    with pytest.raises(ConfigValidationError):
        TextAction("café")

    cfg = default_configuration()
    base = cfg.profile(cfg.active_profile)
    act = TextAction("Hi!", trailing_key="enter")
    updated = replace(
        cfg,
        profiles=(
            (
                cfg.active_profile,
                replace(
                    base,
                    bindings=replace(base.bindings, common=(Binding("top_front", act),)),
                ),
            ),
        ),
    )
    reparsed = parse_toml(dump_toml(updated))
    assert reparsed.profile(reparsed.active_profile).bindings.action_for("top_front", 12) == act

    drawer = SynapseBindingDrawer()
    edits: list[object] = []

    def _on_edit(_cid: str, action: object) -> None:
        edits.append(action)

    drawer.action_edited.connect(_on_edit)
    drawer.show_control("top_front", act, layer="standard", dirty=False, status="")
    assert drawer.category_box.currentData() == "text"
    assert drawer.text_edit.text() == "Hi!"
    assert drawer.text_trailing_box.currentText() == "enter"
    drawer.text_trailing_box.setCurrentText("tab")
    assert edits[-1] == TextAction("Hi!", trailing_key="tab")
    drawer.close()
    drawer.deleteLater()


async def test_text_typer_emits_shifted_ascii_and_trailing_key() -> None:
    kb = _FakeKeyboard()
    typer = TextTyper(kb, char_delay_s=0.0)
    typer.handle(TextOutputIntent("A!", trailing_key="enter"))
    await asyncio.sleep(0.02)
    await typer.close()
    assert kb.events == [
        KeyOutputIntent("left_shift", 1),
        KeyOutputIntent("a", 1),
        KeyOutputIntent("a", 0),
        KeyOutputIntent("left_shift", 0),
        KeyOutputIntent("left_shift", 1),
        KeyOutputIntent("1", 1),
        KeyOutputIntent("1", 0),
        KeyOutputIntent("left_shift", 0),
        KeyOutputIntent("enter", 1),
        KeyOutputIntent("enter", 0),
    ]


async def test_lighting_device_actions_dispatch_through_executor() -> None:
    seen: list[str] = []

    class _FakeWorker:
        async def move_dpi_stage(self, direction: int) -> HardwareState:
            del direction
            raise AssertionError("unused")

        async def set_scroll_mode(self, mode: str) -> HardwareState:
            del mode
            raise AssertionError("unused")

        async def move_scroll_mode(self, direction: int) -> HardwareState:
            del direction
            raise AssertionError("unused")

    async def _on_lighting(action: str) -> None:
        seen.append(action)

    _ = HardwareDpiStage(800, 800)
    executor = DeviceActionExecutor(
        cast(ActionHardwareWorker, _FakeWorker()),
        on_lighting_action=_on_lighting,
    )
    await executor.start()
    try:
        for token in ("lighting_toggle", "lighting_brightness_down", "lighting_brightness_up"):
            act = DeviceAction(token)
            assert executor.submit(DeviceActionIntent(act.action))
        await asyncio.sleep(0.02)
    finally:
        await executor.stop()
    assert seen == ["lighting_toggle", "lighting_brightness_down", "lighting_brightness_up"]
