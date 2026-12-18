"""TOML parsing for individual button action tables."""

from typing import cast

from naga_control.config._toml_primitives import (
    parse_array as _array,
)
from naga_control.config._toml_primitives import (
    parse_integer as _integer,
)
from naga_control.config._toml_primitives import (
    parse_required as _required,
)
from naga_control.config._toml_primitives import (
    parse_string as _string,
)
from naga_control.config._toml_primitives import (
    parse_table as _table,
)
from naga_control.config._toml_primitives import (
    validate_fields as _fields,
)
from naga_control.config.macros_toml import parse_macro_action
from naga_control.config.profile_extras_toml import parse_turbo_mode
from naga_control.domain.actions import (
    Action,
    DeviceAction,
    DeviceActionToken,
    DisabledAction,
    DpiClutchAction,
    HypershiftAction,
    HypershiftMode,
    KeyAction,
    KeyComboAction,
    LaunchAction,
    MouseButtonAction,
    ScrollAction,
    ScrollDirection,
    TextAction,
    TextTrailingKey,
)
from naga_control.domain.errors import ConfigValidationError


def parse_action_table(value: object, path: str) -> Action:
    table = _table(value, path)
    action_type = _string(_required(table, "type", path), f"{path}.type")
    allowed_fields = {
        "disabled": {"type"},
        "key": {"type", "key", "turbo_hz", "turbo_mode"},
        "key_combo": {"type", "modifiers", "key", "turbo_hz", "turbo_mode"},
        "mouse_button": {"type", "button", "turbo_hz", "turbo_mode"},
        "scroll": {"type", "direction", "ticks", "turbo_hz", "turbo_mode"},
        "text": {"type", "text", "trailing_key"},
        "device": {"type", "action"},
        "dpi_clutch": {"type", "dpi_x", "dpi_y"},
        "launch": {"type", "command"},
        "hypershift": {"type", "mode"},
        "macro": {"type", "macro_id", "play_mode", "repeat_count"},
    }
    optional_fields = {
        "key": frozenset({"turbo_hz", "turbo_mode"}),
        "key_combo": frozenset({"turbo_hz", "turbo_mode"}),
        "mouse_button": frozenset({"turbo_hz", "turbo_mode"}),
        "scroll": frozenset({"ticks", "turbo_hz", "turbo_mode"}),
        "text": frozenset({"trailing_key"}),
        "hypershift": frozenset({"mode"}),
        "macro": frozenset({"play_mode", "repeat_count"}),
    }
    if action_type not in allowed_fields:
        raise ConfigValidationError(f"{path}.type", "must be a supported action type")
    _fields(
        table,
        allowed_fields[action_type],
        path,
        optional=optional_fields.get(action_type, frozenset()),
    )
    turbo_hz = (
        _integer(table["turbo_hz"], f"{path}.turbo_hz", 1, 50) if "turbo_hz" in table else None
    )
    turbo_mode = parse_turbo_mode(table, path)
    try:
        if action_type == "disabled":
            return DisabledAction()
        if action_type == "key":
            return KeyAction(
                _string(_required(table, "key", path), f"{path}.key"),
                turbo_hz=turbo_hz,
                turbo_mode=turbo_mode,
            )
        if action_type == "key_combo":
            return KeyComboAction(
                tuple(
                    _string(item, f"{path}.modifiers[{index}]")
                    for index, item in enumerate(
                        _array(_required(table, "modifiers", path), f"{path}.modifiers")
                    )
                ),
                _string(_required(table, "key", path), f"{path}.key"),
                turbo_hz=turbo_hz,
                turbo_mode=turbo_mode,
            )
        if action_type == "mouse_button":
            return MouseButtonAction(
                _string(_required(table, "button", path), f"{path}.button"),
                turbo_hz=turbo_hz,
                turbo_mode=turbo_mode,
            )
        if action_type == "scroll":
            return ScrollAction(
                cast(
                    ScrollDirection,
                    _string(_required(table, "direction", path), f"{path}.direction"),
                ),
                ticks=_integer(table.get("ticks", 1), f"{path}.ticks", 1, 20),
                turbo_hz=turbo_hz,
                turbo_mode=turbo_mode,
            )
        if action_type == "text":
            trailing = _string(table.get("trailing_key", "none"), f"{path}.trailing_key")
            return TextAction(
                _string(_required(table, "text", path), f"{path}.text"),
                trailing_key=cast(TextTrailingKey, trailing),
            )
        if action_type == "dpi_clutch":
            return DpiClutchAction(
                _integer(_required(table, "dpi_x", path), f"{path}.dpi_x", 100, 50000),
                _integer(_required(table, "dpi_y", path), f"{path}.dpi_y", 100, 50000),
            )
        if action_type == "launch":
            return LaunchAction(_string(_required(table, "command", path), f"{path}.command"))
        if action_type == "hypershift":
            mode = _string(table.get("mode", "hold"), f"{path}.mode")
            return HypershiftAction(cast(HypershiftMode, mode))
        if action_type == "macro":
            return parse_macro_action(table, path)
        return DeviceAction(
            cast(DeviceActionToken, _string(_required(table, "action", path), f"{path}.action"))
        )
    except ConfigValidationError as exc:
        raise ConfigValidationError(f"{path}.{exc.field_path}", exc.message) from exc
