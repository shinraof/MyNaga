"""Unit tests for dual-transport session selection and systemd-logind sleep/wake lifecycle."""

import asyncio
from dataclasses import dataclass

from dbus_next.constants import MessageType
from dbus_next.message import Message

from naga_control.adapters.evdev.discovery import EventNode, NagaConnection
from naga_control.domain.defaults import default_configuration
from naga_control.domain.hardware import (
    DeviceMode,
    HardwareDpiStage,
    HardwareScrollMode,
    HardwareState,
    SettingsFailure,
)
from naga_control.domain.profiles import Profile
from naga_control.ports.hardware import NagaTopology
from naga_control.service.hardware_worker import HardwareWorker
from naga_control.service.power_lifecycle import LogindLifecycleMonitor
from naga_control.service.runtime import NagaService


class _DualTransportBackend:
    def __init__(self) -> None:
        self.mode: DeviceMode = "software"
        self.rescan_calls: list[tuple[NagaTopology, ...]] = []
        self.apply_calls = 0

    def rescan(self, connections: tuple[NagaTopology, ...]) -> HardwareState:
        self.rescan_calls.append(connections)
        if not connections:
            return HardwareState(status="absent", generation=len(self.rescan_calls))
        selected = next((c for c in connections if c.transport == "wired"), connections[0])
        return HardwareState(
            status="available",
            generation=len(self.rescan_calls),
            transport=selected.transport,
            dpi=HardwareDpiStage(800, 800),
            dpi_stages=(HardwareDpiStage(800, 800),),
            active_dpi_stage=1,
            max_dpi=50000,
            scroll_mode="tactile",
            scroll_mode_options=("tactile", "free_spin", "precision_tactile"),
            scroll_acceleration=True,
            scroll_smart_reel=True,
            poll_rate=1000,
        )

    def refresh_state(self) -> HardwareState:
        return self.rescan(self.rescan_calls[-1])

    def read_device_mode(self) -> DeviceMode:
        return self.mode

    def set_device_mode(self, mode: DeviceMode) -> DeviceMode:
        self.mode = mode
        return mode

    def move_dpi_stage(self, direction: int) -> HardwareState:
        return self.refresh_state()

    def set_scroll_mode(self, mode: HardwareScrollMode) -> HardwareState:
        return self.refresh_state()

    def move_scroll_mode(self, direction: int) -> HardwareState:
        return self.refresh_state()

    def apply_profile_settings(
        self, profile: Profile
    ) -> tuple[HardwareState, tuple[SettingsFailure, ...]]:
        self.apply_calls += 1
        return self.refresh_state(), ()

    def invalidate(self) -> None:
        pass

    def close(self) -> None:
        pass


@dataclass
class _FakeSession:
    connection: NagaConnection
    started: bool = False
    stopped: bool = False
    released: int = 0

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    def release_all(self) -> None:
        self.released += 1


def _conn(transport: str) -> NagaConnection:
    pid = "00e7" if transport == "wired" else "00e8"
    return NagaConnection(
        usb_path=f"/sys/bus/usb/devices/{transport}",
        vendor_id="1532",
        product_id=pid,
        transport=transport,  # type: ignore[arg-type]
        serial="SN123",
        physical_path="pci-0",
        nodes=(
            EventNode(
                event_path=f"/dev/input/event-{transport}",
                usb_path=f"/sys/bus/usb/devices/{transport}",
                interface_number="00",
                vendor_id="1532",
                product_id=pid,
            ),
        ),
    )


async def test_service_dual_transport_and_suspend_resume() -> None:
    backend = _DualTransportBackend()
    worker = HardwareWorker(backend)
    sessions: list[_FakeSession] = []
    conns = (_conn("hyperspeed"), _conn("wired"))

    def make_session(conn: NagaConnection, _cfg: object) -> _FakeSession:
        sess = _FakeSession(conn)
        sessions.append(sess)
        return sess

    service = NagaService(
        lambda: conns,
        default_configuration,
        worker,
        make_session,  # type: ignore[arg-type]
        state_poll_interval=60.0,
    )
    state = await service.start()
    assert state.status == "available"
    assert state.transport == "wired"
    assert len(sessions) == 1
    assert sessions[0].connection.transport == "wired"

    # Simulate sleep: releases outputs and stops session; device drifts to firmware 0:0 during sleep.
    await service.handle_power_suspend()
    assert sessions[0].released == 1
    assert sessions[0].stopped is True
    backend.mode = "firmware"

    # Simulate wake: re-asserts software 3:0 mode and restarts session.
    await service.handle_power_resume()
    assert backend.mode == "software"
    assert len(sessions) == 2
    assert sessions[1].started is True
    await service.stop()


class _FakeBus:
    def __init__(self) -> None:
        self.handlers: list[object] = []
        self.disconnected = False

    def add_message_handler(self, handler: object) -> None:
        self.handlers.append(handler)

    def remove_message_handler(self, handler: object) -> None:
        if handler in self.handlers:
            self.handlers.remove(handler)

    async def call(self, msg: Message) -> Message:
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    def disconnect(self) -> None:
        self.disconnected = True

    def emit_sleep(self, going_to_sleep: bool) -> None:
        msg = Message.new_signal(
            path="/org/freedesktop/login1",
            interface="org.freedesktop.login1.Manager",
            member="PrepareForSleep",
            signature="b",
            body=[going_to_sleep],
        )
        assert msg.message_type == MessageType.SIGNAL
        for handler in list(self.handlers):
            handler(msg)  # type: ignore[operator]


class _FakePowerTarget:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def handle_power_suspend(self) -> None:
        self.events.append("suspend")

    async def handle_power_resume(self) -> None:
        self.events.append("resume")


async def test_logind_monitor_dispatches_sleep_and_resume() -> None:
    bus = _FakeBus()
    target = _FakePowerTarget()

    async def fake_bus_factory() -> _FakeBus:
        return bus

    monitor = LogindLifecycleMonitor(target, bus_factory=fake_bus_factory)  # type: ignore[arg-type]
    await monitor.start()
    bus.emit_sleep(True)
    bus.emit_sleep(False)
    await asyncio.sleep(0)
    await monitor.stop()

    assert target.events == ["suspend", "resume"]
    assert bus.disconnected is True


async def test_logind_monitor_degrades_gracefully_when_bus_unavailable() -> None:
    target = _FakePowerTarget()

    async def broken_bus() -> _FakeBus:
        raise OSError("no system bus")

    monitor = LogindLifecycleMonitor(target, bus_factory=broken_bus)  # type: ignore[arg-type]
    await monitor.start()
    await monitor.stop()
    assert target.events == []
