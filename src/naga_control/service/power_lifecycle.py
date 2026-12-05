"""Monitor systemd-logind PrepareForSleep signals for clean suspend/resume recovery."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol, cast

from dbus_next.aio.message_bus import MessageBus
from dbus_next.constants import BusType, MessageType
from dbus_next.message import Message

from naga_control.adapters.evdev.discovery import NagaConnection
from naga_control.domain.hardware import HardwareTransport

logger = logging.getLogger(__name__)

_LOGIN1_BUS = "org.freedesktop.login1"
_LOGIN1_PATH = "/org/freedesktop/login1"
_LOGIN1_INTERFACE = "org.freedesktop.login1.Manager"
_PREPARE_FOR_SLEEP = "PrepareForSleep"


class PowerLifecycleTarget(Protocol):
    async def handle_power_suspend(self) -> None: ...

    async def handle_power_resume(self) -> None: ...


class SystemBusClient(Protocol):
    def add_message_handler(self, handler: Callable[[Message], object]) -> None: ...

    def remove_message_handler(self, handler: Callable[[Message], object]) -> None: ...

    async def call(self, msg: Message) -> Message: ...

    def disconnect(self) -> None: ...


type SystemBusFactory = Callable[[], Awaitable[SystemBusClient]]


async def _default_system_bus() -> SystemBusClient:
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    return cast(SystemBusClient, bus)


class LogindLifecycleMonitor:
    """Subscribe to logind PrepareForSleep so mode 3:0 and uinput state survive sleep."""

    def __init__(
        self,
        target: PowerLifecycleTarget,
        *,
        bus_factory: SystemBusFactory | None = None,
    ) -> None:
        self._target = target
        self._bus_factory = bus_factory or _default_system_bus
        self._bus: SystemBusClient | None = None
        self._handler: Callable[[Message], object] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._stopped = False

    async def start(self) -> None:
        if self._bus is not None:
            return
        self._stopped = False
        try:
            bus = await self._bus_factory()
            match_rule = (
                f"type='signal',sender='{_LOGIN1_BUS}',interface='{_LOGIN1_INTERFACE}',"
                f"member='{_PREPARE_FOR_SLEEP}',path='{_LOGIN1_PATH}'"
            )
            reply = await bus.call(
                Message(
                    destination="org.freedesktop.DBus",
                    path="/org/freedesktop/DBus",
                    interface="org.freedesktop.DBus",
                    member="AddMatch",
                    signature="s",
                    body=[match_rule],
                )
            )
            if reply.message_type == MessageType.ERROR:
                bus.disconnect()
                logger.warning("logind AddMatch failed: %s", reply.body)
                return
        except Exception as exc:
            logger.info("systemd-logind sleep monitor unavailable: %s", exc)
            return

        def on_message(message: Message) -> None:
            if (
                message.message_type != MessageType.SIGNAL
                or message.interface != _LOGIN1_INTERFACE
                or message.member != _PREPARE_FOR_SLEEP
                or not message.body
                or not isinstance(message.body[0], bool)
            ):
                return
            self._dispatch_sleep_event(message.body[0])

        self._handler = on_message
        self._bus = bus
        bus.add_message_handler(on_message)

    def _dispatch_sleep_event(self, going_to_sleep: bool) -> None:
        if self._stopped:
            return
        coro = (
            self._target.handle_power_suspend()
            if going_to_sleep
            else self._target.handle_power_resume()
        )
        task = asyncio.create_task(self._run_guarded(coro, going_to_sleep))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _run_guarded(coro: Awaitable[None], going_to_sleep: bool) -> None:
        try:
            await coro
        except Exception:
            logger.exception(
                "logind power %s handler failed", "suspend" if going_to_sleep else "resume"
            )

    async def stop(self) -> None:
        self._stopped = True
        bus, self._bus = self._bus, None
        handler, self._handler = self._handler, None
        if bus is not None:
            if handler is not None:
                bus.remove_message_handler(handler)
            bus.disconnect()
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)


def select_active_connection(
    connections: tuple[NagaConnection, ...], transport: HardwareTransport | None
) -> NagaConnection | None:
    """Pick the active physical NagaConnection for single or dual-transport topologies."""
    if transport is not None:
        for connection in connections:
            if connection.transport == transport and connection.nodes:
                return connection
        return None
    if len(connections) == 1 and connections[0].nodes:
        return connections[0]
    return None
