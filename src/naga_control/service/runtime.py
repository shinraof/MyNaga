"""Lifecycle core for one active Naga transport and its remapping session."""

import asyncio
import logging
from collections.abc import Callable

from naga_control.adapters.evdev.discovery import NagaConnection
from naga_control.domain import hardware as _hw
from naga_control.domain.profiles import Configuration, LogicalControlId, PlateLayout
from naga_control.ports.config_store import ConfigurationStore
from naga_control.ports.hardware import NagaTopology
from naga_control.service import notifications as _notif
from naga_control.service import runtime_mode_helpers as _mode_helpers
from naga_control.service.configuration_authority import ConfigurationAuthority
from naga_control.service.configuration_authority import (
    StaleConfigurationRevisionError as StaleConfigurationRevisionError,
)
from naga_control.service.configuration_authority import (
    UnknownProfileError as UnknownProfileError,
)
from naga_control.service.contracts import RemappingSession, ServiceHardwareWorker
from naga_control.service.power_lifecycle import select_active_connection
from naga_control.service.session_lifecycle import SessionLifecycle
from naga_control.service.shutdown_helpers import run_service_shutdown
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
        notifier: _notif.OsdNotifier | None = None,
    ) -> None:
        self._discover = discover
        self._config = ConfigurationAuthority(load_configuration, store)
        self._worker = worker
        self._session_factory = session_factory
        self._state: _hw.HardwareState | None = None
        self._settings_failures: tuple[_hw.SettingsFailure, ...] = ()
        self._started = False
        self._calibrating = False
        self._state_poll_task: asyncio.Task[None] | None = None
        self._state_poll_interval = state_poll_interval
        self._lock = asyncio.Lock()
        self._observed_mode: _hw.DeviceMode | None = None
        self._mode_error: str | None = None
        self._mode_write_failed = False
        self._needs_rescan = False
        self._topology_epoch = 0
        self._sessions = SessionLifecycle(self._fence_session)
        self._stop_task: asyncio.Task[Exception | None] | None = None
        self._cleanup_tasks: set[asyncio.Task[None]] = set()
        self._input_failure_session: RemappingSession | None = None
        self._profile_pinned = False
        self._external_hypershift = False
        self._pin_callbacks: list[Callable[[bool], None]] = []
        self._notifier = notifier
        self._battery_alert = _notif.LowBatteryAlertTracker()

    async def start(self) -> _hw.HardwareState:
        starting = False
        try:
            async with self._lock:
                _mode_helpers.check_service_startable(self._stop_task, self._started)
                starting = self._started = True
                self._config.load()
                await self._worker.start()
                state = await self._apply_topology(self._discover())
                if _mode_helpers.should_switch_startup_plate(
                    state, self._mode_ready(), self._config, self._profile_pinned
                ):
                    state = await self._apply_topology(self._discover())
                if self._stop_task is not None:
                    raise RuntimeError("Naga service is stopping")
                self._state_poll_task = asyncio.create_task(self._poll_observed_state())
                return state
        except BaseException:
            if starting:
                try:
                    await self.stop()
                except Exception as exc:
                    logger.error("service startup rollback cleanup failed: %s", type(exc).__name__)
            raise

    async def _poll_observed_state(self) -> None:
        while True:
            await asyncio.sleep(self._state_poll_interval)
            async with self._lock:
                if self._state is None or self._state.status == "absent":
                    continue
                new_state, mode, err, updated = await _mode_helpers.poll_observed_tick(
                    self._state,
                    self._needs_rescan,
                    self._mode_write_failed,
                    self._config.require_current(),
                    self._worker,
                    self._sessions,
                    self._discover,
                    (self._apply_topology, self._reassert_firmware_mode),
                    (self._battery_alert, self._notifier, logger),
                )
                if not updated:
                    self._state, self._observed_mode, self._mode_error = new_state, mode, err

    async def _reassert_firmware_mode(self) -> None:
        self._observed_mode, self._mode_error, failed = await _mode_helpers.reassert_firmware_mode(
            self._worker
        )
        if failed:
            self._mode_write_failed = True

    async def apply_topology(self, connections: tuple[NagaConnection, ...]) -> _hw.HardwareState:
        async with self._lock:
            return await self._apply_topology(connections)

    def _fence_to_recovery(self, error_msg: str) -> None:
        self._fence_session()
        self._topology_epoch += 1
        self._observed_mode, self._mode_error = None, error_msg
        if task := self._sessions.invalidate(self._lock):
            self._cleanup_tasks.add(task)
            task.add_done_callback(self._cleanup_tasks.discard)

    async def _require_mutable(self) -> None:
        if self._stop_task is not None or not self._started:
            raise RuntimeError("Naga service is not active")
        await self._sessions.wait()
        if self._stop_task is not None:
            raise RuntimeError("Naga service is stopping")

    async def _maybe_start_software(
        self, connections: tuple[NagaConnection, ...], transport: _hw.HardwareTransport | None
    ) -> None:
        if (
            self._mode_ready()
            and self._config.require_current().mode == "software"
            and (conn := select_active_connection(connections, transport)) is not None
        ):
            await self._apply_profile_settings()
            if self._mode_ready():
                await self._start_session(conn)

    async def _apply_topology(self, connections: tuple[NagaConnection, ...]) -> _hw.HardwareState:
        await self._require_mutable()
        await self._sessions.stop()
        state = await self._rescan(connections)
        await self._maybe_start_software(connections, state.transport)
        return state

    async def _start_session(self, connection: NagaConnection) -> None:
        try:
            await _mode_helpers.start_remapping_session(
                self._sessions,
                self._session_factory,
                connection,
                self._config.require_current(),
                calibrating=self._calibrating,
                external_hypershift=self._external_hypershift,
            )
        except BaseException as exc:
            self._mode_error = f"input forwarding: {exc}"
            raise

    def _fence_session(self) -> None:
        self._worker.mark_topology_stale()
        self._needs_rescan = True

    def _mode_ready(self) -> bool:
        return (
            not self._sessions.unsafe
            and self._state is not None
            and self._state.status == "available"
            and self._observed_mode == self._config.require_current().mode
        )

    async def _apply_profile_settings(self) -> None:
        await self._sessions.wait()
        if self._calibrating or (configuration := self._config.current) is None:
            return
        (
            self._state,
            self._settings_failures,
            lost,
        ) = await _mode_helpers.apply_active_profile_settings(
            self._worker, self._sessions, configuration, logger
        )
        if lost:
            self._observed_mode, self._mode_error = (
                None,
                "device mode unknown: profile settings lost hardware access",
            )

    def mark_topology_stale(self) -> None:
        if self._started:
            self._fence_to_recovery("OpenRazer topology changed")

    async def rescan(self, connections: tuple[NagaTopology, ...]) -> _hw.HardwareState:
        async with self._lock:
            await self._require_mutable()
            await self._sessions.stop()
            state = await self._rescan(connections)
            if self._sessions.current is None:
                await self._maybe_start_software(self._discover(), state.transport)
            return state

    async def _rescan(self, connections: tuple[NagaTopology, ...]) -> _hw.HardwareState:
        epoch, desired = self._topology_epoch, self._config.require_current().mode
        try:
            state, observed, err, failed, unavailable = await _mode_helpers.rescan_and_sync_mode(
                self._started, self._worker, self._sessions, connections, desired
            )
        except Exception as exc:
            self._observed_mode, self._mode_error = None, f"device rescan: {exc}"
            raise
        self._state, self._mode_write_failed = state, failed
        if epoch == self._topology_epoch:
            self._needs_rescan = False
        if desired == "firmware" and not unavailable:
            self._settings_failures = ()
        self._observed_mode, self._mode_error = observed, err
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

    async def _run_calibration(self, enable: bool) -> bool:
        async with self._lock:
            await self._require_mutable()
            if self._config.require_current().mode == "firmware":
                raise RuntimeError("calibration requires software mode")
            self._calibrating = enable
            return await _mode_helpers.run_calibration_transition(
                enable,
                self._config,
                self._discover,
                self._rescan,
                self._apply_topology,
                lambda: self._state,
            )

    async def begin_calibration(self) -> bool:
        return await self._run_calibration(True)

    async def end_calibration(self) -> bool:
        return await self._run_calibration(False)

    def record_hardware_state(self, state: _hw.HardwareState) -> None:
        if (
            self._started
            and self._mode_ready()
            and self._config.require_current().mode == "software"
            and (self._state is None or state.generation >= self._state.generation)
        ):
            prev, self._state = self._state, state
            _notif.notify_dpi_change(self._notifier, prev, state)
            if state.status != "available":
                self._fence_to_recovery("device action lost hardware access")

    def record_input_failure(self, session: RemappingSession) -> None:
        if (
            not self._started
            or self._stop_task is not None
            or self._sessions.current is not session
            or self._input_failure_session is session
        ):
            return
        self._input_failure_session = session
        self._fence_to_recovery("input forwarding stopped unexpectedly; recovery pending")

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

    async def _apply_and_notify(self, *, profile_changed: bool, plate_layout: PlateLayout) -> None:
        await self._apply_topology(self._discover())
        _notif.notify_profile_or_plate(
            self._notifier,
            self._config.require_current(),
            profile_changed=profile_changed,
            plate_layout=plate_layout,
        )

    async def select_profile(self, profile_id: str) -> int:
        async with self._lock:
            await self._require_mutable()
            revision = self._config.select_profile(profile_id)
            await self._apply_and_notify(
                profile_changed=True,
                plate_layout=self._config.require_current().profile(profile_id).plate_layout,
            )
            return revision

    def handle_vendor_control(self, control_id: LogicalControlId, value: int) -> None:
        if self._started:
            _mode_helpers.call_session_method(
                self._sessions.current, "inject_control", control_id, value
            )

    async def handle_plate_attached(
        self, plate_layout: PlateLayout, *, allow_profile_switch: bool = True
    ) -> int | None:
        async with self._lock:
            current = self._config.current
            if current is None or current.mode != "software" or not self._started:
                return None
            if (
                revision := self._config.activate_for_plate(
                    plate_layout, allow_profile_switch=allow_profile_switch
                )
            ) is not None:
                updated = self._config.require_current()
                await self._apply_and_notify(
                    profile_changed=updated.active_profile != current.active_profile,
                    plate_layout=plate_layout,
                )
            return revision

    def add_pin_listener(self, callback: Callable[[bool], None]) -> None:
        self._pin_callbacks.append(callback)

    def set_profile_pinned(self, pinned: bool) -> bool:
        self._profile_pinned = bool(pinned)
        for callback in self._pin_callbacks:
            callback(self._profile_pinned)
        return self._profile_pinned

    def set_hypershift_active(self, active: bool) -> bool:
        self._external_hypershift = bool(active)
        _mode_helpers.call_session_method(
            self._sessions.current, "set_external_hypershift", self._external_hypershift
        )
        return self._external_hypershift

    def snapshot(self) -> dict[str, object]:
        return snapshot_document(
            self._state,
            self._config.current,
            self._settings_failures,
            self._calibrating,
            self._observed_mode,
            self._mode_error,
            self._sessions.current is not None,
            self._profile_pinned,
        )

    async def stop(self) -> None:
        if self._stop_task is None:
            poll_task, self._state_poll_task = self._state_poll_task, None
            self._stop_task = asyncio.create_task(
                run_service_shutdown(
                    poll_task,
                    self._lock,
                    self._sessions,
                    self._worker,
                    self._cleanup_tasks,
                    lambda: setattr(self, "_started", False),
                )
            )
        elif self._stop_task.done():
            return
        if error := await asyncio.shield(self._stop_task):
            raise error
