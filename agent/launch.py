"""Stage 3/4 helper for START_MENU: turn obs.info (controls/description) into an ordered list of launch actions.

Generic by construction: nothing here knows a game id. Cues found in the text come first, in order of appearance
(controls before description); the remaining generic fallbacks follow, so an unreadable menu is still attempted.

`parse_launch_candidates` is the text-cue parse. `ordered_launch_candidates` is what the play loop walks: the candidates
the text names first, then the generic keys (Space, Enter), then the remaining clicks at generic viewport ratios, and a
generic "back" key (Escape) last, so a click that opened a settings page can be undone.

`LaunchPolicy` holds the pacing of attempts (documented constants below): every attempt is followed by a settle window
in which nothing else is sent, at most one input goes out per window, and bursts of attempts (and of blind clicks) are
bounded and followed by a cooldown, so a blind click cannot repeatedly hit non-play buttons at full speed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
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

BACK_KEY = "Escape"

# Pacing of launch attempts, on the 200 ms decision grid.
# SETTLE_TICKS: after an attempt the loop only observes for this many ticks (0.8 s of game time) before it judges the
# attempt or sends anything else. A real click/key took up to ~1 s to show on screen (screencast latency + page reaction),
# so judging at 1 tick (the old behaviour) mistook slow launches for failures and piled further inputs on top.
SETTLE_TICKS = 4
# A burst is at most MAX_ATTEMPTS_PER_BURST attempts of which at most MAX_CLICKS_PER_BURST are blind clicks; then the loop
# waits COOLDOWN_TICKS (10 s) and starts a new burst, so retries stay periodic (about 6 bursts in a 60 s menu, never a
# click every 0.8 s) while a menu that needs a late first interaction is still retried for the whole episode.
# IDLE_TICKS: at the start of every menu episode (a new game, a reload, a page the loop just adopted) nothing is sent for this
# many ticks (2 s): the scene tracker measures the menu's own behaviour (consecutive-frame noise and how far the screen wanders
# from a reference) before the first attempt, so a pulsing, scrolling or drifting menu is recognised as such. Periodic motion
# with a period up to about this window is fully seen; a slower one is only partly seen (documented limitation).
# REENTRY_IDLE_TICKS: after a return to the same menu (the game ended, a flicker reverted) the model of that menu is kept and
# only this short pause (0.4 s) lets the screen settle.
# IDLE_MAX_TICKS: the idle phase is held open while the menu is still in a transition (a loading frame, a fade-in, an intro
# cut, a slideshow that keeps cutting: see SceneTracker.idle_ready) so the noise window and the envelope hold only settled
# ticks; this bounds the wait (6 s) so the attempts always start eventually.
IDLE_TICKS = 10
REENTRY_IDLE_TICKS = 2
IDLE_MAX_TICKS = 3 * IDLE_TICKS
MAX_ATTEMPTS_PER_BURST = 8
MAX_CLICKS_PER_BURST = 3
COOLDOWN_TICKS = 50


@dataclass(frozen=True)
class LaunchPolicy:
    """How fast and how carefully launch attempts go out.

    `reliable_only`: unreliable (byte-equality) differences never confirm a menu exit and never judge an attempt.
    `verify`: a scene change is only tentative until the new scene shows life or control (see PlayLoop).
    `oracle` (see `LaunchPolicy.oracle`) is the policy of a loop whose difference function was injected: that function
    is an exact, instantaneous measurement (unit tests), so attempts are judged after the minimum latency of one tick.
    """

    settle_ticks: int = SETTLE_TICKS
    max_attempts_per_burst: int = MAX_ATTEMPTS_PER_BURST
    max_clicks_per_burst: int = MAX_CLICKS_PER_BURST
    cooldown_ticks: int = COOLDOWN_TICKS
    verify: bool = True
    idle_ticks: int = IDLE_TICKS
    reentry_idle_ticks: int = REENTRY_IDLE_TICKS
    idle_max_ticks: int = IDLE_MAX_TICKS

    @classmethod
    def oracle(cls) -> "LaunchPolicy":
        unbounded = 10**9
        return cls(settle_ticks=1, max_attempts_per_burst=unbounded, max_clicks_per_burst=unbounded, cooldown_ticks=0, verify=False,
                   idle_ticks=0, reentry_idle_ticks=0, idle_max_ticks=0)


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


def ordered_launch_candidates(info: Mapping[str, Any]) -> list[Action]:
    """The candidates the loop walks: text-named first, then generic keys, then remaining generic clicks, then back (Escape).

    Same candidates as `parse_launch_candidates` (reordered, never invented), plus one generic back key at the end.
    A "click" cue puts only the primary (centre) click among the text-named ones; the other click ratios are generic.
    """
    parsed = parse_launch_candidates(info)
    controls = str(info.get("controls", "") or "")
    description = str(info.get("description", "") or "")
    cued: list[str] = []
    for text in (controls, description):
        for kind in _cue_order(text):
            if kind not in cued:
                cued.append(kind)
    primary_click = [c for c in parsed if c.get("tool") == "click"][:1]
    ordered: list[Action] = []

    def add(action: Action) -> None:
        if action not in ordered:
            ordered.append(action)

    for kind in cued:
        if kind == "space":
            add({"tool": "press_key", "key": "Space"})
        elif kind == "enter":
            add({"tool": "press_key", "key": "Enter"})
        else:
            for click in primary_click:
                add(click)
    for key in ("Space", "Enter"):
        add({"tool": "press_key", "key": key})
    for action in parsed:
        add(action)
    add({"tool": "press_key", "key": BACK_KEY})
    return ordered


def launch_label(action: Mapping[str, Any], width: int, height: int) -> str:
    """The memory label of a launch action, in the naming explore.py uses: key name, or `click@<rx>,<ry>` (ratios)."""
    if action.get("tool") == "click":
        rx = float(action.get("x", 0)) / max(1, width - 1)
        ry = float(action.get("y", 0)) / max(1, height - 1)
        return f"click@{rx:.2f},{ry:.2f}"
    key = action.get("key")
    return key if isinstance(key, str) else str(action.get("tool", ""))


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
