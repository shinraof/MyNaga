"""Qt-free macro configuration editing helpers."""

from dataclasses import replace

from naga_control.domain.macros import MacroDefinition, validate_macro_id
from naga_control.domain.profiles import Configuration
from naga_control.gui.editors import edit_configuration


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
