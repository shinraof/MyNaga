"""Lifecycle core for one active Naga transport and its remapping session."""

import asyncio
import contextlib
import logging
from collections.abc import Callable

from naga_control.adapters.evdev.discovery import NagaConnection
from naga_control.domain.hardware import DeviceMode, HardwareState, SettingsFailure
from naga_control.domain.profiles import Configuration, LogicalControlId, PlateLayout
from naga_control.ports.config_store import ConfigurationStore
from naga_control.ports.hardware import NagaTopology
from naga_control.service.calibration import adopt_observed_settings, passthrough_configuration
from naga_control.service.configuration_authority import ConfigurationAuthority
from naga_control.service.configuration_authority import (
    StaleConfigurationRevisionError as StaleConfigurationRevisionError,
)
from naga_control.service.configuration_authority import (
    UnknownProfileError as UnknownProfileError,
)
from naga_control.service.contracts import RemappingSession, ServiceHardwareWorker
from naga_control.service.notifications import (
    OsdNotifier,
    notify_dpi_change,
    notify_profile_or_plate,
)
from naga_control.service.power_lifecycle import select_active_connection
from naga_control.service.session_lifecycle import SessionLifecycle
from naga_control.service.snapshot import snapshot_document

logger = logging.getLogger(__name__)


class NagaService:
    def __init__(
        self,
        discover: Callable[[], tuple[NagaConnection, ...]],
        load_configuration: Callable[[], Configuration | None],
        worker: ServiceHardwareWorker,
        session_factory: Callable[[NagaConnection, Configuration], RemappingSession],
        store: ConfigurationStore | None = None,
        state_poll_interval: float = 30.0,
        notifier: OsdNotifier | None = None,
    ) -> None:
        self._discover = discover
        self._config = ConfigurationAuthority(load_configuration, store)
        self._worker = worker
        self._session_factory = session_factory
        self._state: HardwareState | None = None
        self._settings_failures: tuple[SettingsFailure, ...] = ()
        self._started = False
        self._calibrating = False
        self._state_poll_task: asyncio.Task[None] | None = None
        self._state_poll_interval = state_poll_interval
        self._lock = asyncio.Lock()
        self._observed_mode: DeviceMode | None = None
        self._mode_error: str | None = None
        self._mode_write_failed = False
        self._needs_rescan = False
        self._topology_epoch = 0
        self._sessions = SessionLifecycle(self._fence_session)
        self._stop_task: asyncio.Task[Exception | None] | None = None
        self._cleanup_tasks: set[asyncio.Task[None]] = set()
        self._input_failure_session: RemappingSession | None = None
        self._profile_pinned = False
        self._pin_callbacks: list[Callable[[bool], None]] = []
        self._notifier = notifier

    async def start(self) -> HardwareState:
        starting = False
        try:
            async with self._lock:
                if self._stop_task is not None or self._started:
                    raise RuntimeError("Naga service is already active or stopped")
                starting = True
                self._started = True
                self._config.load()
                await self._worker.start()
                state = await self._apply_topology(self._discover())
                if state.attached_plate is not None and self._mode_ready() and self._config.require_current().mode == "software" and self._config.activate_for_plate(state.attached_plate, allow_profile_switch=not self._profile_pinned) is not None:
                    state = await self._apply_topology(self._discover())
                if self._stop_task is not None:
                    raise RuntimeError("Naga service is stopping")
                self._state_poll_task = asyncio.create_task(self._poll_observed_state())
                return state
        except BaseException:
            if starting:
                with contextlib.suppress(Exception):
                    await self.stop()
            raise

    async def _poll_observed_state(self) -> None:
        while True:
            await asyncio.sleep(self._state_poll_interval)
            async with self._lock:
                state = self._state
                if state is None or state.status == "absent":
                    continue
                if self._needs_rescan or state.status == "unavailable":
                    if (self._needs_rescan or not self._mode_write_failed):
                        with contextlib.suppress(Exception):
                            await self._apply_topology(self._discover())
                    continue
                if state.status != "available":
                    continue
                try:
                    mode = await self._worker.read_device_mode()
                    self._observed_mode = mode
                    if mode != self._config.require_current().mode:
                        self._mode_error = f"device mode drifted to {mode}"
                        await self._sessions.stop()
                        if self._config.require_current().mode == "firmware" and not self._mode_write_failed:
                            await self._reassert_firmware_mode()
                        elif not self._mode_write_failed:
                            await self._apply_topology(self._discover())
                        continue
                    self._mode_error = None
                    self._state = await self._worker.refresh_state()
                    if self._state.status != "available":
                        await self._sessions.stop()
                    elif self._sessions.current is None and mode == "software" and not self._mode_write_failed and select_active_connection(connections := self._discover(), self._state.transport) is not None:
                        await self._apply_topology(connections)
                except Exception as exc:
                    self._observed_mode = None
                    self._mode_error = str(exc)
                    await self._sessions.stop()
                    logger.warning("periodic state refresh failed: %s", type(exc).__name__)

    async def _reassert_firmware_mode(self) -> None:
        try:
            self._observed_mode = await self._worker.set_device_mode("firmware")
            if self._observed_mode != "firmware":
                raise RuntimeError("device mode write did not verify")
            self._mode_error = None
        except Exception as exc:
            self._observed_mode = None
            self._mode_write_failed = True
            self._mode_error = f"device mode: {exc}"

    async def apply_topology(self, connections: tuple[NagaConnection, ...]) -> HardwareState:
        async with self._lock:
            return await self._apply_topology(connections)

    def _fence_session(self) -> None:
        self._worker.mark_topology_stale()
        self._needs_rescan = True

    async def _require_mutable(self) -> None:
        if self._stop_task is not None or not self._started:
            raise RuntimeError("Naga service is not active")
        await self._sessions.wait()
        if self._stop_task is not None:
            raise RuntimeError("Naga service is stopping")

    async def _apply_topology(self, connections: tuple[NagaConnection, ...]) -> HardwareState:
        await self._require_mutable()
        await self._sessions.stop()
        state = await self._rescan(connections)
        if self._mode_ready() and self._config.require_current().mode == "software":
            await self._apply_profile_settings()
            if self._mode_ready() and (active_conn := select_active_connection(connections, state.transport)) is not None:
                await self._start_session(active_conn)
        return state

    async def _start_session(self, connection: NagaConnection) -> None:
        await self._sessions.wait()
        configuration = self._config.require_current()
        if self._calibrating:
            configuration = passthrough_configuration(configuration)
        session = self._session_factory(connection, configuration)
        try:
            await self._sessions.start(session)
        except BaseException as exc:
            self._mode_error = f"input forwarding: {exc}"
            raise

    def _mode_ready(self) -> bool:
        return not self._sessions.unsafe and self._state is not None and self._state.status == "available" and self._observed_mode == self._config.require_current().mode

    async def _apply_profile_settings(self) -> None:
        await self._sessions.wait()
        configuration = self._config.current
        assert configuration is not None
        if self._calibrating:
            return
        profile = configuration.profile(configuration.active_profile)
        state, failures = await self._worker.apply_profile_settings(profile)
        self._settings_failures = failures
        self._state = state
        if state.status != "available":
            self._observed_mode = None
            self._mode_error = "device mode unknown: profile settings lost hardware access"
            await self._sessions.stop()
        for failure in failures:
            logger.warning("profile setting %s failed: %s", failure.setting, failure.message)

    def mark_topology_stale(self) -> None:
        if self._started:
            self._fence_session()
            self._topology_epoch += 1
            self._observed_mode = None
            self._mode_error = "OpenRazer topology changed"
            self._schedule_stop()

    def _schedule_stop(self) -> None:
        if task := self._sessions.invalidate(self._lock):
            self._cleanup_tasks.add(task)
            task.add_done_callback(self._cleanup_tasks.discard)

    async def rescan(self, connections: tuple[NagaTopology, ...]) -> HardwareState:
        async with self._lock:
            await self._require_mutable()
            await self._sessions.stop()
            state = await self._rescan(connections)
            if self._mode_ready() and self._config.require_current().mode == "software" and self._sessions.current is None and (conn := select_active_connection(self._discover(), state.transport)) is not None:
                await self._apply_profile_settings()
                if self._mode_ready():
                    await self._start_session(conn)
            return state

    async def _rescan(self, connections: tuple[NagaTopology, ...]) -> HardwareState:
        if not self._started:
            raise RuntimeError("Naga service is not active")
        await self._sessions.wait()
        epoch = self._topology_epoch
        try:
            state = await self._worker.rescan(connections)
        except Exception as exc:
            self._observed_mode = None
            self._mode_error = f"device rescan: {exc}"
            await self._sessions.stop()
            raise
        self._state = state
        self._observed_mode = self._mode_error = None
        self._mode_write_failed = False
        if epoch == self._topology_epoch:
            self._needs_rescan = False
        if state.status != "available":
            self._mode_error = "device mode unavailable: hardware is not available"
            await self._sessions.stop()
            return state
        desired = self._config.require_current().mode
        await self._sessions.wait()
        if desired == "firmware":
            await self._sessions.stop()
            self._settings_failures = ()
        try:
            observed = await self._worker.read_device_mode()
            self._observed_mode = observed
            if observed != desired:
                await self._sessions.stop()
                try:
                    self._observed_mode = await self._worker.set_device_mode(desired)
                except Exception:
                    self._mode_write_failed = True
                    raise
                if self._observed_mode != desired:
                    raise RuntimeError("device mode write did not verify")
        except Exception as exc:
            self._observed_mode = None
            self._mode_error = f"device mode: {exc}"
            await self._sessions.stop()
        return state

    def release_all(self) -> None:
        self._sessions.release_all()

    async def handle_power_suspend(self) -> None:
        self._sessions.release_all()
        async with self._lock:
            if self._stop_task is None and self._started:
                await self._sessions.stop()
                self._observed_mode, self._mode_error = None, "system suspending"

    async def handle_power_resume(self) -> None:
        async with self._lock:
            if not self._started or self._stop_task is not None:
                return
            self._mode_write_failed = False
            self._needs_rescan = True
            await self._apply_topology(self._discover())

    async def begin_calibration(self) -> bool:
        async with self._lock:
            await self._require_mutable()
            if self._config.require_current().mode == "firmware":
                raise RuntimeError("calibration requires software mode")
            self._calibrating = True
            await self._apply_topology(self._discover())
            return True

    async def end_calibration(self) -> bool:
        async with self._lock:
            await self._require_mutable()
            if self._config.require_current().mode == "firmware":
                raise RuntimeError("calibration requires software mode")
            self._calibrating = False
            connections = self._discover()
            await self._rescan(connections)
            if adopted := adopt_observed_settings(self._config.require_current(), self._state):
                self._config.save(adopted)
            await self._apply_topology(connections)
            return False

    def record_hardware_state(self, state: HardwareState) -> None:
        if self._started and self._mode_ready() and self._config.require_current().mode == "software" and (self._state is None or state.generation >= self._state.generation):
            prev, self._state = self._state, state
            notify_dpi_change(self._notifier, prev, state)
            if state.status != "available":
                self._fence_session()
                self._topology_epoch += 1
                self._observed_mode = None
                self._mode_error = "device action lost hardware access"
                self._schedule_stop()

    def record_input_failure(self, session: RemappingSession) -> None:
        if not self._started or self._stop_task is not None or self._sessions.current is not session or self._input_failure_session is session:
            return
        self._input_failure_session = session
        self._fence_session()
        self._topology_epoch += 1
        self._observed_mode = None
        self._mode_error = "input forwarding stopped unexpectedly; recovery pending"
        self._schedule_stop()

    def configuration_document(self) -> str:
        return self._config.document()

    def configuration_revision(self) -> int:
        return self._config.revision()

    async def apply_configuration(self, expected_revision: int, document: str) -> int:
        configuration = self._config.parse(document)
        async with self._lock:
            self._config.validate_revision(expected_revision, configuration)
            await self._require_mutable()
            revision = self._config.apply(expected_revision, configuration)
            await self._apply_topology(self._discover())
            return revision

    async def select_profile(self, profile_id: str) -> int:
        async with self._lock:
            await self._require_mutable()
            revision = self._config.select_profile(profile_id)
            await self._apply_topology(self._discover())
            cfg = self._config.require_current()
            notify_profile_or_plate(self._notifier, cfg, profile_changed=True, plate_layout=cfg.profile(profile_id).plate_layout)
            return revision

    def handle_vendor_control(self, control_id: LogicalControlId, value: int) -> None:
        if self._started and (session := self._sessions.current) is not None and callable(inject := getattr(session, "inject_control", None)):
            inject(control_id, value)

    async def handle_plate_attached(self, plate_layout: PlateLayout, *, allow_profile_switch: bool = True) -> int | None:
        async with self._lock:
            current = self._config.current
            if current is None or current.mode != "software" or not self._started:
                return None
            prev_active = current.active_profile
            if (revision := self._config.activate_for_plate(plate_layout, allow_profile_switch=allow_profile_switch)) is not None:
                await self._apply_topology(self._discover())
                updated = self._config.require_current()
                notify_profile_or_plate(self._notifier, updated, profile_changed=updated.active_profile != prev_active, plate_layout=plate_layout)
            return revision

    def add_pin_listener(self, callback: Callable[[bool], None]) -> None:
        self._pin_callbacks.append(callback)

    def set_profile_pinned(self, pinned: bool) -> bool:
        self._profile_pinned = bool(pinned)
        for callback in self._pin_callbacks:
            callback(self._profile_pinned)
        return self._profile_pinned

    def snapshot(self) -> dict[str, object]:
        return snapshot_document(self._state, self._config.current, self._settings_failures, self._calibrating, self._observed_mode, self._mode_error, self._sessions.current is not None, self._profile_pinned)

    async def stop(self) -> None:
        if self._stop_task is None:
            self._stop_task = asyncio.create_task(self._shutdown())
        if not self._stop_task.done() and (error := await asyncio.shield(self._stop_task)):
            raise error

    async def _shutdown(self) -> Exception | None:
        if (poll_task := self._state_poll_task) is not None:
            self._state_poll_task = None
            poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await poll_task
        async with self._lock:
            with contextlib.suppress(Exception):
                await self._sessions.stop()
            self._started = False
            with contextlib.suppress(Exception):
                await self._worker.stop()
        if not self._cleanup_tasks:
            return None
        results = await asyncio.gather(*tuple(self._cleanup_tasks), return_exceptions=True)
        return next((item for item in results if isinstance(item, Exception)), None)
