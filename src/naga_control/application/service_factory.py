"""Concrete composition for the first-slice user service."""

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path

from naga_control.adapters.config.storage import TomlConfigStore, default_config_path
from naga_control.adapters.evdev.discovery import NagaConnection, discover_naga_connections
from naga_control.adapters.evdev.source import open_evdev_source
from naga_control.adapters.hidraw.backend import HidrawProtocol25Backend
from naga_control.adapters.openrazer.backend import OpenRazerBackend
from naga_control.adapters.uinput.keyboard import create_virtual_keyboard
from naga_control.adapters.uinput.mouse import create_virtual_mouse
from naga_control.adapters.uinput.proxy import UInputForwardingProxyFactory
from naga_control.adapters.uinput.readiness import create_proxy_readiness_waiter
from naga_control.application.remapping import FirstSliceSession
from naga_control.domain.hardware import HardwareState
from naga_control.domain.profiles import Configuration
from naga_control.ports.hardware import HardwareBackend
from naga_control.service.device_action_executor import DeviceActionExecutor
from naga_control.service.hardware_worker import HardwareWorker
from naga_control.service.notifications import OsdNotifier
from naga_control.service.runtime import NagaService

logger = logging.getLogger(__name__)


def _log_cycle_error(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and (exc := task.exception()):
        logger.warning("Profile cycle failed", exc_info=exc)


def select_hardware_backend(environ: Mapping[str, str] | None = None) -> HardwareBackend:
    """Select the direct hidraw Protocol 2.5 backend by default, with OpenRazer fallback."""
    env = os.environ if environ is None else environ
    choice = env.get("NAGA_CONTROL_BACKEND", "hidraw").strip().lower()
    if choice == "openrazer":
        return OpenRazerBackend()
    return HidrawProtocol25Backend()


def create_service(
    *,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
    discover: Callable[[], tuple[NagaConnection, ...]] = discover_naga_connections,
    load_configuration: Callable[[], Configuration | None] | None = None,
    worker: HardwareWorker | None = None,
    session_factory: Callable[[NagaConnection, Configuration], FirstSliceSession] | None = None,
    notifier: OsdNotifier | None = None,
) -> NagaService:
    """Assemble lazy adapters; opening input and uinput happens only on start."""
    active_worker = worker or HardwareWorker(select_hardware_backend(environ))
    service: NagaService | None = None

    def record_hardware_state(state: HardwareState) -> None:
        if service is not None:
            service.record_hardware_state(state)

    def record_input_failure(session: FirstSliceSession) -> None:
        if service is not None:
            service.record_input_failure(session)

    async def _do_cycle(direction: int) -> None:
        if service is None:
            return
        from naga_control.config.toml import parse_toml

        cfg = parse_toml(service.configuration_document())
        ids = [profile_id for profile_id, _ in cfg.profiles]
        if len(ids) <= 1 or cfg.active_profile not in ids:
            return
        next_id = ids[(ids.index(cfg.active_profile) + direction) % len(ids)]
        logger.info("Cycling profile %s -> %s", cfg.active_profile, next_id)
        await service.select_profile(next_id)

    async def cycle_profile(direction: int) -> None:
        # Must not await select_profile inside DeviceActionExecutor._run:
        # select_profile stops the active session and awaits executor._task.
        task = asyncio.create_task(_do_cycle(direction))
        task.add_done_callback(_log_cycle_error)

    lighting_state: dict[str, int | None] = {"current": None, "last_nonzero": 100}

    async def adjust_lighting(action: str) -> None:
        current = lighting_state["current"]
        if current is None and service is not None:
            from naga_control.config.toml import parse_toml

            cfg = parse_toml(service.configuration_document())
            prof = cfg.profile(cfg.active_profile)
            current = max(
                prof.lighting.thumb_grid.brightness,
                prof.lighting.logo.brightness,
                prof.lighting.scroll_wheel.brightness,
            )
            if current > 0:
                lighting_state["last_nonzero"] = current
        level = 100 if current is None else current
        if action == "lighting_toggle":
            target = (lighting_state["last_nonzero"] or 100) if level == 0 else 0
        elif action == "lighting_brightness_up":
            target = min(100, level + 25)
        else:
            target = max(0, level - 25)
        lighting_state["current"] = target
        if target > 0:
            lighting_state["last_nonzero"] = target
        state = await active_worker.set_all_leds_brightness(target)
        record_hardware_state(state)
        if notifier is not None:
            notifier.notify(
                "lighting", "Naga Lighting", "Off" if target == 0 else f"Brightness: {target}%"
            )

    if load_configuration is None:
        store = TomlConfigStore(default_config_path(environ or os.environ, home or Path.home()))
        config_loader: Callable[[], Configuration | None] = store.load
    else:
        store = None
        config_loader = load_configuration
    service = NagaService(
        discover,
        config_loader,
        active_worker,
        session_factory
        or create_session_factory(
            active_worker,
            record_hardware_state,
            record_input_failure,
            cycle_profile,
            adjust_lighting,
        ),
        store,
        notifier=notifier,
    )
    return service


def create_session_factory(
    worker: HardwareWorker,
    on_state: Callable[[HardwareState], None] | None = None,
    on_failure: Callable[[FirstSliceSession], None] | None = None,
    on_profile_cycle: Callable[[int], object] | None = None,
    on_lighting_action: Callable[[str], object] | None = None,
) -> Callable[[NagaConnection, Configuration], FirstSliceSession]:
    def create(connection: NagaConnection, configuration: Configuration) -> FirstSliceSession:
        profile = configuration.profile(configuration.active_profile)
        keyboard = create_virtual_keyboard()
        mouse = None
        try:
            mouse = create_virtual_mouse()
            return FirstSliceSession(
                connection,
                profile,
                keyboard,
                mouse,
                DeviceActionExecutor(
                    worker,
                    on_state=on_state,
                    on_profile_cycle=on_profile_cycle,  # type: ignore[arg-type]
                    on_lighting_action=on_lighting_action,  # type: ignore[arg-type]
                ),
                open_evdev_source,
                UInputForwardingProxyFactory(),
                create_proxy_readiness_waiter(),
                on_failure=on_failure,
                macros=dict(configuration.macros),
            )
        except BaseException:
            for output in (keyboard, mouse):
                if output is not None:
                    with suppress(Exception):
                        output.close()
            raise

    return create
