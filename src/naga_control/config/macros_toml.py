"""TOML and JSON-dict parsing and serialization for macro definitions and actions."""

from collections.abc import Mapping
from typing import cast

from naga_control.domain.actions import MacroAction, MacroPlayMode
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.macros import (
    DelayStep,
    KeyStep,
    MacroDefinition,
    MacroDelayMode,
    MacroStep,
    MouseButtonStep,
    MouseMoveStep,
    validate_macro_id,
)

_MACRO_FIELDS = frozenset({"display_name", "steps", "delay_mode", "fixed_delay_ms", "jitter_ms"})
_MACRO_OPTIONAL = frozenset({"delay_mode", "fixed_delay_ms", "jitter_ms"})


def parse_macros_table(value: object) -> tuple[tuple[str, MacroDefinition], ...]:
    table = _table(value, "macros")
    result: list[tuple[str, MacroDefinition]] = []
    for macro_id, entry in table.items():
        validated_id = validate_macro_id(macro_id, f"macros.{macro_id}")
        result.append(
            (
                validated_id,
                macro_definition_from_dict(
                    _table(entry, f"macros.{macro_id}"), f"macros.{macro_id}"
                ),
            )
        )
    return tuple(result)


def macro_definition_from_dict(data: Mapping[str, object], path: str = "macro") -> MacroDefinition:
    _fields(data, _MACRO_FIELDS, path, optional=_MACRO_OPTIONAL)
    display_name = _string(_required(data, "display_name", path), f"{path}.display_name")
    raw_steps = data["steps"]
    if not isinstance(raw_steps, list):
        raise ConfigValidationError(f"{path}.steps", "must be an array")
    step_items = cast(list[object], raw_steps)
    steps = tuple(
        _parse_step(step, f"{path}.steps[{index}]") for index, step in enumerate(step_items)
    )
    delay_mode = _string(data.get("delay_mode", "recorded"), f"{path}.delay_mode")
    fixed_delay_ms = _integer(data.get("fixed_delay_ms", 20), f"{path}.fixed_delay_ms", 1, 10_000)
    jitter_ms = _integer(data.get("jitter_ms", 0), f"{path}.jitter_ms", 0, 1_000)
    try:
        return MacroDefinition(
            display_name=display_name,
            steps=steps,
            delay_mode=cast(MacroDelayMode, delay_mode),
            fixed_delay_ms=fixed_delay_ms,
            jitter_ms=jitter_ms,
        )
    except ConfigValidationError as exc:
        raise ConfigValidationError(f"{path}.{exc.field_path}", exc.message) from exc


def parse_macro_action(table: Mapping[str, object], path: str) -> MacroAction:
    macro_id = _string(_required(table, "macro_id", path), f"{path}.macro_id")
    play_mode = _string(table.get("play_mode", "once"), f"{path}.play_mode")
    repeat_count = _integer(table.get("repeat_count", 1), f"{path}.repeat_count", 1, 1000)
    try:
        return MacroAction(
            macro_id=macro_id,
            play_mode=cast(MacroPlayMode, play_mode),
            repeat_count=repeat_count,
        )
    except ConfigValidationError as exc:
        raise ConfigValidationError(f"{path}.{exc.field_path}", exc.message) from exc


def macros_to_toml_data(macros: tuple[tuple[str, MacroDefinition], ...]) -> dict[str, object]:
    return {macro_id: macro_definition_to_dict(macro) for macro_id, macro in macros}


def macro_definition_to_dict(macro: MacroDefinition) -> dict[str, object]:
    return {
        "display_name": macro.display_name,
        "delay_mode": macro.delay_mode,
        "fixed_delay_ms": macro.fixed_delay_ms,
        "jitter_ms": macro.jitter_ms,
        "steps": [_step_to_dict(step) for step in macro.steps],
    }


def _step_to_dict(step: MacroStep) -> dict[str, object]:
    if isinstance(step, KeyStep):
        return {"type": "key", "key": step.key, "pressed": step.pressed}
    if isinstance(step, MouseButtonStep):
        return {"type": "mouse_button", "button": step.button, "pressed": step.pressed}
    if isinstance(step, MouseMoveStep):
        return {"type": "mouse_move", "dx": step.dx, "dy": step.dy}
    return {"type": "delay", "milliseconds": step.milliseconds}


def _parse_step(value: object, path: str) -> MacroStep:
    table = _table(value, path)
    step_type = _string(_required(table, "type", path), f"{path}.type")
    try:
        if step_type == "key":
            _fields(table, {"type", "key", "pressed"}, path)
            return KeyStep(
                _string(_required(table, "key", path), f"{path}.key"),
                _boolean(_required(table, "pressed", path), f"{path}.pressed"),
            )
        if step_type == "mouse_button":
            _fields(table, {"type", "button", "pressed"}, path)
            return MouseButtonStep(
                _string(_required(table, "button", path), f"{path}.button"),
                _boolean(_required(table, "pressed", path), f"{path}.pressed"),
            )
        if step_type == "mouse_move":
            _fields(table, {"type", "dx", "dy"}, path)
            return MouseMoveStep(
                _integer(_required(table, "dx", path), f"{path}.dx", -10_000, 10_000),
                _integer(_required(table, "dy", path), f"{path}.dy", -10_000, 10_000),
            )
        if step_type == "delay":
            _fields(table, {"type", "milliseconds"}, path)
            return DelayStep(
                _integer(_required(table, "milliseconds", path), f"{path}.milliseconds", 1, 60_000)
            )
    except ConfigValidationError as exc:
        if exc.field_path.startswith(path):
            raise
        raise ConfigValidationError(f"{path}.{exc.field_path}", exc.message) from exc
    raise ConfigValidationError(f"{path}.type", "must be key, mouse_button, mouse_move, or delay")


def _table(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ConfigValidationError(path, "must be a TOML table")
    return cast(Mapping[str, object], value)


def _required(table: Mapping[str, object], name: str, path: str) -> object:
    if name not in table:
        raise ConfigValidationError(f"{path}.{name}", "is required")
    return table[name]


def _fields(
    table: Mapping[str, object],
    allowed: frozenset[str] | set[str],
    path: str,
    *,
    optional: frozenset[str] = frozenset(),
) -> None:
    unknown = set(table) - allowed
    if unknown:
        raise ConfigValidationError(f"{path}.{sorted(unknown)[0]}", "is not allowed")
    missing = (allowed - optional) - set(table)
    if missing:
        raise ConfigValidationError(f"{path}.{sorted(missing)[0]}", "is required")


def _string(value: object, path: str) -> str:
    if not isinstance(value, str):
        raise ConfigValidationError(path, "must be a string")
    return value


def _integer(value: object, path: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ConfigValidationError(path, f"must be an integer from {minimum} through {maximum}")
    return value


def _boolean(value: object, path: str) -> bool:
    if type(value) is not bool:
        raise ConfigValidationError(path, "must be a boolean")
    return value
