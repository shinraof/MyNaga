"""Hyprland-exclusive .socket2.sock auto-profile switcher."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from naga_control.config import parse_toml
from naga_control.domain.errors import ConfigValidationError
from naga_control.domain.profiles import Configuration

logger = logging.getLogger(__name__)


class AutoProfileService(Protocol):
    def configuration_document(self) -> str: ...

    async def select_profile(self, profile_id: str) -> int: ...


def hyprland_socket2_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """Return $XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock when set."""
    env = os.environ if environ is None else environ
    runtime_dir = env.get("XDG_RUNTIME_DIR", "").strip()
    signature = env.get("HYPRLAND_INSTANCE_SIGNATURE", "").strip()
    if not runtime_dir or not signature:
        return None
    return Path(runtime_dir) / "hypr" / signature / ".socket2.sock"


def parse_activewindow_line(line: str) -> tuple[str, str] | None:
    """Parse `activewindow>>class,title` events from Hyprland socket2."""
    stripped = line.rstrip("\r\n")
    if not stripped.startswith("activewindow>>"):
        return None
    payload = stripped[len("activewindow>>") :]
    window_class, sep, window_title = payload.partition(",")
    if not sep:
        return None
    return window_class, window_title


def match_profile_for_window(
    config: Configuration, window_class: str, window_title: str
) -> str:
    """Return the first profile whose auto_match matches, else default_profile."""
    for profile_id, profile in config.profiles:
        for rule in profile.auto_match:
            if rule.matches(window_class, window_title):
                return profile_id
    return config.default_profile


class HyprlandAutoProfileMonitor:
    """Listen to Hyprland socket2 activewindow events and switch profiles."""

    def __init__(
        self,
        service: AutoProfileService,
        *,
        socket_path: Path | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._service = service
        self._socket_path = (
            socket_path if socket_path is not None else hyprland_socket2_path(environ)
        )
        self._pinned = False
        self._task: asyncio.Task[None] | None = None
        self._writer: asyncio.StreamWriter | None = None

    @property
    def pinned(self) -> bool:
        return self._pinned

    def set_pinned(self, pinned: bool) -> None:
        self._pinned = pinned

    async def handle_event_line(self, line: str) -> bool:
        if self._pinned:
            return False
        parsed = parse_activewindow_line(line)
        if parsed is None:
            return False
        window_class, window_title = parsed
        try:
            config = parse_toml(self._service.configuration_document())
        except ConfigValidationError:
            return False
        if config.mode != "software":
            return False
        target = match_profile_for_window(config, window_class, window_title)
        if target == config.active_profile:
            return False
        await self._service.select_profile(target)
        return True

    async def start(self) -> None:
        if self._task is not None or self._socket_path is None:
            return
        if not self._socket_path.exists():
            logger.debug("Hyprland socket2 not found at %s", self._socket_path)
            return
        reader, writer = await asyncio.open_unix_connection(str(self._socket_path))
        self._writer = writer
        self._task = asyncio.create_task(self._read_loop(reader))

    async def stop(self) -> None:
        task, self._task = self._task, None
        writer, self._writer = self._writer, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _read_loop(self, reader: asyncio.StreamReader) -> None:
        try:
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace")
                try:
                    await self.handle_event_line(line)
                except Exception as exc:
                    logger.warning("Hyprland auto-profile switch failed: %s", type(exc).__name__)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Hyprland socket2 reader stopped: %s", type(exc).__name__)
