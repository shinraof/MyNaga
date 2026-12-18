"""Tests for Phase 5 Hyprland auto-profile, sensor rotation, and Toggle-Turbo."""

import asyncio
import math
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
import tomli_w

from naga_control.adapters.compositor.hyprland import (
    HyprlandAutoProfileMonitor,
    hyprland_socket2_path,
    match_profile_for_window,
    parse_activewindow_line,
)
from naga_control.adapters.evdev.frames import ParsedFrame, RawInputEvent
from naga_control.config import dump_toml, parse_toml, to_toml_data
from naga_control.domain import ConfigValidationError, default_configuration
from naga_control.domain.actions import KeyAction, TurboMode
from naga_control.domain.auto_profile import AppMatchRule
from naga_control.domain.intents import KeyOutputIntent, MouseButtonOutputIntent, TurboIntent
from naga_control.domain.profiles import Binding, Configuration
from naga_control.service.action_dispatcher import ActionDispatcher
from naga_control.service.frame_planner import FramePlanner
from naga_control.service.sensor_rotation import EV_REL, REL_X, REL_Y, SensorRotator
from naga_control.service.turbo_scheduler import TurboScheduler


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


@pytest.mark.asyncio
async def test_toggle_turbo_starts_and_stops_on_consecutive_presses() -> None:
    kb = _FakeKeyboard()
    mouse = _FakeMouse()
    scheduler = TurboScheduler(kb, mouse)
    action = KeyAction("space", turbo_hz=40, turbo_mode="toggle")

    # First press starts turbo; release does not stop it.
    scheduler.handle(TurboIntent("side_12_1", action, True))
    await asyncio.sleep(0.035)
    scheduler.handle(TurboIntent("side_12_1", action, False))
    await asyncio.sleep(0.025)
    count_after_first = len([i for i in kb.intents if i == KeyOutputIntent("space", 1)])
    assert count_after_first >= 1

    # Second press toggles turbo off and releases held key cleanly.
    scheduler.handle(TurboIntent("side_12_1", action, True))
    await asyncio.sleep(0.02)
    assert kb.intents[-1] == KeyOutputIntent("space", 0)
    count_stopped = len(kb.intents)
    await asyncio.sleep(0.03)
    assert len(kb.intents) == count_stopped
    await scheduler.close()


def test_sensor_rotation_validation_subpixel_accumulation_and_planner() -> None:
    base = default_configuration().profile("default")
    with pytest.raises(ConfigValidationError, match="-44 through 44"):
        replace(base, sensor_rotation_angle=45)
    with pytest.raises(ConfigValidationError, match="-44 through 44"):
        replace(base, sensor_rotation_angle=-45)

    # 0 degrees is a zero-overhead passthrough.
    identity = SensorRotator(0)
    raw = (RawInputEvent(EV_REL, REL_X, 5), RawInputEvent(EV_REL, REL_Y, -3))
    assert identity.rotate_frame(raw) == raw

    # Sub-pixel remainder accumulation over 10 consecutive (1, 0) ticks at 45 deg.
    rotator = SensorRotator(45)
    total_x = 0
    total_y = 0
    for _ in range(10):
        out = rotator.rotate_frame((RawInputEvent(EV_REL, REL_X, 1),))
        for ev in out:
            if ev.event_type == EV_REL and ev.code == REL_X:
                total_x += ev.value
            elif ev.event_type == EV_REL and ev.code == REL_Y:
                total_y += ev.value
    expected = 10 * math.cos(math.radians(45))
    assert abs(total_x - expected) <= 1.0
    assert abs(total_y - expected) <= 1.0

    # FramePlanner integrates SensorRotator while preserving REL_WHEEL (code 8).
    rotated_profile = replace(base, sensor_rotation_angle=-30)
    planner = FramePlanner(ActionDispatcher(rotated_profile))
    plan = planner.plan(
        ParsedFrame(
            events=(
                RawInputEvent(EV_REL, REL_X, 100),
                RawInputEvent(EV_REL, 8, 1),
            ),
            controls=(),
        )
    )
    rel_codes = {ev.code: ev.value for ev in plan.forwarded_events if ev.event_type == EV_REL}
    assert rel_codes[8] == 1
    assert rel_codes[REL_X] == math.trunc(100 * math.cos(math.radians(-30)))
    assert rel_codes[REL_Y] == math.trunc(100 * math.sin(math.radians(-30)))


def test_toml_round_trip_for_phase5_fields_and_default_omission() -> None:
    base = default_configuration()
    base_data = to_toml_data(base)
    default_prof = cast(
        dict[str, object], cast(dict[str, object], base_data["profiles"])["default"]
    )
    assert "sensor_rotation_angle" not in default_prof
    assert "auto_match" not in default_prof

    profile = base.profile("default")
    bindings = replace(
        profile.bindings,
        plate_12=(
            *(b for b in profile.bindings.plate_12 if b.control_id != "side_12_1"),
            Binding("side_12_1", KeyAction("space", turbo_hz=20, turbo_mode="toggle")),
        ),
    )
    updated_profile = replace(
        profile,
        bindings=bindings,
        sensor_rotation_angle=-12,
        auto_match=(
            AppMatchRule(window_class=r"^steam_app_.*"),
            AppMatchRule(window_class="gamescope", window_title="Elden Ring"),
        ),
    )
    cfg = replace(base, profiles=(("default", updated_profile),))
    parsed = parse_toml(dump_toml(cfg))
    assert parsed == cfg

    bad_data = to_toml_data(cfg)
    cast(dict[str, object], cast(dict[str, object], bad_data["profiles"])["default"])[
        "sensor_rotation_angle"
    ] = 60
    with pytest.raises(ConfigValidationError) as err:
        parse_toml(tomli_w.dumps(bad_data))
    assert err.value.field_path == "profiles.default.sensor_rotation_angle"

    with pytest.raises(ConfigValidationError, match="must be hold or toggle"):
        KeyAction("a", turbo_hz=10, turbo_mode=cast(TurboMode, "burst"))


def test_hyprland_parsers_and_matching() -> None:
    assert hyprland_socket2_path({}) is None
    assert hyprland_socket2_path(
        {"XDG_RUNTIME_DIR": "/run/user/1000", "HYPRLAND_INSTANCE_SIGNATURE": "abc123"}
    ) == Path("/run/user/1000/hypr/abc123/.socket2.sock")

    assert parse_activewindow_line("workspace>>2\n") is None
    assert parse_activewindow_line("activewindow>>steam_app_1234,Game, Part 2\n") == (
        "steam_app_1234",
        "Game, Part 2",
    )

    base = default_configuration()
    default_prof = base.profile("default")
    gaming_prof = replace(
        default_prof,
        display_name="Gaming",
        auto_match=(AppMatchRule(window_class=r"^steam_app_.*|gamescope$"),),
    )
    cfg = replace(
        base,
        profiles=(("default", default_prof), ("gaming", gaming_prof)),
    )
    assert match_profile_for_window(cfg, "steam_app_221100", "DayZ") == "gaming"
    assert match_profile_for_window(cfg, "kitty", "zsh") == "default"


@pytest.mark.asyncio
async def test_hyprland_auto_profile_monitor_pin_and_unix_socket(tmp_path: Path) -> None:
    base = default_configuration()
    default_prof = base.profile("default")
    gaming_prof = replace(
        default_prof,
        display_name="Gaming",
        auto_match=(AppMatchRule(window_class="gamescope"),),
    )
    cfg = replace(base, profiles=(("default", default_prof), ("gaming", gaming_prof)))

    class _FakeService:
        def __init__(self, initial: Configuration) -> None:
            self.cfg = initial
            self.selected: list[str] = []

        def configuration_document(self) -> str:
            return dump_toml(self.cfg)

        async def select_profile(self, profile_id: str) -> int:
            self.selected.append(profile_id)
            self.cfg = replace(self.cfg, active_profile=profile_id)
            return len(self.selected)

    svc = _FakeService(cfg)
    sock_path = tmp_path / ".socket2.sock"
    monitor = HyprlandAutoProfileMonitor(svc, socket_path=sock_path)

    # Pinned suppresses switching.
    monitor.set_pinned(True)
    assert await monitor.handle_event_line("activewindow>>gamescope,Game\n") is False
    assert svc.selected == []

    # Unpinned switches to gaming, then back to default on kitty.
    monitor.set_pinned(False)
    assert await monitor.handle_event_line("activewindow>>gamescope,Game\n") is True
    assert svc.selected == ["gaming"]
    assert await monitor.handle_event_line("activewindow>>kitty,zsh\n") is True
    assert svc.selected == ["gaming", "default"]

    # Firmware mode disables auto-switching.
    svc.cfg = replace(svc.cfg, mode="firmware")
    assert await monitor.handle_event_line("activewindow>>gamescope,Game\n") is False
    svc.cfg = replace(svc.cfg, mode="software")

    # Live Unix socket streaming test.
    async def _serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"workspace>>1\nactivewindow>>gamescope,Live\n")
        await writer.drain()
        await asyncio.sleep(0.05)
        writer.close()

    server = await asyncio.start_unix_server(_serve, path=str(sock_path))
    try:
        await monitor.start()
        await asyncio.sleep(0.03)
        assert svc.selected[-1] == "gaming"
    finally:
        await monitor.stop()
        server.close()
        await server.wait_closed()
