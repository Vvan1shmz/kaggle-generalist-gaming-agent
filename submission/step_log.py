"""Optional per-step JSONL log for local runs. I/O lives here (submission/), never in agent/.

Off unless a path is given (`GGA_STEP_LOG` is read by Agent). Every failure is swallowed: logging must never change what
`Agent.step` returns, never raise and never block. After the first failed write the logger disables itself silently.
Only small JSON-safe fields are written, never image bytes.
"""

from __future__ import annotations

import json
import os
from typing import Any


class StepLogger:
    """Appends one JSON line per step to `path`; `path=None` or empty means disabled."""

    def __init__(self, path: Any = None) -> None:
        self.path: str | None = None
        try:
            if path is not None and str(path):
                self.path = str(path)
        except Exception:
            self.path = None

    @property
    def enabled(self) -> bool:
        return self.path is not None

    def write(self, record: dict[str, Any]) -> None:
        if self.path is None:
            return
        try:
            line = json.dumps(record, separators=(",", ":"), default=_fallback) + "\n"
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(self.path, flags, 0o644)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        except Exception:
            self.path = None


def _fallback(value: Any) -> str:
    """Anything that is not JSON becomes a short type tag, so raw bytes can never leak into the log."""
    return f"<{type(value).__name__}>"
