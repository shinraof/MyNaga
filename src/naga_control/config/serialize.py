"""Serialize immutable configuration domain values into TOML-compatible data."""

import tomli_w

from naga_control.config.macros_toml import macros_to_toml_data
from naga_control.config.profile_extras_toml import auto_match_to_toml_data
from naga_control.domain.actions import (
    Action,
    DisabledAction,
    DpiClutchAction,
    HypershiftAction,
    KeyAction,
    KeyComboAction,
    LaunchAction,
    MacroAction,
    MouseButtonAction,
    ScrollAction,
    TextAction,
)
from naga_control.domain.profiles import (
    Binding,
    Bindings,
    Configuration,
    LightingEffect,
    LightingZone,
    Profile,
)


def dump_toml(configuration: Configuration) -> str:
    """Serialize a complete validated configuration document."""
    return tomli_w.dumps(to_toml_data(configuration))


def to_toml_data(configuration: Configuration) -> dict[str, object]:
    """Convert a configuration to values accepted by ``tomli_w``."""
    data: dict[str, object] = {
        "schema_version": configuration.schema_version,
        "revision": configuration.revision,
        "default_profile": configuration.default_profile,
        "active_profile": configuration.active_profile,
        "mode": configuration.mode,
        "profiles": {
            identifier: _profile_data(profile) for identifier, profile in configuration.profiles
        },
    }
    if configuration.macros:
        data["macros"] = macros_to_toml_data(configuration.macros)
    return data


def _profile_data(profile: Profile) -> dict[str, object]:
    data: dict[str, object] = {
        "display_name": profile.display_name,
        "plate_layout": profile.plate_layout,
        "bindings": _layer_data(profile.bindings),
        "dpi": {
            "stages": [{"x": stage.x, "y": stage.y} for stage in profile.dpi.stages],
            "active_stage": profile.dpi.active_stage,
        },
        "scroll": {
            "mode": profile.scroll.mode,
            "acceleration": profile.scroll.acceleration,
            "smart_reel": profile.scroll.smart_reel,
        },
        "lighting": {
            "thumb_grid": _zone_data(profile.lighting.thumb_grid),
            "logo": _zone_data(profile.lighting.logo),
            "scroll_wheel": _zone_data(profile.lighting.scroll_wheel),
        },
        "power": {
            "idle_seconds": profile.power.idle_seconds,
            "low_battery_threshold": profile.power.low_battery_threshold,
        },
        "poll_rate": profile.poll_rate,
    }
    if profile.sensor_rotation_angle != 0:
        data["sensor_rotation_angle"] = profile.sensor_rotation_angle
    if profile.auto_match:
        data["auto_match"] = auto_match_to_toml_data(profile.auto_match)
    if profile.trigger_plate is not None:
        data["trigger_plate"] = profile.trigger_plate
    return data


def _layer_data(bindings: Bindings) -> dict[str, object]:
    data: dict[str, object] = {
        "common": _bindings_data(bindings.common),
        "plate_2": _bindings_data(bindings.plate_2),
        "plate_6": _bindings_data(bindings.plate_6),
        "plate_12": _bindings_data(bindings.plate_12),
    }
    if bindings.hypershift is not None:
        data["hypershift"] = _layer_data(bindings.hypershift)
    return data


def _bindings_data(bindings: tuple[Binding, ...]) -> dict[str, object]:
    return {str(binding.control_id): _action_data(binding.action) for binding in bindings}


def _action_data(action: Action) -> dict[str, object]:
    if isinstance(action, DisabledAction):
        return {"type": "disabled"}
    if isinstance(action, KeyAction):
        data: dict[str, object] = {"type": "key", "key": action.key}
        if action.turbo_hz is not None:
            data["turbo_hz"] = action.turbo_hz
            if action.turbo_mode != "hold":
                data["turbo_mode"] = action.turbo_mode
        return data
    if isinstance(action, KeyComboAction):
        data = {"type": "key_combo", "modifiers": list(action.modifiers), "key": action.key}
        if action.turbo_hz is not None:
            data["turbo_hz"] = action.turbo_hz
            if action.turbo_mode != "hold":
                data["turbo_mode"] = action.turbo_mode
        return data
    if isinstance(action, MouseButtonAction):
        data = {"type": "mouse_button", "button": action.button}
        if action.turbo_hz is not None:
            data["turbo_hz"] = action.turbo_hz
            if action.turbo_mode != "hold":
                data["turbo_mode"] = action.turbo_mode
        return data
    if isinstance(action, ScrollAction):
        data = {"type": "scroll", "direction": action.direction}
        if action.ticks != 1:
            data["ticks"] = action.ticks
        if action.turbo_hz is not None:
            data["turbo_hz"] = action.turbo_hz
            if action.turbo_mode != "hold":
                data["turbo_mode"] = action.turbo_mode
        return data
    if isinstance(action, TextAction):
        data = {"type": "text", "text": action.text}
        if action.trailing_key != "none":
            data["trailing_key"] = action.trailing_key
        return data
    if isinstance(action, DpiClutchAction):
        return {"type": "dpi_clutch", "dpi_x": action.dpi_x, "dpi_y": action.dpi_y}
    if isinstance(action, LaunchAction):
        return {"type": "launch", "command": action.command}
    if isinstance(action, HypershiftAction):
        return {"type": "hypershift", "mode": action.mode}
    if isinstance(action, MacroAction):
        return {
            "type": "macro",
            "macro_id": action.macro_id,
            "play_mode": action.play_mode,
            "repeat_count": action.repeat_count,
        }
    return {"type": "device", "action": action.action}


def _zone_data(zone: LightingZone) -> dict[str, object]:
    return {"brightness": zone.brightness, "effect": _effect_data(zone.effect)}


def _effect_data(effect: LightingEffect) -> dict[str, object]:
    result: dict[str, object] = {"type": effect.kind}
    if effect.color is not None:
        result["color"] = list(effect.color)
    if effect.speed is not None:
        result["speed"] = effect.speed
    if effect.direction is not None:
        result["direction"] = effect.direction
    return result
