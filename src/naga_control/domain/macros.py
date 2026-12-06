"""Immutable macro definitions and step types."""

from dataclasses import dataclass, field
from typing import Literal

from naga_control.domain.actions import MACRO_ID_RE, MOUSE_BUTTONS, OUTPUT_KEY_TOKENS
from naga_control.domain.errors import ConfigValidationError

type MacroDelayMode = Literal["recorded", "fixed", "none", "jitter"]
MACRO_DELAY_MODES = frozenset({"recorded", "fixed", "none", "jitter"})


def validate_macro_id(value: object, field_path: str = "macro_id") -> str:
    if type(value) is not str or not value.isascii() or not MACRO_ID_RE.fullmatch(value):
        raise ConfigValidationError(field_path, "must be a lowercase ASCII macro ID")
    return value


@dataclass(frozen=True, slots=True)
class KeyStep:
    key: str
    pressed: bool
    kind: Literal["key"] = field(default="key", init=False)

    def __post_init__(self) -> None:
        if type(self.key) is not str or self.key not in OUTPUT_KEY_TOKENS:
            raise ConfigValidationError("key", f"unsupported key token {self.key!r}")
        if type(self.pressed) is not bool:
            raise ConfigValidationError("pressed", "must be a boolean")


@dataclass(frozen=True, slots=True)
class MouseButtonStep:
    button: str
    pressed: bool
    kind: Literal["mouse_button"] = field(default="mouse_button", init=False)

    def __post_init__(self) -> None:
        if type(self.button) is not str or self.button not in MOUSE_BUTTONS:
            raise ConfigValidationError("button", "must be a supported mouse button token")
        if type(self.pressed) is not bool:
            raise ConfigValidationError("pressed", "must be a boolean")


@dataclass(frozen=True, slots=True)
class MouseMoveStep:
    dx: int
    dy: int
    kind: Literal["mouse_move"] = field(default="mouse_move", init=False)

    def __post_init__(self) -> None:
        if type(self.dx) is not int or not -10_000 <= self.dx <= 10_000:
            raise ConfigValidationError("dx", "must be an integer from -10000 through 10000")
        if type(self.dy) is not int or not -10_000 <= self.dy <= 10_000:
            raise ConfigValidationError("dy", "must be an integer from -10000 through 10000")
        if self.dx == 0 and self.dy == 0:
            raise ConfigValidationError("dx", "mouse_move requires non-zero dx or dy")


@dataclass(frozen=True, slots=True)
class DelayStep:
    milliseconds: int
    kind: Literal["delay"] = field(default="delay", init=False)

    def __post_init__(self) -> None:
        if type(self.milliseconds) is not int or not 1 <= self.milliseconds <= 60_000:
            raise ConfigValidationError("milliseconds", "must be an integer from 1 through 60000")


type MacroStep = KeyStep | MouseButtonStep | MouseMoveStep | DelayStep


@dataclass(frozen=True, slots=True)
class MacroDefinition:
    """Ordered sequence of key, mouse button, and delay steps."""

    display_name: str
    steps: tuple[MacroStep, ...]
    delay_mode: MacroDelayMode = "recorded"
    fixed_delay_ms: int = 20
    jitter_ms: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "steps", tuple(self.steps))
        if type(self.display_name) is not str or not self.display_name.strip():
            raise ConfigValidationError("display_name", "must be a non-empty string")
        if not 1 <= len(self.steps) <= 1000:
            raise ConfigValidationError("steps", "must contain from 1 through 1000 steps")
        if self.delay_mode not in MACRO_DELAY_MODES:
            raise ConfigValidationError("delay_mode", "must be recorded, fixed, none, or jitter")
        if type(self.fixed_delay_ms) is not int or not 1 <= self.fixed_delay_ms <= 10_000:
            raise ConfigValidationError(
                "fixed_delay_ms", "must be an integer from 1 through 10000"
            )
        if type(self.jitter_ms) is not int or not 0 <= self.jitter_ms <= 1_000:
            raise ConfigValidationError("jitter_ms", "must be an integer from 0 through 1000")
