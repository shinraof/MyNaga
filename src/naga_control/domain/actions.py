"""Immutable action variants for logical button bindings."""

import re
from dataclasses import dataclass, field
from typing import Literal

from naga_control.domain.errors import ConfigValidationError

type DeviceActionToken = Literal[
    "dpi_stage_up",
    "dpi_stage_down",
    "dpi_stage_cycle",
    "scroll_mode_next",
    "scroll_mode_previous",
    "scroll_tactile",
    "scroll_precision_tactile",
    "scroll_free_spin",
    "profile_next",
    "profile_previous",
    "lighting_toggle",
    "lighting_brightness_up",
    "lighting_brightness_down",
]

DEVICE_ACTIONS = frozenset(
    {
        "dpi_stage_up",
        "dpi_stage_down",
        "dpi_stage_cycle",
        "scroll_mode_next",
        "scroll_mode_previous",
        "scroll_tactile",
        "scroll_precision_tactile",
        "scroll_free_spin",
        "profile_next",
        "profile_previous",
        "lighting_toggle",
        "lighting_brightness_up",
        "lighting_brightness_down",
    }
)
MOUSE_BUTTONS = frozenset({"left", "right", "middle", "back", "forward"})
MODIFIER_KEYS = frozenset(
    {
        "left_alt",
        "right_alt",
        "left_ctrl",
        "right_ctrl",
        "left_shift",
        "right_shift",
        "left_super",
        "right_super",
    }
)
OUTPUT_KEY_TOKENS: frozenset[str] = MODIFIER_KEYS | frozenset(
    {
        *(str(digit) for digit in range(1, 10)),
        "0",
        "minus",
        "equal",
        "left_brace",
        "right_brace",
        *(chr(letter) for letter in range(ord("a"), ord("z") + 1)),
        "space",
        "tab",
        "backspace",
        "enter",
        "escape",
        "delete",
        "insert",
        "up",
        "down",
        "left",
        "right",
        "home",
        "end",
        "page_up",
        "page_down",
        *(f"f{number}" for number in range(1, 25)),
        *(f"kp_{digit}" for digit in range(10)),
        "kp_dot",
        "kp_plus",
        "kp_minus",
        "kp_asterisk",
        "kp_slash",
        "kp_enter",
        "grave",
        "semicolon",
        "apostrophe",
        "backslash",
        "comma",
        "dot",
        "slash",
        "caps_lock",
        "num_lock",
        "scroll_lock",
        "print_screen",
        "pause",
        "menu",
        "102nd",
        "volume_up",
        "volume_down",
        "volume_mute",
        "mic_mute",
        "media_play_pause",
        "media_next",
        "media_prev",
        "media_stop",
    }
)


@dataclass(frozen=True, slots=True)
class DisabledAction:
    kind: Literal["disabled"] = field(default="disabled", init=False)


@dataclass(frozen=True, slots=True)
class KeyAction:
    key: str
    turbo_hz: int | None = None
    turbo_mode: "TurboMode" = "hold"
    kind: Literal["key"] = field(default="key", init=False)

    def __post_init__(self) -> None:
        _validate_output_token(self.key, "key")
        _validate_turbo_hz(self.turbo_hz)
        _validate_turbo_mode(self.turbo_mode)


@dataclass(frozen=True, slots=True)
class KeyComboAction:
    modifiers: tuple[str, ...]
    key: str
    turbo_hz: int | None = None
    turbo_mode: "TurboMode" = "hold"
    kind: Literal["key_combo"] = field(default="key_combo", init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "modifiers", tuple(self.modifiers))
        if not self.modifiers:
            raise ConfigValidationError("modifiers", "must contain at least one key token")
        if len(set(self.modifiers)) != len(self.modifiers):
            raise ConfigValidationError("modifiers", "must not contain duplicate key tokens")
        for modifier in self.modifiers:
            _validate_token(modifier, "modifiers")
            if modifier not in MODIFIER_KEYS:
                raise ConfigValidationError("modifiers", "must contain only modifier key tokens")
        _validate_output_token(self.key, "key")
        _validate_turbo_hz(self.turbo_hz)
        _validate_turbo_mode(self.turbo_mode)


@dataclass(frozen=True, slots=True)
class MouseButtonAction:
    button: str
    turbo_hz: int | None = None
    turbo_mode: "TurboMode" = "hold"
    kind: Literal["mouse_button"] = field(default="mouse_button", init=False)

    def __post_init__(self) -> None:
        if self.button not in MOUSE_BUTTONS:
            raise ConfigValidationError("button", "must be a supported mouse button token")
        _validate_turbo_hz(self.turbo_hz)
        _validate_turbo_mode(self.turbo_mode)


@dataclass(frozen=True, slots=True)
class DeviceAction:
    action: DeviceActionToken
    kind: Literal["device"] = field(default="device", init=False)

    def __post_init__(self) -> None:
        if self.action not in DEVICE_ACTIONS:
            raise ConfigValidationError("action", "must be a supported device action token")


@dataclass(frozen=True, slots=True)
class DpiClutchAction:
    dpi_x: int
    dpi_y: int
    kind: Literal["dpi_clutch"] = field(default="dpi_clutch", init=False)

    def __post_init__(self) -> None:
        for name, value in (("dpi_x", self.dpi_x), ("dpi_y", self.dpi_y)):
            if type(value) is not int or not 100 <= value <= 50000:
                raise ConfigValidationError(name, "must be an integer from 100 through 50000")


@dataclass(frozen=True, slots=True)
class LaunchAction:
    command: str
    kind: Literal["launch"] = field(default="launch", init=False)

    def __post_init__(self) -> None:
        if type(self.command) is not str or not self.command.strip():
            raise ConfigValidationError("command", "must be a non-empty command or URL")


type HypershiftMode = Literal["hold", "toggle"]
type ScrollDirection = Literal["up", "down", "left", "right"]
SCROLL_DIRECTIONS = frozenset({"up", "down", "left", "right"})
type TextTrailingKey = Literal["none", "enter", "tab"]
TEXT_TRAILING_KEYS = frozenset({"none", "enter", "tab"})
type TurboMode = Literal["hold", "toggle"]
TURBO_MODES = frozenset({"hold", "toggle"})
type MacroPlayMode = Literal["once", "repeat_n", "while_held", "toggle"]
MACRO_PLAY_MODES = frozenset({"once", "repeat_n", "while_held", "toggle"})
MACRO_ID_RE = re.compile(r"[a-z][a-z0-9_-]*\Z")


@dataclass(frozen=True, slots=True)
class HypershiftAction:
    """Activate the secondary binding layer while held, or toggle it per press."""

    mode: HypershiftMode = "hold"
    kind: Literal["hypershift"] = field(default="hypershift", init=False)

    def __post_init__(self) -> None:
        if self.mode not in {"hold", "toggle"}:
            raise ConfigValidationError("mode", "must be hold or toggle")


@dataclass(frozen=True, slots=True)
class MacroAction:
    """Trigger a named macro sequence with a playback mode."""

    macro_id: str
    play_mode: MacroPlayMode = "once"
    repeat_count: int = 1
    kind: Literal["macro"] = field(default="macro", init=False)

    def __post_init__(self) -> None:
        if (
            type(self.macro_id) is not str
            or not self.macro_id.isascii()
            or not MACRO_ID_RE.fullmatch(self.macro_id)
        ):
            raise ConfigValidationError("macro_id", "must be a lowercase ASCII macro ID")
        if self.play_mode not in MACRO_PLAY_MODES:
            raise ConfigValidationError(
                "play_mode", "must be once, repeat_n, while_held, or toggle"
            )
        if type(self.repeat_count) is not int or not 1 <= self.repeat_count <= 1000:
            raise ConfigValidationError("repeat_count", "must be an integer from 1 through 1000")


@dataclass(frozen=True, slots=True)
class ScrollAction:
    """Emit a vertical or horizontal scroll wheel tick (optionally with Turbo repeat)."""

    direction: ScrollDirection
    ticks: int = 1
    turbo_hz: int | None = None
    turbo_mode: TurboMode = "hold"
    kind: Literal["scroll"] = field(default="scroll", init=False)

    def __post_init__(self) -> None:
        if self.direction not in SCROLL_DIRECTIONS:
            raise ConfigValidationError("direction", "must be up, down, left, or right")
        if type(self.ticks) is not int or not 1 <= self.ticks <= 20:
            raise ConfigValidationError("ticks", "must be an integer from 1 through 20")
        _validate_turbo_hz(self.turbo_hz)
        _validate_turbo_mode(self.turbo_mode)


@dataclass(frozen=True, slots=True)
class TextAction:
    """Type a printable ASCII string with an optional trailing Enter or Tab."""

    text: str
    trailing_key: TextTrailingKey = "none"
    kind: Literal["text"] = field(default="text", init=False)

    def __post_init__(self) -> None:
        if (
            type(self.text) is not str
            or not 1 <= len(self.text) <= 500
            or not all(32 <= ord(ch) <= 126 for ch in self.text)
        ):
            raise ConfigValidationError("text", "must contain 1..500 printable ASCII characters")
        if self.trailing_key not in TEXT_TRAILING_KEYS:
            raise ConfigValidationError("trailing_key", "must be none, enter, or tab")


type Action = (
    DisabledAction
    | KeyAction
    | KeyComboAction
    | MouseButtonAction
    | ScrollAction
    | TextAction
    | DeviceAction
    | DpiClutchAction
    | LaunchAction
    | HypershiftAction
    | MacroAction
)


def _validate_token(value: str, field_path: str) -> None:
    if type(value) is not str or not value:
        raise ConfigValidationError(field_path, "must be a non-empty key token")
    if not value.isascii() or any(
        not (char.islower() or char.isdigit() or char == "_") for char in value
    ):
        raise ConfigValidationError(field_path, "must use lowercase ASCII key-token syntax")
    if value.startswith(("key_", "btn_")):
        raise ConfigValidationError(field_path, "must not use a Linux KEY_ or BTN_ name")


def _validate_output_token(value: str, field_path: str) -> None:
    _validate_token(value, field_path)
    if value not in OUTPUT_KEY_TOKENS:
        raise ConfigValidationError(field_path, f"unsupported key token {value!r}")


def _validate_turbo_hz(value: int | None) -> None:
    if value is not None and (type(value) is not int or not 1 <= value <= 50):
        raise ConfigValidationError("turbo_hz", "must be an integer from 1 through 50")


def _validate_turbo_mode(value: TurboMode) -> None:
    if value not in TURBO_MODES:
        raise ConfigValidationError("turbo_mode", "must be hold or toggle")
