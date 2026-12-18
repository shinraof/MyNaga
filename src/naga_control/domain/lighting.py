"""Immutable lighting effect, zone, and per-profile lighting configuration types."""

from dataclasses import dataclass
from typing import Literal

from naga_control.domain.errors import ConfigValidationError

type RgbColor = tuple[int, int, int]
type LightingEffectKind = Literal["off", "static", "spectrum", "breathing", "reactive", "wave"]


@dataclass(frozen=True, slots=True)
class LightingEffect:
    kind: LightingEffectKind
    color: RgbColor | None = None
    speed: int | None = None
    direction: Literal["left", "right"] | None = None

    def __post_init__(self) -> None:
        if self.color is not None:
            object.__setattr__(self, "color", tuple(self.color))
        valid = {"off", "static", "spectrum", "breathing", "reactive", "wave"}
        if self.kind not in valid:
            raise ConfigValidationError("kind", "must be a supported lighting effect")
        if self.kind in {"static", "breathing"}:
            _require_effect_fields(self, color=True)
        elif self.kind == "reactive":
            _require_effect_fields(self, color=True, speed=True)
        elif self.kind == "wave":
            _require_effect_fields(self, direction=True)
        elif self.color is not None or self.speed is not None or self.direction is not None:
            raise ConfigValidationError("effect", "does not accept payload fields")
        if self.color is not None:
            _validate_rgb(self.color)
        if self.speed is not None:
            _validate_range(self.speed, "speed", 1, 4)
        if self.direction is not None and self.direction not in {"left", "right"}:
            raise ConfigValidationError("direction", "must be left or right")


@dataclass(frozen=True, slots=True)
class LightingZone:
    brightness: int
    effect: LightingEffect

    def __post_init__(self) -> None:
        _validate_range(self.brightness, "brightness", 0, 100)


@dataclass(frozen=True, slots=True)
class LightingSettings:
    thumb_grid: LightingZone
    logo: LightingZone
    scroll_wheel: LightingZone

    def __post_init__(self) -> None:
        if self.thumb_grid.effect.kind == "wave":
            raise ConfigValidationError("thumb_grid.effect", "does not support wave")


def _validate_range(value: int, field_path: str, minimum: int, maximum: int) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ConfigValidationError(
            field_path, f"must be an integer from {minimum} through {maximum}"
        )


def _validate_rgb(color: RgbColor) -> None:
    if len(color) != 3:
        raise ConfigValidationError("color", "must have exactly three RGB components")
    for value in color:
        _validate_range(value, "color", 0, 255)


def _require_effect_fields(
    effect: LightingEffect,
    *,
    color: bool = False,
    speed: bool = False,
    direction: bool = False,
) -> None:
    if (
        (color and effect.color is None)
        or (speed and effect.speed is None)
        or (direction and effect.direction is None)
    ):
        raise ConfigValidationError("effect", "is missing a required payload field")
    if (
        (not color and effect.color is not None)
        or (not speed and effect.speed is not None)
        or (not direction and effect.direction is not None)
    ):
        raise ConfigValidationError("effect", "has an unsupported payload field")
