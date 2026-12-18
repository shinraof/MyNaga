"""Tests for Naga V3 Pro hardware side-plate detection and profile switching."""

from __future__ import annotations

from dataclasses import replace

import pytest

from naga_control.adapters.hidraw.plate_monitor import (
    HidrawPlateMonitor,
    parse_plate_event,
    parse_vendor_key_report,
)
from naga_control.config import dump_toml, parse_toml
from naga_control.domain.defaults import default_configuration
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.profiles import Configuration, PlateLayout
from naga_control.service.configuration_authority import ConfigurationAuthority


def _two_profile_config() -> Configuration:
    base = default_configuration()
    p12 = replace(
        base.profile(base.active_profile), display_name="MMO", plate_layout=12, trigger_plate=12
    )
    p2 = replace(
        base.profile(base.active_profile), display_name="FPS", plate_layout=2, trigger_plate=2
    )
    return replace(
        base,
        default_profile="mmo",
        active_profile="mmo",
        profiles=(("mmo", p12), ("fps", p2)),
    )


def test_parse_plate_event_decodes_all_captured_reports() -> None:
    assert parse_plate_event(bytes.fromhex("050e0000000000000000000000000000")) == (True, None)
    assert parse_plate_event(bytes.fromhex("050e0100000000000000000000000000")) == (True, 2)
    assert parse_plate_event(bytes.fromhex("050e0300000000000000000000000000")) == (True, 12)
    assert parse_plate_event(bytes.fromhex("050e0400000000000000000000000000")) == (True, 6)
    assert parse_plate_event(bytes.fromhex("050f03")) == (False, None)
    assert parse_plate_event(bytes.fromhex("050e")) == (False, None)
    assert parse_plate_event(bytes.fromhex("050e99")) == (False, None)


def test_trigger_plate_toml_roundtrip_and_validation() -> None:
    cfg = _two_profile_config()
    parsed = parse_toml(dump_toml(cfg))
    assert parsed.profile("mmo").trigger_plate == 12
    assert parsed.profile("fps").trigger_plate == 2

    bad = dump_toml(cfg).replace("trigger_plate = 2", "trigger_plate = 4")
    with pytest.raises(ConfigValidationError, match="trigger_plate"):
        parse_toml(bad)


def test_activate_for_plate_switches_matching_profile_or_updates_active_plate() -> None:
    authority = ConfigurationAuthority(_two_profile_config)
    authority.load()

    rev = authority.activate_for_plate(2, allow_profile_switch=True)
    assert rev == 1
    assert authority.require_current().active_profile == "fps"
    assert authority.require_current().profile("fps").plate_layout == 2

    # Unmatched plate (6) keeps active profile ("fps") and updates its active plate_layout to 6.
    rev2 = authority.activate_for_plate(6, allow_profile_switch=True)
    assert rev2 == 2
    assert authority.require_current().active_profile == "fps"
    assert authority.require_current().profile("fps").plate_layout == 6

    # Redundant same-plate event returns None (no revision bump).
    assert authority.activate_for_plate(6, allow_profile_switch=True) is None


def test_activate_for_plate_respects_pinned_profile() -> None:
    authority = ConfigurationAuthority(_two_profile_config)
    authority.load()

    rev = authority.activate_for_plate(2, allow_profile_switch=False)
    assert rev == 1
    assert authority.require_current().active_profile == "mmo"
    assert authority.require_current().profile("mmo").plate_layout == 2


async def test_hidraw_plate_monitor_handles_attach_and_ignores_detach() -> None:
    authority = ConfigurationAuthority(_two_profile_config)
    authority.load()

    class _FakeService:
        async def handle_plate_attached(
            self, plate_layout: PlateLayout, *, allow_profile_switch: bool = True
        ) -> int | None:
            return authority.activate_for_plate(
                plate_layout, allow_profile_switch=allow_profile_switch
            )

    monitor = HidrawPlateMonitor(_FakeService())
    assert not await monitor.handle_report(bytes.fromhex("050e000000000000"))
    assert authority.require_current().active_profile == "mmo"

    assert await monitor.handle_report(bytes.fromhex("050e010000000000"))
    assert authority.require_current().active_profile == "fps"

    monitor.set_pinned(True)
    assert await monitor.handle_report(bytes.fromhex("050e030000000000"))
    assert authority.require_current().active_profile == "fps"
    assert authority.require_current().profile("fps").plate_layout == 12


def test_parse_vendor_key_report_decodes_top_buttons() -> None:
    assert parse_vendor_key_report(bytes.fromhex("0420000000000000")) == {"dpi_up"}
    assert parse_vendor_key_report(bytes.fromhex("0421000000000000")) == {"dpi_down"}
    assert parse_vendor_key_report(bytes.fromhex("0450000000000000")) == {"profile_button"}
    assert parse_vendor_key_report(bytes.fromhex("0454000000000000")) == {"top_front"}
    assert parse_vendor_key_report(bytes.fromhex("0459000000000000")) == {"ring_finger"}
    assert parse_vendor_key_report(bytes.fromhex("04d2000000000000")) == {"top_rear"}
    assert parse_vendor_key_report(bytes.fromhex("0454d20000000000")) == {"top_front", "top_rear"}
    assert parse_vendor_key_report(bytes.fromhex("0400000000000000")) == set()
    assert parse_vendor_key_report(bytes.fromhex("050e030000000000")) is None


async def test_hidraw_plate_monitor_emits_vendor_control_transitions() -> None:
    events: list[tuple[str, int]] = []

    class _FakeService:
        async def handle_plate_attached(
            self, plate_layout: PlateLayout, *, allow_profile_switch: bool = True
        ) -> int | None:
            del plate_layout, allow_profile_switch
            return None

        def handle_vendor_control(self, control_id: str, value: int) -> None:
            events.append((control_id, value))

    monitor = HidrawPlateMonitor(_FakeService())
    assert await monitor.handle_report(bytes.fromhex("0454000000000000"))
    assert not await monitor.handle_report(bytes.fromhex("0454000000000000"))
    assert await monitor.handle_report(bytes.fromhex("0400000000000000"))
    assert await monitor.handle_report(bytes.fromhex("04d2000000000000"))
    assert await monitor.handle_report(bytes.fromhex("0400000000000000"))
    assert events == [
        ("top_front", 1),
        ("top_front", 0),
        ("top_rear", 1),
        ("top_rear", 0),
    ]


async def test_service_start_syncs_initial_attached_plate() -> None:
    from service_runtime_fakes import Session, Worker
    from service_runtime_fakes import connection as _connection

    from naga_control.domain.hardware import HardwareDpiStage, HardwareState
    from naga_control.service.runtime import NagaService

    worker = Worker()
    worker.rescan_state = HardwareState(
        status="available",
        generation=1,
        transport="hyperspeed",
        dpi=HardwareDpiStage(800, 800),
        dpi_stages=(HardwareDpiStage(800, 800),),
        active_dpi_stage=1,
        max_dpi=50000,
        scroll_mode="tactile",
        scroll_mode_options=("tactile",),
        scroll_acceleration=False,
        scroll_smart_reel=False,
        attached_plate=6,
    )
    service = NagaService(
        lambda: (_connection(),),
        _two_profile_config,
        worker,
        lambda _conn, _cfg: Session(),
    )

    state = await service.start()
    try:
        assert state.attached_plate == 6
        cfg = parse_toml(service.configuration_document())
        assert cfg.active_profile == "mmo"
        assert cfg.profile("mmo").plate_layout == 6
    finally:
        await service.stop()
