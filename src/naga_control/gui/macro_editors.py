"""Qt-free macro configuration editing and standalone TOML import/export helpers."""

import tomllib
from collections.abc import Collection, Mapping
from dataclasses import replace
from pathlib import Path
from typing import cast

import tomli_w

from naga_control.config.macros_toml import (
    macro_definition_from_dict,
    macro_definition_to_dict,
    parse_macros_table,
)
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.macros import (
    MacroDefinition,
    MacroStep,
    validate_macro_id,
)
from naga_control.domain.profiles import Configuration
from naga_control.gui.editors import edit_configuration


def next_blank_macro_id(existing_ids: Collection[str]) -> str:
    """Return the first unused ``macro_<n>`` identifier."""
    index = 1
    while f"macro_{index}" in existing_ids:
        index += 1
    return f"macro_{index}"


def insert_macro_steps(
    macro: MacroDefinition,
    new_steps: tuple[MacroStep, ...],
    *,
    after_row: int,
) -> tuple[MacroDefinition, int]:
    """Insert *new_steps* after *after_row* (or append) and return ``(updated, selected_row)``."""
    insert_at = (
        len(macro.steps) if after_row < 0 or after_row >= len(macro.steps) else after_row + 1
    )
    combined = macro.steps[:insert_at] + new_steps + macro.steps[insert_at:]
    return replace(macro, steps=combined), insert_at + len(new_steps) - 1


def replace_macro_step(
    macro: MacroDefinition,
    row: int,
    new_step: MacroStep,
) -> MacroDefinition:
    """Replace the step at *row* in *macro*."""
    combined = (*macro.steps[:row], new_step, *macro.steps[row + 1 :])
    return replace(macro, steps=combined)


def move_macro_step(
    macro: MacroDefinition,
    row: int,
    delta: int,
) -> tuple[MacroDefinition, int] | None:
    """Swap step at *row* with ``row + delta``, or return ``None`` if out of bounds."""
    target = row + delta
    if row < 0 or target < 0 or target >= len(macro.steps):
        return None
    items = list(macro.steps)
    items[row], items[target] = items[target], items[row]
    return replace(macro, steps=tuple(items)), target


def remove_macro_step(
    macro: MacroDefinition,
    row: int,
) -> tuple[MacroDefinition, int]:
    """Remove step at *row* and return ``(updated, selected_row)``."""
    if len(macro.steps) <= 1:
        raise ConfigValidationError("steps", "A macro must keep at least 1 step.")
    remaining = macro.steps[:row] + macro.steps[row + 1 :]
    return replace(macro, steps=remaining), min(row, len(remaining) - 1)


def format_macro_step(step: MacroStep) -> str:
    """Return a concise human-readable label for a macro step."""
    if step.kind == "key":
        return f"Key {step.key} {'down' if step.pressed else 'up'}"
    if step.kind == "delay":
        return f"Delay {step.milliseconds} ms"
    if step.kind == "mouse_move":
        return f"Mouse move ({step.dx:+d}, {step.dy:+d})"
    return f"Mouse {step.button} {'down' if step.pressed else 'up'}"


def disambiguate_macro_id(base_id: str, existing_ids: Collection[str]) -> str:
    """Return *base_id* or a unique ``_imported`` suffixed ID not in *existing_ids*."""
    validated_id = validate_macro_id(base_id, "macro_id")
    if validated_id not in existing_ids:
        return validated_id
    candidate = f"{validated_id}_imported"
    if candidate not in existing_ids:
        return candidate
    suffix = 2
    while f"{validated_id}_imported_{suffix}" in existing_ids:
        suffix += 1
    return f"{validated_id}_imported_{suffix}"


def export_macro_document(macro_id: str, macro: MacroDefinition) -> str:
    """Serialize one macro definition as a standalone TOML document."""
    validated_id = validate_macro_id(macro_id, "macro_id")
    payload: dict[str, object] = {
        "schema_version": 1,
        "macro_id": validated_id,
        "macro": macro_definition_to_dict(macro),
    }
    return tomli_w.dumps(payload)


def import_macro_document(
    raw_toml: str,
    existing_ids: Collection[str] = (),
) -> tuple[str, MacroDefinition]:
    """Parse a standalone macro TOML document (or first entry in ``[macros]``)."""
    try:
        raw = tomllib.loads(raw_toml)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigValidationError("document", f"invalid TOML: {exc}") from exc

    if "macros" in raw and "macro" not in raw:
        entries = parse_macros_table(raw["macros"])
        if not entries:
            raise ConfigValidationError("macros", "must contain at least one macro")
        macro_id, macro_def = entries[0]
        return (disambiguate_macro_id(macro_id, existing_ids), macro_def)

    allowed = {"schema_version", "macro_id", "macro"}
    unknown = set(raw) - allowed
    if unknown:
        raise ConfigValidationError(sorted(unknown)[0], "is not allowed")
    missing = allowed - set(raw)
    if missing:
        raise ConfigValidationError(sorted(missing)[0], "is required")

    schema_version = raw["schema_version"]
    if type(schema_version) is not int or schema_version != 1:
        raise ConfigValidationError("schema_version", "must be 1")
    macro_id = validate_macro_id(raw["macro_id"], "macro_id")
    macro_table = raw["macro"]
    if not isinstance(macro_table, Mapping):
        raise ConfigValidationError("macro", "must be a TOML table")
    macro_def = macro_definition_from_dict(cast(Mapping[str, object], macro_table), "macro")
    return (disambiguate_macro_id(macro_id, existing_ids), macro_def)


def load_imported_macro_file(
    path: Path,
    document: str,
    existing_ids: Collection[str],
) -> tuple[str, MacroDefinition, str]:
    """Read a standalone TOML macro file, disambiguate its ID, and upsert into *document*."""
    raw = path.read_text(encoding="utf-8")
    macro_id, macro = import_macro_document(raw, existing_ids)
    return macro_id, macro, upsert_macro(document, macro_id, macro)


def write_exported_macro_file(
    path: Path,
    macro_id: str,
    macro: MacroDefinition,
) -> None:
    """Serialize *macro* as a standalone TOML document and write it to *path*."""
    path.write_text(export_macro_document(macro_id, macro), encoding="utf-8")


def upsert_macro(document: str, macro_id: str, macro: MacroDefinition) -> str:
    """Insert or replace a macro definition and bump the configuration revision."""
    validated_id = validate_macro_id(macro_id, "macro_id")

    def transform(configuration: Configuration) -> Configuration:
        entries = [(mid, m) for mid, m in configuration.macros if mid != validated_id]
        entries.append((validated_id, macro))
        return replace(configuration, macros=tuple(entries))

    return edit_configuration(document, transform)


def delete_macro(document: str, macro_id: str) -> str:
    """Remove a macro definition and bump the configuration revision."""
    validated_id = validate_macro_id(macro_id, "macro_id")

    def transform(configuration: Configuration) -> Configuration:
        entries = tuple((mid, m) for mid, m in configuration.macros if mid != validated_id)
        return replace(configuration, macros=entries)

    return edit_configuration(document, transform)
