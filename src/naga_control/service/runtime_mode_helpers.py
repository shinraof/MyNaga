"""Hardware-mode verification, polling, and profile-settings helpers for NagaService."""

import logging
from collections.abc import Awaitable, Callable

from naga_control.adapters.evdev.discovery import NagaConnection
from naga_control.domain.hardware import DeviceMode, HardwareState, SettingsFailure
from naga_control.domain.profiles import Configuration
from naga_control.ports.hardware import NagaTopology
from naga_control.service import notifications as _notif
from naga_control.service.calibration import adopt_observed_settings, passthrough_configuration
from naga_control.service.configuration_authority import ConfigurationAuthority
from naga_control.service.contracts import RemappingSession, ServiceHardwareWorker
from naga_control.service.power_lifecycle import select_active_connection
from naga_control.service.session_lifecycle import SessionLifecycle


async def start_remapping_session(
    sessions: SessionLifecycle,
    session_factory: Callable[[NagaConnection, Configuration], RemappingSession],
    connection: NagaConnection,
    configuration: Configuration,
    *,
    calibrating: bool,
    external_hypershift: bool,
) -> None:
    """Create and start one remapping session, applying calibration and external Hypershift."""
    await sessions.wait()
    effective = passthrough_configuration(configuration) if calibrating else configuration
    session = session_factory(connection, effective)
    if external_hypershift and callable(fn := getattr(session, "set_external_hypershift", None)):
        fn(True)
    await sessions.start(session)


async def reassert_firmware_mode(
    worker: ServiceHardwareWorker,
) -> tuple[DeviceMode | None, str | None, bool]:
    """Attempt to reassert firmware mode after drift; return ``(observed, error, write_failed)``."""
    try:
        observed = await worker.set_device_mode("firmware")
        if observed != "firmware":
            raise RuntimeError("device mode write did not verify")
        return observed, None, False
    except Exception as exc:
        return None, f"device mode: {exc}", True


async def verify_or_set_device_mode(
    worker: ServiceHardwareWorker,
    sessions: SessionLifecycle,
    desired: DeviceMode,
) -> tuple[DeviceMode | None, str | None, bool]:
    """Verify hardware mode matches *desired*, writing it if needed."""
    mode_write_failed = False
    try:
        observed = await worker.read_device_mode()
        if observed != desired:
            await sessions.stop()
            try:
                observed = await worker.set_device_mode(desired)
            except Exception:
                mode_write_failed = True
                raise
            if observed != desired:
                raise RuntimeError("device mode write did not verify")
        return observed, None, mode_write_failed
    except Exception as exc:
        await sessions.stop()
        return None, f"device mode: {exc}", mode_write_failed


async def apply_active_profile_settings(
    worker: ServiceHardwareWorker,
    sessions: SessionLifecycle,
    configuration: Configuration,
    logger: logging.Logger,
) -> tuple[HardwareState, tuple[SettingsFailure, ...], bool]:
    """Apply active profile settings to hardware; return ``(state, failures, lost_access)``."""
    profile = configuration.profile(configuration.active_profile)
    state, failures = await worker.apply_profile_settings(profile)
    lost_access = state.status != "available"
    if lost_access:
        await sessions.stop()
    for failure in failures:
        logger.warning("profile setting %s failed: %s", failure.setting, failure.message)
    return state, failures, lost_access


async def rescan_worker_state(
    worker: ServiceHardwareWorker,
    sessions: SessionLifecycle,
    connections: tuple[NagaTopology, ...] | tuple[NagaConnection, ...],
) -> HardwareState:
    """Rescan hardware topology via *worker*, stopping sessions on error."""
    try:
        return await worker.rescan(connections)
    except Exception:
        await sessions.stop()
        raise


async def rescan_and_sync_mode(
    started: bool,
    worker: ServiceHardwareWorker,
    sessions: SessionLifecycle,
    connections: tuple[NagaTopology, ...] | tuple[NagaConnection, ...],
    desired: DeviceMode,
) -> tuple[HardwareState, DeviceMode | None, str | None, bool, bool]:
    """Rescan topology and verify or apply *desired* device mode."""
    if not started:
        raise RuntimeError("Naga service is not active")
    await sessions.wait()
    state = await rescan_worker_state(worker, sessions, connections)
    if state.status != "available":
        await sessions.stop()
        return state, None, "device mode unavailable: hardware is not available", False, True
    await sessions.wait()
    if desired == "firmware":
        await sessions.stop()
    observed, error, write_failed = await verify_or_set_device_mode(worker, sessions, desired)
    return state, observed, error, write_failed, False


async def refresh_and_check_mode(
    worker: ServiceHardwareWorker,
    sessions: SessionLifecycle,
    desired: DeviceMode,
) -> tuple[DeviceMode | None, str | None, HardwareState | None, bool]:
    """Read mode and refresh hardware state during periodic polling."""
    try:
        mode = await worker.read_device_mode()
        if mode != desired:
            await sessions.stop()
            return mode, f"device mode drifted to {mode}", None, True
        state = await worker.refresh_state()
        return mode, None, state, False
    except Exception as exc:
        await sessions.stop()
        return None, str(exc), None, False


async def poll_observed_tick(
    state: HardwareState,
    needs_rescan: bool,
    mode_write_failed: bool,
    config: Configuration,
    worker: ServiceHardwareWorker,
    sessions: SessionLifecycle,
    discover: Callable[[], tuple[NagaConnection, ...]],
    callbacks: tuple[
        Callable[[tuple[NagaConnection, ...]], Awaitable[HardwareState]],
        Callable[[], Awaitable[None]],
    ],
    alert_ctx: tuple[_notif.LowBatteryAlertTracker, _notif.OsdNotifier | None, logging.Logger],
) -> tuple[HardwareState, DeviceMode | None, str | None, bool]:
    """Run one poll tick; 4th element is True if state/mode was already updated."""
    apply_topology, reassert_firmware = callbacks
    battery_alert, notifier, logger = alert_ctx
    if needs_rescan or state.status == "unavailable":
        if needs_rescan or not mode_write_failed:
            try:
                await apply_topology(discover())
            except Exception as exc:
                logger.debug("topology rescan skipped: %s", type(exc).__name__)
        return state, None, None, True
    if state.status != "available":
        return state, None, None, True
    desired = config.mode
    mode, err, refreshed, drifted = await refresh_and_check_mode(worker, sessions, desired)
    if drifted:
        if desired == "firmware" and not mode_write_failed:
            await reassert_firmware()
            return state, mode, err, True
        if not mode_write_failed:
            await apply_topology(discover())
            return state, mode, err, True
        return state, mode, err, False
    if refreshed is None:
        logger.warning("periodic state refresh failed")
        return state, mode, err, False
    battery_alert.check(notifier, refreshed, config)
    if refreshed.status != "available":
        await sessions.stop()
    elif (
        mode is not None
        and sessions.current is None
        and mode == "software"
        and not mode_write_failed
    ):
        conns = discover()
        if select_active_connection(conns, refreshed.transport) is not None:
            await apply_topology(conns)
            return refreshed, mode, None, True
    return refreshed, mode, None, False


async def run_calibration_transition(
    enable: bool,
    config_auth: ConfigurationAuthority,
    discover: Callable[[], tuple[NagaConnection, ...]],
    rescan: Callable[[tuple[NagaConnection, ...]], Awaitable[HardwareState]],
    apply_topology: Callable[[tuple[NagaConnection, ...]], Awaitable[HardwareState]],
    current_state: Callable[[], HardwareState | None],
) -> bool:
    """Toggle calibration mode, optionally adopting observed settings on exit."""
    if config_auth.require_current().mode == "firmware":
        raise RuntimeError("calibration requires software mode")
    connections = discover()
    if not enable:
        await rescan(connections)
        if adopted := adopt_observed_settings(config_auth.require_current(), current_state()):
            config_auth.save(adopted)
    await apply_topology(connections)
    return enable


def should_switch_startup_plate(
    state: HardwareState,
    mode_ready: bool,
    config_auth: ConfigurationAuthority,
    profile_pinned: bool,
) -> bool:
    """Return True if startup attached plate triggered a profile switch."""
    return (
        state.attached_plate is not None
        and mode_ready
        and config_auth.require_current().mode == "software"
        and config_auth.activate_for_plate(
            state.attached_plate, allow_profile_switch=not profile_pinned
        )
        is not None
    )


def check_service_startable(stop_task: object, started: bool) -> None:
    """Raise if the service has already been stopped or started."""
    if stop_task is not None:
        raise RuntimeError("Naga service has been stopped")
    if started:
        raise RuntimeError("Naga service is already active")


def call_session_method(session: RemappingSession | None, method_name: str, *args: object) -> None:
    """Invoke an optional method on *session* if present and callable."""
    if session is not None and callable(fn := getattr(session, method_name, None)):
        fn(*args)
