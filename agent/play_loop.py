"""The in-game cognitive loop (docs/play-loop-design.md), as pure logic with no I/O.

Structure first: perception and goal extraction are stubs that a later task fills in
(heuristics first, VLM later). The stage order, mode set, skip rule and memory tiers are fixed by the design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .actions import SKIP, Action, should_skip, validate_action
from .memory import Memory
from .modes import Mode, ModeSignals, decide_mode
from .review import ReviewLedger

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass
class GoalCard:
    """Stage 1 output: three lines."""

    how_to_score: str = ""
    how_to_lose: str = ""
    legal_inputs: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return bool(self.how_to_score and self.how_to_lose and self.legal_inputs)


@dataclass
class Perception:
    """Stage 2 output: the three per-tick state questions."""

    frame_changed: bool = False
    scene_changed: bool = False
    in_menu: bool = True
    me_position: tuple[int, int] | None = None


class PlayLoop:
    """Runs the six stages once per ~200 ms tick."""

    def __init__(self) -> None:
        self.memory = Memory()
        self.review = ReviewLedger()
        self.goal = GoalCard()
        self.mode = Mode.START_MENU
        self._last_elapsed: float | None = None
        self._last_frame: Any = None
        self._game_started_s = 0.0
        self._stalled_s = 0.0
        self._explored_s = 0.0
        self.tick_count = 0

    def is_new_game(self, obs: Any) -> bool:
        """Elapsed time went backwards, or did not move with an empty last_action."""
        elapsed = float(_get(obs, "elapsed_s", 0.0) or 0.0)
        last_action = _get(obs, "last_action")
        if self._last_elapsed is None:
            return True
        return elapsed < self._last_elapsed or (elapsed == self._last_elapsed and not last_action)

    def is_reload(self, obs: Any) -> bool:
        last_action = _get(obs, "last_action")
        dropped = str(_get(last_action, "dropped", "") or "") if last_action else ""
        return "reload" in dropped or "relaunch" in dropped

    # Stage 1
    def read_goal(self, info: Mapping[str, Any]) -> GoalCard:
        """Stub: derive the three-line goal card from description/controls. Heuristics land here later."""
        controls = str(info.get("controls", "") or "")
        description = str(info.get("description", "") or "")
        if not description and not controls:
            return GoalCard()
        return GoalCard(
            how_to_score="unknown (from description)",
            how_to_lose="unknown (from description)",
            legal_inputs=[controls] if controls else [],
        )

    # Stage 2
    def perceive(self, obs: Any) -> Perception:
        """Stub: frame change by raw bytes equality.

        Menu exit detection and locating the player come later, so the stub stays in START_MENU until then.
        """
        image = _get(obs, "image")
        changed = image is not None and image != self._last_frame
        self._last_frame = image
        return Perception(frame_changed=bool(changed), in_menu=self.mode == Mode.START_MENU)

    # Stage 3
    def decide_mode(self, perception: Perception) -> Mode:
        sig = ModeSignals(
            in_menu=perception.in_menu,
            goal_card_ready=self.goal.ready,
            explored_s=self._explored_s,
            controllable_known=perception.me_position is not None,
            stalled_s=self._stalled_s,
        )
        return decide_mode(sig)

    # Stage 4
    def choose_action(self, mode: Mode, obs: Any, perception: Perception) -> Action:
        """Stub policy: obey the skip rule, otherwise per-mode placeholder. Real policies replace the bodies."""
        program_left = float(_get(obs, "program_left_s", 0.0) or 0.0)
        emergency = perception.scene_changed
        if should_skip(program_left, emergency):
            return dict(SKIP)
        if mode == Mode.START_MENU and self.memory.game.menu_exit_action:
            return dict(self.memory.game.menu_exit_action)
        return dict(SKIP)

    # Stage 5
    def remember(self, action: Action, perception: Perception) -> None:
        self.memory.step.record(action, perception.frame_changed)

    # Stage 6
    def micro_review(self, elapsed_s: float) -> None:
        stuck = self.mode == Mode.STUCK
        if self.review.micro_review_due(elapsed_s, stuck):
            self.review.mark_micro_review(elapsed_s)

    def tick(self, obs: Any, tools: Mapping[str, Any] | None = None) -> Action:
        elapsed = float(_get(obs, "elapsed_s", 0.0) or 0.0)
        info = _get(obs, "info", {}) or {}
        width = int(_get(info, "width", DEFAULT_WIDTH) or DEFAULT_WIDTH)
        height = int(_get(info, "height", DEFAULT_HEIGHT) or DEFAULT_HEIGHT)

        if self.is_new_game(obs):
            self.memory.on_new_game()
            self.goal = self.read_goal(info)
            self.mode = Mode.START_MENU
            self._game_started_s = elapsed
            self._stalled_s = 0.0
            self._explored_s = 0.0
        elif self.is_reload(obs):
            self.memory.on_death_or_reload()
            self.mode = Mode.START_MENU

        perception = self.perceive(obs)
        tick_s = 0.0 if self._last_elapsed is None else max(0.0, elapsed - self._last_elapsed)
        self._stalled_s = 0.0 if perception.frame_changed else self._stalled_s + tick_s
        if self.mode == Mode.EXPLORE:
            self._explored_s += tick_s

        self.mode = self.decide_mode(perception)
        action = self.choose_action(self.mode, obs, perception)
        action = validate_action(action, tools, width, height)
        self.remember(action, perception)
        self.micro_review(elapsed)

        self._last_elapsed = elapsed
        self.tick_count += 1
        return action
