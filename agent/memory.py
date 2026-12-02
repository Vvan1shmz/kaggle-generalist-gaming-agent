"""Stage 5 (remember): three memory tiers with different lifetimes."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

STEP_MEMORY_TICKS = 5
META_PRIORS_PER_GENRE = 5


@dataclass
class StepMemory:
    """Tier 1: last 3-5 ticks of (action -> screen change). Reset on death, reload or new game."""

    ticks: deque = field(default_factory=lambda: deque(maxlen=STEP_MEMORY_TICKS))
    stuck_count: int = 0

    def record(self, action: dict[str, Any], frame_changed: bool) -> None:
        self.ticks.append((action, frame_changed))
        self.stuck_count = 0 if frame_changed else self.stuck_count + 1

    def reset(self) -> None:
        self.ticks.clear()
        self.stuck_count = 0


@dataclass
class GameMemory:
    """Tier 2: rules for the current game. Survives death/reload, cleared when a new game starts."""

    menu_exit_action: dict[str, Any] | None = None
    good_keys: set[str] = field(default_factory=set)
    bad_keys: set[str] = field(default_factory=set)
    death_causes: list[str] = field(default_factory=list)
    prohibition: str = ""
    tactic: str = ""

    def reset(self) -> None:
        self.menu_exit_action = None
        self.good_keys.clear()
        self.bad_keys.clear()
        self.death_causes.clear()
        self.prohibition = ""
        self.tactic = ""


@dataclass
class MetaMemory:
    """Tier 3: per-genre priors kept across all games. Never stores game-specific pixel coordinates."""

    priors: dict[str, list[str]] = field(default_factory=dict)

    def add_prior(self, genre: str, text: str) -> bool:
        bucket = self.priors.setdefault(genre, [])
        if text in bucket or len(bucket) >= META_PRIORS_PER_GENRE:
            return False
        bucket.append(text)
        return True


@dataclass
class Memory:
    step: StepMemory = field(default_factory=StepMemory)
    game: GameMemory = field(default_factory=GameMemory)
    meta: MetaMemory = field(default_factory=MetaMemory)

    def on_death_or_reload(self) -> None:
        self.step.reset()

    def on_new_game(self) -> None:
        self.step.reset()
        self.game.reset()
