"""Unit tests for Part 2: scroll_up/scroll_down remapping and ScrollAction output."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from dataclasses import replace
from typing import cast

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from naga_control.adapters.evdev.discovery import EventNode
from naga_control.adapters.evdev.frames import (
    EV_REL,
    EV_SYN,
    REL_WHEEL,
    REL_WHEEL_HI_RES,
    SYN_REPORT,
    FrameParser,
    RawInputEvent,
)
from naga_control.adapters.uinput.mouse import VirtualMouse
from naga_control.config import dump_toml, parse_toml
from naga_control.domain.actions import HypershiftAction, KeyAction, ScrollAction
from naga_control.domain.defaults import default_configuration
from naga_control.domain.intents import KeyOutputIntent, MouseButtonOutputIntent, TurboIntent
from naga_control.domain.profiles import Binding, Bindings
from naga_control.gui.synapse_drawer import SynapseBindingDrawer
from naga_control.service.action_dispatcher import ActionDispatcher
from naga_control.service.frame_planner import FramePlanner
from naga_control.service.turbo_scheduler import TurboScheduler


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
    def emit(self, intent: KeyOutputIntent) -> None:
        pass

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeMouse:
    def __init__(self) -> None:
        self.scrolls: list[tuple[str, int]] = []

    def emit(self, intent: MouseButtonOutputIntent) -> None:
        pass

    def emit_scroll(self, direction: str, ticks: int = 1) -> None:
        self.scrolls.append((direction, ticks))

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture(scope="module")
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    yield cast(QApplication, app)


def _node() -> EventNode:
    return EventNode("/dev/input/event10", "/sys/bus/usb/devices/1-1", "00", "1532", "00e8")


def test_unbound_scroll_wheel_passes_through_and_hypershift_scroll_suppresses() -> None:
    cfg = default_configuration()
    base_profile = cfg.profile(cfg.active_profile)
    shifted = Bindings(
        common=(Binding("scroll_up", KeyAction("volume_up")),), plate_2=(), plate_6=(), plate_12=()
    )
    profile = replace(
        base_profile,
        bindings=replace(
            base_profile.bindings,
            common=(Binding("ring_finger", HypershiftAction("toggle")),),
            hypershift=shifted,
        ),
    )
    parser = FrameParser(_node(), {})
    dispatcher = ActionDispatcher(profile)
    planner = FramePlanner(dispatcher)

    # 1. Unbound standard layer: REL_WHEEL + REL_WHEEL_HI_RES pass through untouched.
    for ev in (
        RawInputEvent(EV_REL, REL_WHEEL, 1),
        RawInputEvent(EV_REL, REL_WHEEL_HI_RES, 120),
    ):
        assert parser.push(ev) is None
    frame1 = parser.push(RawInputEvent(EV_SYN, SYN_REPORT, 0))
    assert frame1 is not None
    plan1 = planner.plan(frame1)
    assert plan1.key_intents == ()
    assert plan1.forwarded_events == frame1.events

    # 2. Toggle Hypershift ON, then scroll_up: emits volume_up 1+0 and suppresses both REL_WHEEL events.
    dispatcher.dispatch("ring_finger", 1)
    dispatcher.dispatch("ring_finger", 0)
    assert dispatcher.hypershift_active

    for ev in (
        RawInputEvent(EV_REL, REL_WHEEL, 1),
        RawInputEvent(EV_REL, REL_WHEEL_HI_RES, 120),
    ):
        assert parser.push(ev) is None
    frame2 = parser.push(RawInputEvent(EV_SYN, SYN_REPORT, 0))
    assert frame2 is not None
    plan2 = planner.plan(frame2)
    assert plan2.key_intents == (KeyOutputIntent("volume_up", 1), KeyOutputIntent("volume_up", 0))
    assert plan2.forwarded_events == (RawInputEvent(EV_SYN, SYN_REPORT, 0),)


def test_scroll_action_toml_roundtrip_and_virtual_mouse_emit_scroll() -> None:
    cfg = default_configuration()
    base_profile = cfg.profile(cfg.active_profile)
    action = ScrollAction("down", ticks=3, turbo_hz=20, turbo_mode="toggle")
    updated = replace(
        cfg,
        profiles=(
            (
                cfg.active_profile,
                replace(
                    base_profile,
                    bindings=replace(
                        base_profile.bindings,
                        common=(Binding("top_front", action),),
                    ),
                ),
            ),
        ),
    )
    reparsed = parse_toml(dump_toml(updated))
    assert reparsed.profile(reparsed.active_profile).bindings.action_for("top_front", 12) == action

    dev = _FakeUInput()
    vm = VirtualMouse(dev, event_type=1, button_codes={"left": 272})
    vm.emit_scroll("up", 2)
    vm.emit_scroll("down", 3)
    vm.emit_scroll("right", 1)
    vm.emit_scroll("left", 1)
    assert dev.events == [
        (2, 8, 2),
        "syn",
        (2, 8, -3),
        "syn",
        (2, 6, 1),
        "syn",
        (2, 6, -1),
        "syn",
    ]


async def test_turbo_scheduler_repeats_scroll_action() -> None:
    mouse = _FakeMouse()
    sched = TurboScheduler(_FakeKeyboard(), mouse)
    action = ScrollAction("down", ticks=2, turbo_hz=50, turbo_mode="hold")
    sched.handle(TurboIntent("side_12_1", action, True))
    await asyncio.sleep(0.03)
    sched.handle(TurboIntent("side_12_1", action, False))
    await sched.close()
    assert len(mouse.scrolls) >= 1
    assert mouse.scrolls[0] == ("down", 2)


def test_synapse_drawer_scroll_category_roundtrip(qapp: QApplication) -> None:
    drawer = SynapseBindingDrawer()
    edits: list[object] = []

    def _on_edit(_cid: str, act: object) -> None:
        edits.append(act)

    drawer.action_edited.connect(_on_edit)
    drawer.show_control(
        "scroll_up",
        ScrollAction("left", ticks=4, turbo_hz=15),
        layer="standard",
        dirty=False,
        status="",
    )
    assert drawer.category_box.currentData() == "scroll"
    assert drawer.scroll_dir_box.currentText() == "left"
    assert drawer.scroll_ticks_spin.value() == 4
    assert not drawer.turbo_group.isHidden()

    drawer.scroll_dir_box.setCurrentText("right")
    assert isinstance(edits[-1], ScrollAction)
    assert edits[-1].direction == "right"
    assert edits[-1].ticks == 4
    drawer.close()
    drawer.deleteLater()
