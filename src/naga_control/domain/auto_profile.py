"""Auto-profile window matching rules and sensor rotation validation."""

import re
from dataclasses import dataclass

from naga_control.domain.errors import ConfigValidationError


@dataclass(frozen=True, slots=True)
class AppMatchRule:
    """Case-insensitive regex rule matching a Hyprland window class and optional title."""

    window_class: str
    window_title: str | None = None

    def __post_init__(self) -> None:
        if type(self.window_class) is not str or not self.window_class.strip():
            raise ConfigValidationError("window_class", "must be a non-empty regex pattern")
        try:
            re.compile(self.window_class)
        except re.error as exc:
            raise ConfigValidationError("window_class", f"invalid regex: {exc}") from exc
        if self.window_title is not None:
            if type(self.window_title) is not str or not self.window_title.strip():
                raise ConfigValidationError(
                    "window_title", "must be a non-empty regex pattern when provided"
                )
            try:
                re.compile(self.window_title)
            except re.error as exc:
                raise ConfigValidationError("window_title", f"invalid regex: {exc}") from exc

    def matches(self, window_class: str, window_title: str) -> bool:
        if re.search(self.window_class, window_class, re.IGNORECASE) is None:
            return False
        if self.window_title is not None:
            return re.search(self.window_title, window_title, re.IGNORECASE) is not None
        return True


def validate_sensor_rotation_angle(value: int) -> None:
    if type(value) is not int or not -44 <= value <= 44:
        raise ConfigValidationError(
            "sensor_rotation_angle", "must be an integer from -44 through 44"
        )
