"""The in-game cognitive loop (docs/play-loop-design.md), as pure logic with no I/O.

Structure first: perception and goal extraction are stubs that a later task fills in
(heuristics first, VLM later). The stage order, mode set, skip rule and memory tiers are fixed by the design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .actions import SKIP, Action, should_skip, validate_action
from .launch import LaunchPlan, parse_launch_candidates
from .memory import Memory
from .modes import Mode, ModeSignals, decide_mode
from .perception import FRAME_CHANGE_THRESHOLD, MENU_EXIT_DIFF, frame_difference
from .review import ReviewLedger

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900
REPLAY_RETRY_LIMIT = 2
# Leaving START_MENU needs an effective change (difference >= MENU_EXIT_DIFF) on this many consecutive ticks, so a
# one-tick blip or an animated menu is not mistaken for the game starting.
MENU_EXIT_CONFIRM_TICKS = 2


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
    difference: float = 0.0
    scene_changed: bool = False
    returned_to_menu: bool = False
    in_menu: bool = True
    me_position: tuple[int, int] | None = None


class PlayLoop:
    """Runs the six stages once per ~200 ms tick."""

    def __init__(self, difference_fn: Callable[[Any, Any], float] | None = None) -> None:
        self._difference_fn = difference_fn or frame_difference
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
        self._in_menu = True
        self._launch_plan: LaunchPlan | None = None
        self._pending_launch: Action | None = None
        self._pending_is_replay = False
        self._next_is_replay = False
        self._replay_failures = 0
        self._baseline_pending = True
        self._confirm_action: Action | None = None
        self._confirm_is_replay = False
        self._confirm_ticks = 0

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
        """Tolerant frame diff against the previous frame; the first frame after a (re)entry only sets the baseline.

        `difference` is the raw normalised difference; `frame_changed` is that difference past the noise tolerance.
        Locating the player and detecting a return to the menu come later.
        """
        image = _get(obs, "image")
        if self._baseline_pending:
            self._baseline_pending = False
            difference = 0.0
        else:
            difference = self._safe_difference(self._last_frame, image)
        self._last_frame = image
        changed = difference > 0.0 and difference >= FRAME_CHANGE_THRESHOLD
        return Perception(frame_changed=changed, difference=difference, in_menu=self._in_menu)

    def _safe_difference(self, prev: Any, cur: Any) -> float:
        try:
            value = float(self._difference_fn(prev, cur))
        except Exception:
            return 0.0
        return max(0.0, min(1.0, value)) if value == value else 0.0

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
        if mode == Mode.START_MENU:
            if self._confirm_action is not None:
                return dict(SKIP)
            return self._launch_action()
        return dict(SKIP)

    def _launch_action(self) -> Action:
        """Replay the learned menu-exit action first; fall back to the parsed candidates if replay keeps failing."""
        learned = self.memory.game.menu_exit_action
        if learned and self._replay_failures < REPLAY_RETRY_LIMIT:
            self._next_is_replay = True
            return dict(learned)
        self._next_is_replay = False
        if self._launch_plan is None:
            return dict(SKIP)
        if learned and self._launch_plan.current == learned:
            self._launch_plan.advance()
        return self._launch_plan.current

    def _enter_menu(self) -> None:
        self._in_menu = True
        self.mode = Mode.START_MENU
        self._pending_launch = None
        self._replay_failures = 0
        self._baseline_pending = True
        self._clear_confirmation()

    def _clear_confirmation(self) -> None:
        self._confirm_action = None
        self._confirm_is_replay = False
        self._confirm_ticks = 0

    def _leave_menu(self) -> None:
        action = self._confirm_action or {}
        self._clear_confirmation()
        self._in_menu = False
        self._replay_failures = 0
        self.memory.game.menu_exit_action = dict(action)
        key = action.get("key")
        if isinstance(key, str):
            self.memory.game.good_keys.add(key)

    def _fail_attempt(self, was_replay: bool) -> None:
        if was_replay:
            self._replay_failures += 1
        elif self._launch_plan is not None:
            self._launch_plan.advance()

    def _update_menu_state(self, perception: Perception) -> None:
        """The previous tick's launch action shows up in this tick's frame (one-tick latency).

        Leaving the menu is sustained: the first effective change (difference >= MENU_EXIT_DIFF) is attributed to the
        launch action pending from the tick before and starts a confirmation; the menu is only left once
        MENU_EXIT_CONFIRM_TICKS consecutive ticks were effective. A tick without effective change cancels the
        confirmation and counts as a failed attempt. While confirming, choose_action returns skip.
        """
        pending, was_replay = self._pending_launch, self._pending_is_replay
        self._pending_launch = None
        if not self._in_menu:
            return
        effective = perception.difference >= MENU_EXIT_DIFF
        if self._confirm_action is not None:
            if not effective:
                self._fail_attempt(self._confirm_is_replay)
                self._clear_confirmation()
                return
            self._confirm_ticks += 1
            if self._confirm_ticks >= MENU_EXIT_CONFIRM_TICKS:
                self._leave_menu()
            return
        if pending is None:
            return
        if effective:
            self._confirm_action = dict(pending)
            self._confirm_is_replay = was_replay
            self._confirm_ticks = 1
            if self._confirm_ticks >= MENU_EXIT_CONFIRM_TICKS:
                self._leave_menu()
        else:
            self._fail_attempt(was_replay)

    # Stage 5
    def remember(self, action: Action, perception: Perception) -> None:
        self.memory.step.record(action, perception.frame_changed)

    # Stage 6
    def micro_review(self, elapsed_s: float) -> None:
        stuck = self.mode == Mode.STUCK
        if self.review.micro_review_due(elapsed_s, stuck):
            self.review.mark_micro_review(elapsed_s)

    def tick(self, obs: Any, tools: Mapping[str, Any] | None = None) -> Action:
        if _get(obs, "image") is None:
            return dict(SKIP)
        elapsed = float(_get(obs, "elapsed_s", 0.0) or 0.0)
        info = _get(obs, "info", {}) or {}
        width = int(_get(info, "width", DEFAULT_WIDTH) or DEFAULT_WIDTH)
        height = int(_get(info, "height", DEFAULT_HEIGHT) or DEFAULT_HEIGHT)

        if self.is_new_game(obs):
            self.memory.on_new_game()
            self.goal = self.read_goal(info)
            self._launch_plan = LaunchPlan(parse_launch_candidates(info))
            self._enter_menu()
            self._game_started_s = elapsed
            self._stalled_s = 0.0
            self._explored_s = 0.0
        elif self.is_reload(obs):
            self.memory.on_death_or_reload()
            self._enter_menu()

        perception = self.perceive(obs)
        if perception.returned_to_menu and not self._in_menu:
            self.memory.on_death_or_reload()
            self._enter_menu()
        self._update_menu_state(perception)
        perception.in_menu = self._in_menu
        tick_s = 0.0 if self._last_elapsed is None else max(0.0, elapsed - self._last_elapsed)
        if self._in_menu or perception.frame_changed:
            self._stalled_s = 0.0
        else:
            self._stalled_s += tick_s
        if self.mode == Mode.EXPLORE:
            self._explored_s += tick_s

        self.mode = self.decide_mode(perception)
        action = self.choose_action(self.mode, obs, perception)
        action = validate_action(action, tools, width, height)
        if self.mode == Mode.START_MENU and action.get("tool") != "skip":
            self._pending_launch = dict(action)
            self._pending_is_replay = self._next_is_replay
        self.remember(action, perception)
        self.micro_review(elapsed)

        self._last_elapsed = elapsed
        self.tick_count += 1
        return action
