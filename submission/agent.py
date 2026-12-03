"""Kaggle entry point: `Agent` with `step(obs, tools)` returning the official `gga.protocol.Action`.

The play loop (docs/play-loop-design.md) works on flat action dicts; this file is the boundary that converts the chosen
action once, through agent/protocol_adapter.py, into `Action(tool, params, meta)`. Anything that goes wrong returns
`Action("skip", {}, {})`, so `step` never raises. Packaging for the offline Kaggle Notebook is a black box handled by a
later infra task.

Optional step log: set `GGA_STEP_LOG=<file>` (read once when the Agent is built) or pass `step_log_path`; one JSON line
per step is appended (see submission/step_log.py). It is off by default and can never affect `step`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Mapping

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from gga.protocol import Action  # the competition kit's dataclass
except Exception:  # the kit is not importable outside the harness (e.g. unit tests)
    from agent.official_action import Action  # noqa: E402

from agent.play_loop import PlayLoop  # noqa: E402
from agent.protocol_adapter import normalize_tools, safe_wire, to_wire, viewport_from  # noqa: E402

try:
    from submission.step_log import StepLogger  # noqa: E402
except Exception:  # logging is optional: a missing module just disables it

    class StepLogger:  # type: ignore[no-redef]
        enabled = False

        def __init__(self, path: Any = None) -> None:
            pass

        def write(self, record: dict[str, Any]) -> None:
            pass


STEP_LOG_ENV = "GGA_STEP_LOG"


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


class Agent:
    """One instance plays all 32 games; memory persists across games according to the three tiers."""

    def __init__(self, step_log_path: str | None = None, loop: PlayLoop | None = None) -> None:
        """`loop` lets a local tool or test inject a PlayLoop (e.g. with a decoder); the harness builds `Agent()`."""
        self.loop = loop if loop is not None else PlayLoop()
        self._global_step = 0
        self._game_step = 0
        self._step_log = StepLogger(None)
        try:
            path = step_log_path if step_log_path is not None else os.environ.get(STEP_LOG_ENV)
            self._step_log = StepLogger(path)
        except Exception:
            pass

    def step(self, obs: Any, tools: Any = None) -> Action:
        action = Action("skip", {}, {})
        legal = False
        try:
            action, legal = self._decide(obs, tools)
        except Exception:
            pass
        try:
            self._log_step(obs, action, legal)
        except Exception:
            pass
        return action

    def _decide(self, obs: Any, tools: Any) -> tuple[Action, bool]:
        games_before = self.loop.game_count
        flat = self.loop.tick(obs, tools)
        if self.loop.game_count != games_before:
            self._game_step = 0
        schemas = None if tools is None else normalize_tools(tools)
        info = _get(obs, "info")
        width, height = viewport_from(info if isinstance(info, Mapping) else {}, schemas)
        tool, params, legal = to_wire(flat, schemas, width, height)
        meta = {"mode": self.loop.mode.value, "legal": legal}
        tool, params, meta = safe_wire(tool, params, meta)
        return Action(tool, params, meta), legal

    def _log_step(self, obs: Any, action: Action, legal: bool) -> None:
        global_step, game_step = self._global_step, self._game_step
        self._global_step += 1
        self._game_step += 1
        if not self._step_log.enabled:
            return
        info = _get(obs, "info")
        last_action = _get(obs, "last_action")
        record: dict[str, Any] = {}
        game_id = _get(info, "game_id") if info is not None else None
        if isinstance(game_id, str):
            record["game_id"] = game_id
        record["step"] = game_step
        record["global_step"] = global_step
        elapsed = _get(obs, "elapsed_s")
        record["elapsed_s"] = float(elapsed) if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) else None
        record["action"] = {"tool": action.tool, "params": action.params}
        record["legal"] = legal
        record["mode"] = getattr(self.loop.mode, "value", None)
        if last_action and _get(last_action, "ok") is not None:
            record["last_ok"] = _get(last_action, "ok")
        self._step_log.write(record)
