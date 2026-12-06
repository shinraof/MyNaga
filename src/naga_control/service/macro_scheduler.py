"""Drift-compensated asyncio Macro scheduler with guaranteed release on cancel."""

import asyncio
import contextlib
import logging
import random
import time
from collections.abc import Callable, Mapping

from naga_control.domain.intents import KeyOutputIntent, MacroIntent, MouseButtonOutputIntent
from naga_control.domain.macros import (
    DelayStep,
    KeyStep,
    MacroDefinition,
    MouseButtonStep,
    MouseMoveStep,
)
from naga_control.ports.output import KeyboardOutput, MouseOutput

logger = logging.getLogger(__name__)


class MacroScheduler:
    """Execute macro sequences with perf_counter_ns deadlines and guaranteed key-up."""

    def __init__(
        self,
        keyboard: KeyboardOutput,
        mouse: MouseOutput,
        macros: Mapping[str, MacroDefinition] | None = None,
        *,
        clock_ns: Callable[[], int] = time.perf_counter_ns,
        rng: random.Random | None = None,
    ) -> None:
        self._keyboard = keyboard
        self._mouse = mouse
        self._macros: dict[str, MacroDefinition] = dict(macros or {})
        self._clock_ns = clock_ns
        self._rng = rng or random.Random()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._stopped = False

    def set_macros(self, macros: Mapping[str, MacroDefinition]) -> None:
        self._macros = dict(macros)

    def handle(self, intent: MacroIntent) -> None:
        if self._stopped:
            return
        if intent.play_mode == "while_held":
            if not intent.pressed:
                self._cancel_control(intent.control_id)
                return
            if intent.control_id in self._tasks:
                return
            self._start_control(intent, iterations=None)
            return

        if not intent.pressed:
            return
        if intent.play_mode == "toggle":
            if intent.control_id in self._tasks:
                self._cancel_control(intent.control_id)
                return
            self._start_control(intent, iterations=None)
            return

        self._cancel_control(intent.control_id)
        iterations = 1 if intent.play_mode == "once" else intent.repeat_count
        self._start_control(intent, iterations=iterations)

    def _start_control(self, intent: MacroIntent, *, iterations: int | None) -> None:
        macro = self._macros.get(intent.macro_id)
        if macro is None:
            logger.warning("unknown macro %s for control %s", intent.macro_id, intent.control_id)
            return
        task = asyncio.create_task(self._run_macro(macro, iterations=iterations))
        self._tasks[intent.control_id] = task
        task.add_done_callback(lambda done: self._on_done(intent.control_id, done))

    def _cancel_control(self, control_id: str) -> None:
        task = self._tasks.pop(control_id, None)
        if task is not None:
            task.cancel()

    def _on_done(self, control_id: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(control_id) is task:
            self._tasks.pop(control_id, None)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning("macro task %s failed: %s", control_id, exc)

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

    async def _run_macro(self, macro: MacroDefinition, *, iterations: int | None) -> None:
        deadline_ns = self._clock_ns()
        held_stack: list[tuple[str, str]] = []
        completed = 0
        try:
            while iterations is None or completed < iterations:
                for step in macro.steps:
                    if isinstance(step, KeyStep):
                        self._keyboard.emit(KeyOutputIntent(step.key, 1 if step.pressed else 0))
                        _track_held(held_stack, "key", step.key, step.pressed)
                    elif isinstance(step, MouseButtonStep):
                        self._mouse.emit(
                            MouseButtonOutputIntent(step.button, 1 if step.pressed else 0)
                        )
                        _track_held(held_stack, "mouse", step.button, step.pressed)
                    elif isinstance(step, MouseMoveStep):
                        emit_move = getattr(self._mouse, "emit_move", None)
                        if callable(emit_move):
                            emit_move(step.dx, step.dy)
                    else:
                        delay_ms = self._resolve_delay_ms(macro, step)
                        if delay_ms > 0:
                            deadline_ns += delay_ms * 1_000_000
                            await self._sleep_until(deadline_ns)
                completed += 1
                if iterations is None or completed < iterations:
                    await asyncio.sleep(0)
        finally:
            while held_stack:
                kind, token = held_stack.pop()
                with contextlib.suppress(Exception):
                    if kind == "key":
                        self._keyboard.emit(KeyOutputIntent(token, 0))
                    else:
                        self._mouse.emit(MouseButtonOutputIntent(token, 0))

    def _resolve_delay_ms(self, macro: MacroDefinition, step: DelayStep) -> int:
        if macro.delay_mode == "none":
            return 0
        if macro.delay_mode == "fixed":
            return macro.fixed_delay_ms
        if macro.delay_mode == "jitter" and macro.jitter_ms > 0:
            delta = self._rng.randint(-macro.jitter_ms, macro.jitter_ms)
            return max(1, step.milliseconds + delta)
        return step.milliseconds

    async def _sleep_until(self, target_ns: int) -> None:
        remaining = target_ns - self._clock_ns()
        if remaining > 0:
            await asyncio.sleep(remaining / 1_000_000_000)
        else:
            await asyncio.sleep(0)


def _track_held(stack: list[tuple[str, str]], kind: str, token: str, pressed: bool) -> None:
    if pressed:
        stack.append((kind, token))
        return
    for index in range(len(stack) - 1, -1, -1):
        if stack[index] == (kind, token):
            del stack[index]
            return
