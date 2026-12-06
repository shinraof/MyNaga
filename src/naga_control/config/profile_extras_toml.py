"""TOML parsing and serialization helpers for Phase 5 profile and turbo extras."""

from collections.abc import Mapping
from typing import cast

from naga_control.domain.actions import TURBO_MODES, TurboMode
from naga_control.domain.auto_profile import AppMatchRule
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.profiles import PlateLayout


def parse_sensor_rotation_angle(table: Mapping[str, object], path: str) -> int:
    if "sensor_rotation_angle" not in table:
        return 0
    raw = table["sensor_rotation_angle"]
    if type(raw) is not int or not -44 <= raw <= 44:
        raise ConfigValidationError(
            f"{path}.sensor_rotation_angle", "must be an integer from -44 through 44"
        )
    return raw


def parse_auto_match(table: Mapping[str, object], path: str) -> tuple[AppMatchRule, ...]:
    if "auto_match" not in table:
        return ()
    raw = table["auto_match"]
    if not isinstance(raw, list):
        raise ConfigValidationError(f"{path}.auto_match", "must be an array")
    items = cast(list[object], raw)
    rules: list[AppMatchRule] = []
    for index, item in enumerate(items):
        item_path = f"{path}.auto_match[{index}]"
        if not isinstance(item, Mapping):
            raise ConfigValidationError(item_path, "must be a TOML table")
        entry = cast(Mapping[str, object], item)
        unknown = set(entry) - {"window_class", "window_title"}
        if unknown:
            raise ConfigValidationError(f"{item_path}.{sorted(unknown)[0]}", "is not allowed")
        if "window_class" not in entry:
            raise ConfigValidationError(f"{item_path}.window_class", "is required")
        w_class = entry["window_class"]
        if not isinstance(w_class, str):
            raise ConfigValidationError(f"{item_path}.window_class", "must be a string")
        w_title = entry.get("window_title")
        if w_title is not None and not isinstance(w_title, str):
            raise ConfigValidationError(f"{item_path}.window_title", "must be a string")
        try:
            rules.append(AppMatchRule(window_class=w_class, window_title=w_title))
        except ConfigValidationError as exc:
            raise ConfigValidationError(f"{item_path}.{exc.field_path}", exc.message) from exc
    return tuple(rules)


def parse_trigger_plate(table: Mapping[str, object], path: str) -> PlateLayout | None:
    if "trigger_plate" not in table:
        return None
    raw = table["trigger_plate"]
    if type(raw) is not int or raw not in {2, 6, 12}:
        raise ConfigValidationError(f"{path}.trigger_plate", "must be 2, 6, or 12")
    return cast(PlateLayout, raw)


def parse_turbo_mode(table: Mapping[str, object], path: str) -> TurboMode:
    if "turbo_mode" not in table:
        return "hold"
    raw = table["turbo_mode"]
    if not isinstance(raw, str) or raw not in TURBO_MODES:
        raise ConfigValidationError(f"{path}.turbo_mode", "must be hold or toggle")
    return cast(TurboMode, raw)


def auto_match_to_toml_data(rules: tuple[AppMatchRule, ...]) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for rule in rules:
        entry: dict[str, object] = {"window_class": rule.window_class}
        if rule.window_title is not None:
            entry["window_title"] = rule.window_title
        result.append(entry)
    return result
