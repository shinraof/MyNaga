"""Asyncio printable-ASCII text typing scheduler for TextAction bindings."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from naga_control.domain.intents import KeyOutputIntent, TextOutputIntent
from naga_control.ports.output import KeyboardOutput

logger = logging.getLogger(__name__)

_UNSHIFTED: dict[str, str] = {
    " ": "space",
    "-": "minus",
    "=": "equal",
    "[": "left_brace",
    "]": "right_brace",
    "\\": "backslash",
    ";": "semicolon",
    "'": "apostrophe",
    "`": "grave",
    ",": "comma",
    ".": "dot",
    "/": "slash",
}
_SHIFTED: dict[str, str] = {
    "!": "1",
    "@": "2",
    "#": "3",
    "$": "4",
    "%": "5",
    "^": "6",
    "&": "7",
    "*": "8",
    "(": "9",
    ")": "0",
    "_": "minus",
    "+": "equal",
    "{": "left_brace",
    "}": "right_brace",
    "|": "backslash",
    ":": "semicolon",
    '"': "apostrophe",
    "~": "grave",
    "<": "comma",
    ">": "dot",
    "?": "slash",
}


def ascii_key_chord(char: str) -> tuple[str, bool]:
    """Return ``(token, shifted)`` for any printable ASCII character."""
    if "a" <= char <= "z" or "0" <= char <= "9":
        return char, False
    if "A" <= char <= "Z":
        return char.lower(), True
    if char in _UNSHIFTED:
        return _UNSHIFTED[char], False
    if char in _SHIFTED:
        return _SHIFTED[char], True
    raise ValueError(f"unsupported character {char!r}")


class TextTyper:
    """Type TextOutputIntent sequences via VirtualKeyboard with clean cancel release."""

    def __init__(self, keyboard: KeyboardOutput, *, char_delay_s: float = 0.002) -> None:
        self._keyboard = keyboard
        self._char_delay_s = char_delay_s
        self._task: asyncio.Task[None] | None = None
        self._stopped = False

    def handle(self, intent: TextOutputIntent) -> None:
        if self._stopped:
            return
        self.stop_all()
        task = asyncio.create_task(self._type_text(intent))
        self._task = task
        task.add_done_callback(self._on_done)

    def _on_done(self, task: asyncio.Task[None]) -> None:
        if self._task is task:
            self._task = None
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning("text typing task failed: %s", exc)

    def stop_all(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()

    async def close(self) -> None:
        self._stopped = True
        task = self._task
        self.stop_all()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    async def _type_text(self, intent: TextOutputIntent) -> None:
        held: list[str] = []
        try:
            for ch in intent.text:
                token, shifted = ascii_key_chord(ch)
                if shifted:
                    self._keyboard.emit(KeyOutputIntent("left_shift", 1))
                    held.append("left_shift")
                self._keyboard.emit(KeyOutputIntent(token, 1))
                held.append(token)
                self._keyboard.emit(KeyOutputIntent(token, 0))
                held.pop()
                if shifted:
                    self._keyboard.emit(KeyOutputIntent("left_shift", 0))
                    held.pop()
                if self._char_delay_s > 0:
                    await asyncio.sleep(self._char_delay_s)
            if intent.trailing_key in {"enter", "tab"}:
                self._keyboard.emit(KeyOutputIntent(intent.trailing_key, 1))
                held.append(intent.trailing_key)
                self._keyboard.emit(KeyOutputIntent(intent.trailing_key, 0))
                held.pop()
        finally:
            while held:
                key = held.pop()
                with contextlib.suppress(Exception):
                    self._keyboard.emit(KeyOutputIntent(key, 0))
