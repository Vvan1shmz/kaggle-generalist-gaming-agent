"""Stage 3/4 helper for START_MENU: turn obs.info (controls/description) into an ordered list of launch actions.

Generic by construction: nothing here knows a game id. Cues found in the text come first, in order of appearance
(controls before description); the remaining generic fallbacks follow, so an unreadable menu is still attempted.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from .actions import Action

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900

# Generic menu-button spots as viewport ratios (x, y): centre, then lower-centre bands where "Play"/"Start"
# buttons usually sit. They are tried in this order after a launch attempt produced no screen change.
CLICK_RATIOS: tuple[tuple[float, float], ...] = ((0.5, 0.5), (0.5, 0.72), (0.5, 0.62))

_CUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("space", re.compile(r"\bspace(?:\s*bar)?\b|\bany key\b", re.IGNORECASE)),
    ("enter", re.compile(r"\benter\b|\breturn\b", re.IGNORECASE)),
    ("click", re.compile(r"\bclick(?:ing)?\b|\btap\b|\bmouse\b", re.IGNORECASE)),
)
_FALLBACK_ORDER = ("space", "enter", "click")


def click_at_ratio(rx: float, ry: float, width: int, height: int) -> Action:
    """A click at a viewport-relative position, converted to in-range pixel coordinates."""
    x = max(0, min(width - 1, int(round(rx * (width - 1)))))
    y = max(0, min(height - 1, int(round(ry * (height - 1)))))
    return {"tool": "click", "x": x, "y": y}


def _kind_actions(kind: str, width: int, height: int) -> list[Action]:
    if kind == "space":
        return [{"tool": "press_key", "key": "Space"}]
    if kind == "enter":
        return [{"tool": "press_key", "key": "Enter"}]
    return [click_at_ratio(rx, ry, width, height) for rx, ry in CLICK_RATIOS]


def _cue_order(text: str) -> list[str]:
    hits: list[tuple[int, str]] = []
    for kind, pattern in _CUES:
        match = pattern.search(text)
        if match:
            hits.append((match.start(), kind))
    return [kind for _, kind in sorted(hits)]


def _dimension(info: Mapping[str, Any], key: str, default: int) -> int:
    try:
        value = int(info.get(key) or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def parse_launch_candidates(info: Mapping[str, Any]) -> list[Action]:
    """Ordered, de-duplicated launch actions for a menu: text cues first, then generic fallbacks."""
    width = _dimension(info, "width", DEFAULT_WIDTH)
    height = _dimension(info, "height", DEFAULT_HEIGHT)
    controls = str(info.get("controls", "") or "")
    description = str(info.get("description", "") or "")

    kinds: list[str] = []
    for text in (controls, description):
        for kind in _cue_order(text):
            if kind not in kinds:
                kinds.append(kind)
    for kind in _FALLBACK_ORDER:
        if kind not in kinds:
            kinds.append(kind)

    candidates: list[Action] = []
    for kind in kinds:
        candidates.extend(_kind_actions(kind, width, height))
    return candidates


class LaunchPlan:
    """Walks the candidates one attempt at a time; wraps around so a flaky menu keeps being tried."""

    def __init__(self, candidates: list[Action]) -> None:
        if not candidates:
            raise ValueError("a launch plan needs at least one candidate")
        self.candidates = candidates
        self.index = 0

    @property
    def current(self) -> Action:
        return dict(self.candidates[self.index])

    def advance(self) -> None:
        self.index = (self.index + 1) % len(self.candidates)
