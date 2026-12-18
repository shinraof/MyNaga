"""Drift-compensated asyncio Turbo auto-repeat scheduler with guaranteed release."""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable

from naga_control.domain.actions import KeyAction, KeyComboAction, MouseButtonAction, ScrollAction
from naga_control.domain.intents import KeyOutputIntent, MouseButtonOutputIntent, TurboIntent
from naga_control.ports.output import KeyboardOutput, MouseOutput

logger = logging.getLogger(__name__)


class TurboScheduler:
    """Manage per-control Turbo repeat tasks with clean cancellation release."""

    def __init__(
        self,
        keyboard: KeyboardOutput,
        mouse: MouseOutput,
        *,
        clock_ns: Callable[[], int] = time.perf_counter_ns,
    ) -> None:
        self._keyboard = keyboard
        self._mouse = mouse
        self._clock_ns = clock_ns
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._stopped = False

    def handle(self, intent: TurboIntent) -> None:
        if self._stopped:
            return
        if intent.action.turbo_mode == "toggle":
            if not intent.active:
                return
            if intent.control_id in self._tasks:
                task = self._tasks.pop(intent.control_id)
                task.cancel()
                return
        else:
            if not intent.active:
                task = self._tasks.pop(intent.control_id, None)
                if task is not None:
                    task.cancel()
                return
            if intent.control_id in self._tasks:
                return
        task = asyncio.create_task(self._run_loop(intent.control_id, intent.action))
        self._tasks[intent.control_id] = task
        task.add_done_callback(lambda done: self._on_done(intent.control_id, done))

    def _on_done(self, control_id: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(control_id) is task:
            self._tasks.pop(control_id, None)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning("turbo task %s failed: %s", control_id, exc)

    def stop_all(self) -> None:
        for task in tuple(self._tasks.values()):
            task.cancel()
        self._tasks.clear()

    async def close(self) -> None:
        self._stopped = True
        tasks = tuple(self._tasks.values())
        self.stop_all()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_loop(
        self, control_id: str, action: KeyAction | KeyComboAction | MouseButtonAction | ScrollAction
    ) -> None:
        assert action.turbo_hz is not None
        half_period_ns = 500_000_000 // action.turbo_hz
        deadline_ns = self._clock_ns()
        pressed_keys: list[str] = []
        pressed_button: str | None = None
        try:
            while True:
                if isinstance(action, ScrollAction):
                    emit_scroll = getattr(self._mouse, "emit_scroll", None)
                    if callable(emit_scroll):
                        emit_scroll(action.direction, action.ticks)
                    deadline_ns += 2 * half_period_ns
                    await self._sleep_until(deadline_ns)
                    continue
                if isinstance(action, KeyAction):
                    self._keyboard.emit(KeyOutputIntent(action.key, 1))
                    pressed_keys.append(action.key)
                elif isinstance(action, KeyComboAction):
                    for mod in action.modifiers:
                        self._keyboard.emit(KeyOutputIntent(mod, 1))
                        pressed_keys.append(mod)
                    self._keyboard.emit(KeyOutputIntent(action.key, 1))
                    pressed_keys.append(action.key)
                else:
                    self._mouse.emit(MouseButtonOutputIntent(action.button, 1))
                    pressed_button = action.button

                deadline_ns += half_period_ns
                await self._sleep_until(deadline_ns)

                if pressed_button is not None:
                    btn = pressed_button
                    pressed_button = None
                    self._mouse.emit(MouseButtonOutputIntent(btn, 0))
                while pressed_keys:
                    key = pressed_keys.pop()
                    self._keyboard.emit(KeyOutputIntent(key, 0))

                deadline_ns += half_period_ns
                await self._sleep_until(deadline_ns)
        finally:
            if pressed_button is not None:
                with contextlib.suppress(Exception):
                    self._mouse.emit(MouseButtonOutputIntent(pressed_button, 0))
            while pressed_keys:
                key = pressed_keys.pop()
                with contextlib.suppress(Exception):
                    self._keyboard.emit(KeyOutputIntent(key, 0))

    async def _sleep_until(self, target_ns: int) -> None:
        remaining = target_ns - self._clock_ns()
        if remaining > 0:
            await asyncio.sleep(remaining / 1_000_000_000)
        else:
            await asyncio.sleep(0)
