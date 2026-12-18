"""Compose and run physically discovered sources for the first remapping slice."""

import asyncio
import logging
from collections.abc import Callable, Mapping
from contextlib import suppress

from naga_control.adapters.evdev.discovery import EventNode, NagaConnection
from naga_control.application.session_helpers import (
    PreparedSource as PreparedSource,
)
from naga_control.application.session_helpers import (
    RunningSourceReader as RunningSourceReader,
)
from naga_control.application.session_helpers import (
    SessionDeviceActions as SessionDeviceActions,
)
from naga_control.application.session_helpers import (
    SourceProxyReadinessWaiter as SourceProxyReadinessWaiter,
)
from naga_control.application.session_helpers import (
    SourceReaderFactory as SourceReaderFactory,
)
from naga_control.application.session_helpers import (
    create_source_reader as create_source_reader,
)
from naga_control.application.session_helpers import (
    mapped_nodes,
)
from naga_control.application.session_helpers import (
    sanitized_errno as _sanitized_errno,
)
from naga_control.application.session_helpers import (
    sanitized_interface as _sanitized_interface,
)
from naga_control.domain.intents import (
    DeviceActionIntent,
    DpiClutchIntent,
    KeyOutputIntent,
    MacroIntent,
    MouseButtonOutputIntent,
    ScrollOutputIntent,
    TextOutputIntent,
    TurboIntent,
)
from naga_control.domain.macros import MacroDefinition
from naga_control.domain.profiles import LogicalControlId, Profile
from naga_control.ports.forwarding import ForwardingProxyFactory
from naga_control.ports.output import KeyboardOutput, MouseOutput
from naga_control.service.action_dispatcher import ActionDispatcher, HypershiftState
from naga_control.service.macro_scheduler import MacroScheduler
from naga_control.service.system_actions import launch_detached
from naga_control.service.text_typer import TextTyper
from naga_control.service.turbo_scheduler import TurboScheduler

logger = logging.getLogger(__name__)


class FirstSliceSession:
    """Own mapped source tasks and shared replacement outputs for one connection."""

    def __init__(
        self,
        connection: NagaConnection,
        profile: Profile,
        keyboard: KeyboardOutput,
        mouse: MouseOutput,
        device_actions: SessionDeviceActions,
        source_opener: Callable[[EventNode], PreparedSource],
        proxy_factory: ForwardingProxyFactory,
        readiness_waiter: SourceProxyReadinessWaiter,
        reader_factory: SourceReaderFactory = create_source_reader,
        *,
        on_failure: Callable[["FirstSliceSession"], None] | None = None,
        macros: Mapping[str, MacroDefinition] | None = None,
    ) -> None:
        self._connection = connection
        self._profile = profile
        self._keyboard = keyboard
        self._mouse = mouse
        self._device_actions = device_actions
        self._source_opener = source_opener
        self._proxy_factory = proxy_factory
        self._readiness_waiter = readiness_waiter
        self._reader_factory = reader_factory
        self._on_failure = on_failure
        self._hypershift = HypershiftState()
        self._macro_scheduler = MacroScheduler(keyboard, mouse, macros)
        self._text_typer = TextTyper(keyboard)
        self._vendor_dispatcher = ActionDispatcher(profile, hypershift_state=self._hypershift)
        self._vendor_turbo = TurboScheduler(keyboard, mouse)
        self._tasks: list[asyncio.Task[object]] = []
        self._readers: list[RunningSourceReader] = []
        self._errors: list[BaseException] = []
        self._started = False
        self._stopped = False
        self._stop_task: asyncio.Task[None] | None = None
        self._task_interfaces: dict[asyncio.Task[object], str] = {}
        self._failure_notified = False

    @property
    def errors(self) -> tuple[BaseException, ...]:
        """Reader-task failures collected until the session is stopped."""
        return tuple(self._errors)

    @property
    def running(self) -> bool:
        """Whether the full pipeline is still reading every source."""
        return (
            self._started
            and not self._stopped
            and bool(self._tasks)
            and all(not task.done() for task in self._tasks)
        )

    async def start(self) -> None:
        if self._stopped:
            raise RuntimeError("first-slice session is stopped")
        if self._started:
            raise RuntimeError("first-slice session is already active")
        self._started = True
        try:
            await self._device_actions.start()
            if self._stopped:
                raise RuntimeError("first-slice session is stopped")
            for node in mapped_nodes(self._connection, self._profile):
                source = self._source_opener(node)
                try:
                    if self._reader_factory is create_source_reader:
                        reader = create_source_reader(
                            source,
                            self._profile,
                            self._keyboard,
                            self._mouse,
                            self._device_actions,
                            self._proxy_factory,
                            self._readiness_waiter,
                            macro_scheduler=self._macro_scheduler,
                            hypershift_state=self._hypershift,
                            text_typer=self._text_typer,
                        )
                    else:
                        reader = self._reader_factory(
                            source,
                            self._profile,
                            self._keyboard,
                            self._mouse,
                            self._device_actions,
                            self._proxy_factory,
                            self._readiness_waiter,
                        )
                except BaseException:
                    with suppress(Exception):
                        source.close()
                    raise
                self._readers.append(reader)
                reader.start()
                task = asyncio.create_task(reader.run())
                self._tasks.append(task)
                self._task_interfaces[task] = _sanitized_interface(source.node.interface_number)
            for task in self._tasks:
                task.add_done_callback(self._record_error)
        except BaseException:
            with suppress(Exception):
                await self.stop()
            raise

    async def stop(self) -> None:
        await asyncio.shield(self._request_stop())

    def _request_stop(self) -> asyncio.Task[None]:
        if self._stop_task is None:
            self._stopped = True
            # Cancel synchronously before yielding, including never-entered readers.
            for task in self._tasks:
                task.cancel()
            self._stop_task = asyncio.create_task(self._stop())
            self._stop_task.add_done_callback(
                lambda done: None if done.cancelled() else done.exception()
            )
        return self._stop_task

    async def _stop(self) -> None:
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self._task_interfaces.clear()
        first_error: Exception | None = None
        cleanup = [reader.stop for reader in self._readers]
        self._readers.clear()
        cleanup.extend(
            (
                self._vendor_turbo.stop_all,
                self._text_typer.stop_all,
                self._keyboard.release_all,
                self._mouse.release_all,
                self._keyboard.close,
                self._mouse.close,
            )
        )
        for operation in cleanup:
            try:
                operation()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        for closer in (self._text_typer.close, self._device_actions.stop):
            try:
                await closer()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    def set_external_hypershift(self, active: bool) -> None:
        self._hypershift.external_active = bool(active)

    def inject_control(self, control_id: LogicalControlId, value: int) -> None:
        """Dispatch a vendor HID button event that is not exposed over evdev."""
        if not self._started or self._stopped:
            return
        result = self._vendor_dispatcher.dispatch(control_id, value)
        for intent in result.intents:
            if isinstance(intent, KeyOutputIntent):
                self._keyboard.emit(intent)
            elif isinstance(intent, MouseButtonOutputIntent):
                self._mouse.emit(intent)
            elif isinstance(intent, ScrollOutputIntent):
                emit_scroll = getattr(self._mouse, "emit_scroll", None)
                if callable(emit_scroll):
                    emit_scroll(intent.direction, intent.ticks)
            elif isinstance(intent, TextOutputIntent):
                self._text_typer.handle(intent)
            elif isinstance(intent, TurboIntent):
                self._vendor_turbo.handle(intent)
            elif isinstance(intent, MacroIntent):
                self._macro_scheduler.handle(intent)
            elif isinstance(intent, (DpiClutchIntent, DeviceActionIntent)):
                submit = getattr(self._device_actions, "submit_hardware", None)
                if callable(submit):
                    submit(intent)
                elif isinstance(intent, DeviceActionIntent):
                    self._device_actions.submit(intent)
            else:
                launch_detached(intent.command)

    def release_all(self) -> None:
        """Release generated output without tearing down physical forwarding."""
        self._text_typer.stop_all()
        first_error: Exception | None = None
        for release in (self._keyboard.release_all, self._mouse.release_all):
            try:
                release()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    def _record_error(self, task: asyncio.Task[object]) -> None:
        if self._stopped:
            return
        iface = self._task_interfaces.get(task, "unknown")
        outcome = "cancel"
        error: BaseException | None = None
        if task.cancelled():
            error = asyncio.CancelledError("reader cancelled unexpectedly")
            self._errors.append(error)
        else:
            try:
                raised = task.exception()
            except asyncio.CancelledError:
                error = asyncio.CancelledError("reader cancelled unexpectedly")
                self._errors.append(error)
            else:
                if raised is not None:
                    outcome = "error"
                    error = raised
                    self._errors.append(raised)
                else:
                    read_error = getattr(task.result(), "error", None)
                    if isinstance(read_error, BaseException):
                        outcome = "error"
                        error = read_error
                        self._errors.append(read_error)
                    else:
                        outcome = "EOF"
                        error = None
        if self._stopped or self._failure_notified:
            return
        self._failure_notified = True
        name = type(error).__name__ if error is not None else "None"
        errno = _sanitized_errno(error)
        if errno is None:
            logger.warning(
                "input reader stopped unexpectedly: interface=%s outcome=%s error=%s",
                iface,
                outcome,
                name,
            )
        else:
            logger.warning(
                "input reader stopped unexpectedly: interface=%s outcome=%s error=%s errno=%s",
                iface,
                outcome,
                name,
                errno,
            )
        try:
            if self._on_failure is not None:
                self._on_failure(self)
        except Exception as exc:
            logger.error("input failure callback cleanup failed: %s", type(exc).__name__)
        finally:
            try:
                self.release_all()
            except Exception as exc:
                logger.error("input failure output release cleanup failed: %s", type(exc).__name__)
            self._request_stop()
