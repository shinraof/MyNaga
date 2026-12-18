"""Regression test: button-triggered profile_next/previous must not self-deadlock."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from naga_control.adapters.evdev.discovery import EventNode, NagaConnection
from naga_control.domain.actions import DeviceAction
from naga_control.domain.defaults import default_configuration
from naga_control.domain.hardware import HardwareDpiStage, HardwareState
from naga_control.domain.profiles import Binding, Configuration, Profile
from naga_control.service.device_action_executor import DeviceActionExecutor, DeviceActionIntent


class _FakeWorker:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False

    async def start(self) -> None:
        self.started = True

    async def rescan(self, connections: object) -> HardwareState:
        del connections
        return HardwareState(
            status="available",
            transport="hyperspeed",
            dpi=HardwareDpiStage(800, 800),
            max_dpi=30000,
            active_dpi_stage=1,
            dpi_stages=(HardwareDpiStage(800, 800),),
            scroll_mode="tactile",
            scroll_mode_options=("tactile",),
            scroll_acceleration=False,
            scroll_smart_reel=False,
            battery_percent=90,
            charging=False,
            generation=1,
        )

    async def read_device_mode(self) -> str:
        return "software"

    async def set_device_mode(self, mode: str) -> str:
        return mode

    async def apply_profile_settings(
        self, profile: Profile
    ) -> tuple[HardwareState, tuple[object, ...]]:
        del profile
        return await self.rescan(()), ()

    async def refresh_state(self) -> HardwareState:
        return await self.rescan(())

    async def start_battery_polling(self, interval: float = 0.0) -> None:
        del interval

    def mark_topology_stale(self) -> None:
        pass

    async def stop(self) -> None:
        self.stopped = True


async def test_profile_cycle_via_device_action_executor_does_not_deadlock() -> None:
    base = default_configuration()
    p1 = replace(
        base.profile("default"),
        display_name="First",
        bindings=replace(
            base.profile("default").bindings,
            common=(Binding("top_front", DeviceAction("profile_next")),),
        ),
    )
    p2 = replace(base.profile("default"), display_name="Second")
    cfg = replace(base, active_profile="default", profiles=(("default", p1), ("second", p2)))

    sessions: list[_FakeSession] = []

    class _FakeSession:
        def __init__(self, executor: DeviceActionExecutor) -> None:
            self.executor = executor
            self.stopped = False

        async def start(self) -> None:
            await self.executor.start()

        async def stop(self) -> None:
            self.stopped = True
            await self.executor.stop()

        def fence(self) -> None:
            pass

    worker = _FakeWorker()
    bg_tasks: set[asyncio.Task[None]] = set()
    from naga_control.service.runtime import NagaService

    svc: NagaService | None = None

    async def _do_cycle(direction: int) -> None:
        assert svc is not None
        await svc.select_profile("second" if direction > 0 else "default")

    async def _cycle(direction: int) -> None:
        task = asyncio.create_task(_do_cycle(direction))
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)

    def session_factory(_conn: NagaConnection, _cfg: Configuration) -> _FakeSession:
        ex = DeviceActionExecutor(worker, on_profile_cycle=_cycle)  # type: ignore[arg-type]
        sess = _FakeSession(ex)
        sessions.append(sess)
        return sess

    conn = NagaConnection(
        usb_path="/sys/bus/usb/1-1",
        vendor_id="1532",
        product_id="00e8",
        transport="hyperspeed",
        serial=None,
        physical_path="/sys/bus/usb/1-1",
        nodes=(EventNode("/dev/input/event0", "/sys/bus/usb/1-1", "00", "1532", "00e8"),),
    )
    svc = NagaService(lambda: (conn,), lambda: cfg, worker, session_factory)  # type: ignore[arg-type]
    await svc.start()
    try:
        assert len(sessions) == 1
        assert sessions[0].executor.submit_hardware(DeviceActionIntent("profile_next"))
        # Wait for detached profile switch to complete without deadlocking
        await asyncio.wait_for(
            _wait_until(
                lambda: svc.configuration_document().find('active_profile = "second"') != -1
            ),
            timeout=2.0,
        )
        assert sessions[0].stopped
        assert len(sessions) == 2
    finally:
        await svc.stop()


async def _wait_until(pred: object) -> None:
    assert callable(pred)
    while not pred():
        await asyncio.sleep(0.01)
