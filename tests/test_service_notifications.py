"""Tests for desktop OSD notifications on DPI stage, profile, and plate switches."""

from __future__ import annotations

from dataclasses import replace

from naga_control.adapters.evdev.discovery import EventNode, NagaConnection
from naga_control.domain.defaults import default_configuration
from naga_control.domain.hardware import HardwareDpiStage, HardwareState
from naga_control.domain.profiles import Profile
from naga_control.service.notifications import (
    format_dpi_notification,
    format_plate_notification,
    format_profile_notification,
)
from naga_control.service.runtime import NagaService


def _hw_state(stage: int = 1, x: int = 800, y: int = 800, gen: int = 1) -> HardwareState:
    return HardwareState(
        status="available",
        transport="hyperspeed",
        dpi=HardwareDpiStage(x, y),
        max_dpi=30000,
        active_dpi_stage=stage,
        dpi_stages=(HardwareDpiStage(800, 800), HardwareDpiStage(1600, 1200)),
        scroll_mode="tactile",
        scroll_mode_options=("tactile",),
        scroll_acceleration=False,
        scroll_smart_reel=False,
        battery_percent=90,
        charging=False,
        generation=gen,
    )


def test_notification_formatters() -> None:
    assert format_profile_notification("MMO", 12) == ("Naga Profile", "MMO (12-button plate)")
    assert format_plate_notification(6) == ("Naga Side Plate", "6-button plate attached")
    assert format_dpi_notification(_hw_state(1, 800, 800)) == ("Naga DPI", "Stage 1: 800 DPI")
    assert format_dpi_notification(_hw_state(2, 1600, 1200)) == (
        "Naga DPI",
        "Stage 2: 1600 x 1200 DPI",
    )


async def test_service_emits_osd_notifications_on_profile_plate_and_dpi_changes() -> None:
    base = default_configuration()
    p1 = replace(base.profile("default"), display_name="Default", plate_layout=12, trigger_plate=12)
    p2 = replace(base.profile("default"), display_name="FPS", plate_layout=2, trigger_plate=2)
    cfg = replace(base, active_profile="default", profiles=(("default", p1), ("fps", p2)))

    events: list[tuple[str, str, str]] = []

    class _FakeNotifier:
        def notify(self, category: str, summary: str, body: str) -> None:
            events.append((category, summary, body))

    class _FakeWorker:
        async def start(self) -> None:
            pass

        async def stop(self) -> None:
            pass

        async def rescan(self, connections: object) -> HardwareState:
            del connections
            return _hw_state(1, 800, 800, 1)

        async def read_device_mode(self) -> str:
            return "software"

        async def set_device_mode(self, mode: str) -> str:
            return mode

        async def apply_profile_settings(
            self, profile: Profile
        ) -> tuple[HardwareState, tuple[object, ...]]:
            del profile
            return _hw_state(1, 800, 800, 1), ()

        def mark_topology_stale(self) -> None:
            pass

    class _FakeSession:
        async def start(self) -> None:
            pass

        async def stop(self) -> None:
            pass

        def fence(self) -> None:
            pass

    conn = NagaConnection(
        usb_path="/sys/bus/usb/1-1",
        vendor_id="1532",
        product_id="00e8",
        transport="hyperspeed",
        serial=None,
        physical_path="/sys/bus/usb/1-1",
        nodes=(EventNode("/dev/input/event0", "/sys/bus/usb/1-1", "00", "1532", "00e8"),),
    )
    svc = NagaService(
        lambda: (conn,),
        lambda: cfg,
        _FakeWorker(),  # type: ignore[arg-type]
        lambda _c, _cfg: _FakeSession(),  # type: ignore[arg-type]
        notifier=_FakeNotifier(),
    )
    await svc.start()
    try:
        # Unchanged DPI does not notify
        svc.record_hardware_state(_hw_state(1, 800, 800, 2))
        assert events == []

        # Changed DPI stage notifies
        svc.record_hardware_state(_hw_state(2, 1600, 1200, 3))
        assert events[-1] == ("dpi", "Naga DPI", "Stage 2: 1600 x 1200 DPI")

        # Profile switch notifies
        await svc.select_profile("fps")
        assert events[-1] == ("profile", "Naga Profile", "FPS (2-button plate)")

        # Unmatched plate attach updates plate without switching profile -> notifies "plate"
        await svc.handle_plate_attached(6, allow_profile_switch=True)
        assert events[-1] == ("plate", "Naga Side Plate", "6-button plate attached")

        # Matched plate attach switches profile -> notifies "profile"
        await svc.handle_plate_attached(12, allow_profile_switch=True)
        assert events[-1] == ("profile", "Naga Profile", "Default (12-button plate)")
    finally:
        await svc.stop()
