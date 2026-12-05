"""Unprivileged session app/URL launcher for LaunchAction."""

import logging
import shlex
import shutil
import subprocess
from collections.abc import Callable

logger = logging.getLogger(__name__)


def build_launch_argv(
    command: str, *, which: Callable[[str], str | None] | None = None
) -> list[str]:
    """Build detached argv for a URL or desktop command, preferring uwsm app --."""
    stripped = command.strip()
    if not stripped:
        raise ValueError("launch command must not be empty")
    if stripped.startswith(("http://", "https://")):
        return ["xdg-open", stripped]
    argv = shlex.split(stripped)
    if not argv:
        raise ValueError("launch command must not be empty")
    which_fn = which if which is not None else shutil.which
    if argv[0] != "uwsm" and which_fn("uwsm") is not None:
        return ["uwsm", "app", "--", *argv]
    return argv


def launch_detached(command: str) -> None:
    """Spawn a detached application or URL without blocking the input loop."""
    try:
        argv = build_launch_argv(command)
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as exc:
        logger.warning("launch command %r failed: %s", command, exc)
