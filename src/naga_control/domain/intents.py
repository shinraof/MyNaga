"""Ordered output and hardware intents produced by resolved button actions."""

from dataclasses import dataclass
from typing import Literal

from naga_control.domain.actions import (
    DeviceActionToken,
    KeyAction,
    KeyComboAction,
    MacroPlayMode,
    MouseButtonAction,
)

type KeyValue = Literal[0, 1, 2]


@dataclass(frozen=True, slots=True)
class KeyOutputIntent:
    key: str
    value: KeyValue


@dataclass(frozen=True, slots=True)
class MouseButtonOutputIntent:
    button: str
    value: Literal[0, 1]


@dataclass(frozen=True, slots=True)
class DeviceActionIntent:
    action: DeviceActionToken


@dataclass(frozen=True, slots=True)
class TurboIntent:
    control_id: str
    action: KeyAction | KeyComboAction | MouseButtonAction
    active: bool


@dataclass(frozen=True, slots=True)
class DpiClutchIntent:
    active: bool
    dpi_x: int | None = None
    dpi_y: int | None = None


@dataclass(frozen=True, slots=True)
class LaunchIntent:
    command: str


@dataclass(frozen=True, slots=True)
class MacroIntent:
    control_id: str
    macro_id: str
    play_mode: MacroPlayMode
    repeat_count: int
    pressed: bool


type ActionIntent = (
    KeyOutputIntent
    | MouseButtonOutputIntent
    | DeviceActionIntent
    | TurboIntent
    | DpiClutchIntent
    | LaunchIntent
    | MacroIntent
)
