"""Shared primitive field/type parsers for TOML configuration modules."""

from collections.abc import Mapping
from typing import cast

from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.profiles import PROFILE_ID_RE


def parse_table(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ConfigValidationError(path, "must be a TOML table")
    return cast(Mapping[str, object], value)


def parse_array(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise ConfigValidationError(path, "must be an array")
    return cast(list[object], value)


def parse_required(table: Mapping[str, object], name: str, path: str) -> object:
    if name not in table:
        raise ConfigValidationError(f"{path}.{name}", "is required")
    return table[name]


def validate_fields(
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


def parse_string(value: object, path: str) -> str:
    if not isinstance(value, str):
        raise ConfigValidationError(path, "must be a string")
    return value


def parse_slug(value: object, path: str) -> str:
    identifier = parse_string(value, path)
    if not identifier.isascii() or not PROFILE_ID_RE.fullmatch(identifier):
        raise ConfigValidationError(path, "must be a lowercase ASCII slug")
    return identifier


def parse_integer(value: object, path: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ConfigValidationError(path, f"must be an integer from {minimum} through {maximum}")
    return value


def parse_boolean(value: object, path: str) -> bool:
    if type(value) is not bool:
        raise ConfigValidationError(path, "must be a boolean")
    return value


def parse_rgb(value: object, path: str) -> tuple[int, int, int]:
    items = parse_array(value, path)
    if len(items) != 3:
        raise ConfigValidationError(path, "must contain exactly three RGB components")
    return (
        parse_integer(items[0], f"{path}[0]", 0, 255),
        parse_integer(items[1], f"{path}[1]", 0, 255),
        parse_integer(items[2], f"{path}[2]", 0, 255),
    )
