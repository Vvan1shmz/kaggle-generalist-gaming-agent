"""Kaggle entry point: `Agent` with `step(obs, tools)`.

Stub that encodes the 6-stage play loop (docs/play-loop-design.md). It returns `skip` for now, so it is
always legal. Packaging for the offline Kaggle Notebook is a black box handled by a later infra task.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agent.actions import SKIP, Action  # noqa: E402
from agent.play_loop import PlayLoop  # noqa: E402


class Agent:
    """One instance plays all 32 games; memory persists across games according to the three tiers."""

    def __init__(self) -> None:
        self.loop = PlayLoop()

    def step(self, obs: Any, tools: Any = None) -> Action:
        try:
            return self.loop.tick(obs, tools)
        except Exception:
            return dict(SKIP)
