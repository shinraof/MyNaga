"""Unit tests for Phase 2 features: wired 6/2 plates, core clicks, keyset, turbo, clutch, launch."""

import asyncio

import pytest
from evdev import ecodes

from naga_control.adapters.evdev.discovery import EventNode, NagaConnection
from naga_control.adapters.evdev.signatures import translations_for
from naga_control.adapters.hidraw.backend import HidrawProtocol25Backend
from naga_control.adapters.hidraw.protocol25 import Protocol25Client
from naga_control.adapters.uinput.keyboard import resolve_key_codes
from naga_control.config.serialize import dump_toml
from naga_control.config.toml import parse_toml
from naga_control.domain.actions import (
    DeviceAction,
    DpiClutchAction,
    KeyAction,
    KeyComboAction,
    LaunchAction,
    MouseButtonAction,
)
from naga_control.domain.defaults import default_configuration
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.intents import (
    DpiClutchIntent,
    KeyOutputIntent,
    LaunchIntent,
    MouseButtonOutputIntent,
    TurboIntent,
)
from naga_control.domain.profiles import Binding, Bindings, Profile
from naga_control.gui.key_labels import AZERTY_FR_SYMBOLS, format_key_token
from naga_control.service.action_dispatcher import ActionDispatcher
from naga_control.service.system_actions import build_launch_argv
from naga_control.service.turbo_scheduler import TurboScheduler
from tests.test_hidraw_backend import _ScriptedTransport  # type: ignore[reportPrivateUsage]


def _make_wired_conn() -> NagaConnection:
    return NagaConnection(
        usb_path="/sys/bus/usb/devices/1-1",
        vendor_id="1532",
        product_id="00e7",
        transport="wired",
        serial="SN123",
        physical_path="pci-0",
        nodes=(
            EventNode(
                event_path="/dev/input/event10",
                usb_path="/sys/bus/usb/devices/1-1",
                interface_number="00",
                vendor_id="1532",
                product_id="00e7",
            ),
        ),
    )


def test_wired_plates_and_core_click_signatures() -> None:
    t6 = translations_for("00e7", 6)
    t2 = translations_for("00e7", 2)
    t12 = translations_for("00e7", 12)
    assert "side_6_6" in t6.values()
    assert "side_2_front" in t2.values()
    assert "side_2_rear" in t2.values()
    for t in (t6, t2, t12):
        assert "left_click" in t.values()
        assert "right_click" in t.values()
        assert "middle_click" in t.values()


def test_primary_click_safety_guard() -> None:
    cfg = default_configuration()
    base = cfg.profile(cfg.active_profile)

    # Remapping left_click without another left mouse button bound is rejected.
    with pytest.raises(ConfigValidationError, match="left click"):
        Profile(
            display_name=base.display_name,
            plate_layout=base.plate_layout,
            bindings=Bindings(
                common=(*base.bindings.common, Binding("left_click", KeyAction("a"))),
                plate_2=base.bindings.plate_2,
                plate_6=base.bindings.plate_6,
                plate_12=base.bindings.plate_12,
            ),
            dpi=base.dpi,
            scroll=base.scroll,
            lighting=base.lighting,
            power=base.power,
        )

    # Remapping left_click IS allowed when another button is bound to left click.
    swapped = Profile(
        display_name=base.display_name,
        plate_layout=base.plate_layout,
        bindings=Bindings(
            common=(
                *base.bindings.common,
                Binding("left_click", MouseButtonAction("right")),
                Binding("right_click", MouseButtonAction("left")),
            ),
            plate_2=base.bindings.plate_2,
            plate_6=base.bindings.plate_6,
            plate_12=base.bindings.plate_12,
        ),
        dpi=base.dpi,
        scroll=base.scroll,
        lighting=base.lighting,
        power=base.power,
    )
    assert swapped.bindings.action_for("left_click", 12) == MouseButtonAction("right")


def test_expanded_key_tokens_resolve_in_evdev() -> None:
    codes = resolve_key_codes(ecodes)
    for token in ("f13", "f24", "102nd", "volume_up", "mic_mute", "media_play_pause", "caps_lock"):
        assert token in codes


def test_toml_round_trip_for_phase2_actions() -> None:
    cfg = default_configuration()
    base = cfg.profile(cfg.active_profile)
    updated = Profile(
        display_name=base.display_name,
        plate_layout=12,
        bindings=Bindings(
            common=base.bindings.common,
            plate_2=base.bindings.plate_2,
            plate_6=base.bindings.plate_6,
            plate_12=(
                Binding("side_12_1", KeyAction("f13", turbo_hz=20)),
                Binding("side_12_2", KeyComboAction(("left_ctrl",), "a", turbo_hz=10)),
                Binding("side_12_3", MouseButtonAction("left", turbo_hz=15)),
                Binding("side_12_4", DpiClutchAction(400, 400)),
                Binding("side_12_5", LaunchAction("https://example.com")),
                Binding("side_12_6", DeviceAction("dpi_stage_cycle")),
                Binding("side_12_7", DeviceAction("profile_next")),
                Binding("side_12_8", DeviceAction("profile_previous")),
            ),
        ),
        dpi=base.dpi,
        scroll=base.scroll,
        lighting=base.lighting,
        power=base.power,
    )
    new_cfg = type(cfg)(
        revision=cfg.revision,
        default_profile=cfg.default_profile,
        active_profile=cfg.active_profile,
        profiles=((cfg.active_profile, updated),),
    )
    parsed = parse_toml(dump_toml(new_cfg))
    p = parsed.profile(parsed.active_profile)
    assert p.bindings.action_for("side_12_1", 12) == KeyAction("f13", turbo_hz=20)
    assert p.bindings.action_for("side_12_4", 12) == DpiClutchAction(400, 400)
    assert p.bindings.action_for("side_12_5", 12) == LaunchAction("https://example.com")
    assert p.bindings.action_for("side_12_7", 12) == DeviceAction("profile_next")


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
        self.events: list[MouseButtonOutputIntent] = []

    def emit(self, intent: MouseButtonOutputIntent) -> None:
        self.events.append(intent)

    def release_all(self) -> None:
        pass

    def close(self) -> None:
        pass


async def test_turbo_scheduler_repeats_and_releases_cleanly_on_cancel() -> None:
    kbd = _FakeKeyboard()
    mouse = _FakeMouse()
    scheduler = TurboScheduler(kbd, mouse)
    scheduler.handle(TurboIntent("side_12_1", KeyAction("a", turbo_hz=50), active=True))
    await asyncio.sleep(0.05)
    scheduler.handle(TurboIntent("side_12_1", KeyAction("a", turbo_hz=50), active=False))
    await asyncio.sleep(0)
    await scheduler.close()

    downs = sum(1 for e in kbd.events if e.value == 1)
    ups = sum(1 for e in kbd.events if e.value == 0)
    assert downs >= 1
    assert downs == ups


def test_dispatcher_clutch_launch_and_hidraw_temporary_dpi() -> None:
    cfg = default_configuration()
    base = cfg.profile(cfg.active_profile)
    profile = Profile(
        display_name=base.display_name,
        plate_layout=12,
        bindings=Bindings(
            common=base.bindings.common,
            plate_2=base.bindings.plate_2,
            plate_6=base.bindings.plate_6,
            plate_12=(
                Binding("side_12_1", DpiClutchAction(400, 400)),
                Binding("side_12_2", LaunchAction("kitty")),
            ),
        ),
        dpi=base.dpi,
        scroll=base.scroll,
        lighting=base.lighting,
        power=base.power,
    )
    disp = ActionDispatcher(profile)
    assert disp.dispatch("side_12_1", 1).intents == (DpiClutchIntent(True, 400, 400),)
    assert disp.dispatch("side_12_1", 0).intents == (DpiClutchIntent(False),)
    assert disp.dispatch("side_12_2", 1).intents == (LaunchIntent("kitty"),)
    assert disp.dispatch("side_12_2", 0).intents == ()

    transport = _ScriptedTransport()
    backend = HidrawProtocol25Backend(
        client_factory=lambda _: Protocol25Client(transport, sleep_fn=lambda _: None),
        path_resolver=lambda _u, _p: "/dev/hidraw0",
    )
    assert backend.rescan((_make_wired_conn(),)).status == "available"
    assert backend.cycle_dpi_stage().active_dpi_stage == 2
    assert backend.set_temporary_dpi(400, 400).status == "available"
    assert backend.restore_stage_dpi().status == "available"


def test_launch_argv_and_azerty_key_labels() -> None:
    assert build_launch_argv("https://example.com", which=lambda _: "/usr/bin/uwsm") == [
        "xdg-open",
        "https://example.com",
    ]
    assert build_launch_argv("kitty -e btop", which=lambda _: "/usr/bin/uwsm") == [
        "uwsm",
        "app",
        "--",
        "kitty",
        "-e",
        "btop",
    ]
    assert format_key_token("1", AZERTY_FR_SYMBOLS) == "1 (&)"
    assert format_key_token("volume_up") == "Volume Up"
