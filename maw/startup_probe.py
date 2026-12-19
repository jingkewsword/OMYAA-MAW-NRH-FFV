"""Opt-in bootstrap diagnostics. Marker files carry no workspace data."""

from __future__ import annotations

import os
import re
from pathlib import Path

_ENV = "MAW_STARTUP_PROBE_DIR"
_ROOT_ENV = "MAW_STARTUP_PROBE_ROOT"
_attempt: Path | None = None


def begin(*, gui: bool) -> None:
    """Consume the opt-in before future workers can inherit it."""
    global _attempt
    value = os.environ.pop(_ENV, "")
    root = os.environ.pop(_ROOT_ENV, "")
    _attempt = None
    if not (gui and value and root):
        return
    try:
        path = Path(value)
        if not re.fullmatch(r"maw-startup-probe-[0-9]+-[0-9]+-[0-7]", path.name):
            return
        if not path.is_absolute() or not Path(root).is_absolute() or path.parent.resolve() != Path(root).resolve():
            return
        if path.is_symlink() or not path.is_dir() or path.resolve().parent != path.parent.resolve():
            return
        _attempt = path
        _mark("python-entry")
    except (OSError, RuntimeError, ValueError):
        # The optional diagnostic channel must never break startup.
        _attempt = None


def report_stage(stage: str) -> None:
    """Publish only factual milestones; a loaded page is not bridge readiness."""
    if stage in ("webview-starting", "launcher-page-loaded", "python-error-reported"):
        _mark(stage)


def report_launcher(*, ready: bool) -> None:
    _mark("launcher-ready" if ready else "launcher-init-error")


def _mark(name: str) -> None:
    if _attempt is None:
        return
    try:
        (_attempt / name).touch(exist_ok=False)
    except OSError:
        pass
