"""Stage 3 (decide mode): exactly four modes, one per tick, never mixed."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Mode(str, Enum):
    START_MENU = "start_menu"
    EXPLORE = "explore"
    SCORE = "score"
    STUCK = "stuck"


EXPLORE_WINDOW_S = 2.5
STUCK_AFTER_S = 3.0


@dataclass
class ModeSignals:
    """Facts the perception stage hands to mode selection."""

    in_menu: bool = True
    goal_card_ready: bool = False
    explored_s: float = 0.0
    controllable_known: bool = False
    stalled_s: float = 0.0


def decide_mode(sig: ModeSignals) -> Mode:
    """Pick the single mode for this tick.

    Order matters: menu first, then stuck recovery, then exploration, then scoring.
    SCORE is only reachable with a goal card and finished exploration.
    """
    if sig.in_menu:
        return Mode.START_MENU
    if sig.stalled_s >= STUCK_AFTER_S:
        return Mode.STUCK
    explored = sig.controllable_known or sig.explored_s >= EXPLORE_WINDOW_S
    if not explored or not sig.goal_card_ready:
        return Mode.EXPLORE
    return Mode.SCORE
