"""Ordered application of profile settings via hidraw Protocol 2.5."""

import logging
from collections.abc import Callable

from naga_control.adapters.hidraw.protocol25 import (
    LED_LOGO,
    LED_SCROLL_WHEEL,
    LED_THUMB_GRID,
    Protocol25Client,
)
from naga_control.domain.hardware import HardwareDpiStage, SettingsFailure
from naga_control.domain.profiles import LightingZone, Profile

logger = logging.getLogger(__name__)

type _Step = tuple[str, Callable[[], None]]


def apply_hidraw_settings(
    client: Protocol25Client, profile: Profile
) -> tuple[SettingsFailure, ...]:
    """Write every desired setting in order and collect per-step failures."""
    stages = tuple(HardwareDpiStage(stage.x, stage.y) for stage in profile.dpi.stages)
    steps: tuple[_Step, ...] = (
        ("dpi_stages", lambda: client.set_dpi_stages(profile.dpi.active_stage, stages)),
        ("scroll_mode", lambda: client.set_scroll_mode(profile.scroll.mode)),
        (
            "scroll_acceleration",
            lambda: client.set_scroll_acceleration(profile.scroll.acceleration),
        ),
        ("scroll_smart_reel", lambda: client.set_scroll_smart_reel(profile.scroll.smart_reel)),
        ("idle_seconds", lambda: client.set_idle_time(profile.power.idle_seconds)),
        (
            "low_battery_threshold",
            lambda: client.set_low_battery_threshold(profile.power.low_battery_threshold),
        ),
        ("poll_rate", lambda: client.set_poll_rate(profile.poll_rate)),
        (
            "lighting_thumb_grid",
            lambda: _apply_led(client, LED_THUMB_GRID, profile.lighting.thumb_grid),
        ),
        ("lighting_logo", lambda: _apply_led(client, LED_LOGO, profile.lighting.logo)),
        (
            "lighting_scroll_wheel",
            lambda: _apply_led(client, LED_SCROLL_WHEEL, profile.lighting.scroll_wheel),
        ),
    )
    failures: list[SettingsFailure] = []
    for setting, write in steps:
        try:
            write()
        except Exception as exc:
            failures.append(SettingsFailure(setting, str(exc) or exc.__class__.__name__))
            logger.warning("hidraw setting %s could not be applied: %s", setting, exc)
    return tuple(failures)


def _apply_led(client: Protocol25Client, led_id: int, zone: LightingZone) -> None:
    client.set_led_brightness(led_id, zone.brightness)
    client.set_led_effect(led_id, zone.effect)
