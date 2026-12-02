"""The in-game cognitive loop (docs/play-loop-design.md), as pure logic with no I/O.

Structure first: perception and goal extraction are stubs that a later task fills in
(heuristics first, VLM later). The stage order, mode set, skip rule and memory tiers are fixed by the design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .actions import SKIP, Action, should_skip, validate_action
from .explore import (
    MAX_DEATH_CAUSES,
    PROBE,
    ExplorePlan,
    PlanStep,
    Probe,
    ProbeResult,
    StuckLadder,
    Verdict,
    build_stuck_attempts,
    parse_control_probe_items,
)
from .launch import LaunchPlan, parse_launch_candidates
from .memory import Memory
from .modes import Mode, ModeSignals, decide_mode
from .perception import FRAME_CHANGE_THRESHOLD, MENU_EXIT_DIFF, frame_difference
from .protocol_adapter import normalize_tools, viewport_from
from .review import ReviewLedger

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900
REPLAY_RETRY_LIMIT = 2
# Leaving START_MENU needs an effective change (difference >= MENU_EXIT_DIFF) on this many consecutive ticks, so a
# one-tick blip or an animated menu is not mistaken for the game starting.
MENU_EXIT_CONFIRM_TICKS = 2
# STUCK bookkeeping is bounded: review errors per stall episode (ladder rounds) and per game.
MAX_STUCK_ROUNDS_REPORTED = 3
MAX_STUCK_REVIEW_ERRORS = 10


RELOAD_CODES = ("reload", "relaunch")


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _remaining_s(info: Any) -> float | None:
    """info["remaining_s"] as a float, None when absent (no budget) or not a number."""
    value = _get(info, "remaining_s")
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _dropped_requests_reload(dropped: Any) -> bool:
    """Official form: a list of {"tool", "code", "reason"}; only code reload/relaunch counts (input_failed does not).

    The legacy form (a plain string, or a list of strings) is matched by substring as before.
    """
    if not dropped:
        return False
    if isinstance(dropped, str):
        return any(code in dropped for code in RELOAD_CODES)
    if isinstance(dropped, (list, tuple)):
        for entry in dropped:
            if isinstance(entry, str):
                if any(code in entry for code in RELOAD_CODES):
                    return True
            elif _get(entry, "code") in RELOAD_CODES:
                return True
        return False
    return _get(dropped, "code") in RELOAD_CODES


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
        self.game_count = 0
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
        self._width = DEFAULT_WIDTH
        self._height = DEFAULT_HEIGHT
        self._probes: list[Probe] = []
        self._explore_plan: ExplorePlan | None = None
        self._explore_judged: set[str] = set()
        self._controllable_known = False
        self._ladder: StuckLadder | None = None
        self._ladder_round = 0
        self._stuck_errors = 0
        self._wanted: PlanStep | Probe | None = None

    def is_new_game(self, obs: Any) -> bool:
        """Elapsed time went backwards, or did not move with an empty last_action."""
        elapsed = float(_get(obs, "elapsed_s", 0.0) or 0.0)
        last_action = _get(obs, "last_action")
        if self._last_elapsed is None:
            return True
        return elapsed < self._last_elapsed or (elapsed == self._last_elapsed and not last_action)

    def is_reload(self, obs: Any) -> bool:
        last_action = _get(obs, "last_action")
        if not last_action:
            return False
        return _dropped_requests_reload(_get(last_action, "dropped"))

    def was_refused(self, obs: Any) -> bool:
        """The harness refused the previous action (last_action["ok"] is False): it never ran, so nothing is judged."""
        last_action = _get(obs, "last_action")
        return bool(last_action) and _get(last_action, "ok") is False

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
            controllable_known=perception.me_position is not None or self._controllable_known,
            stalled_s=self._stalled_s,
        )
        return decide_mode(sig)

    # Stage 4
    def choose_action(self, mode: Mode, obs: Any, perception: Perception) -> Action:
        """Stub policy: obey the skip rule, otherwise per-mode placeholder. Real policies replace the bodies."""
        program_left = float(_get(obs, "program_left_s", 0.0) or 0.0)
        emergency = perception.scene_changed
        self._wanted = None
        if should_skip(program_left, emergency):
            return dict(SKIP)
        if mode == Mode.START_MENU:
            if self._confirm_action is not None:
                return dict(SKIP)
            return self._launch_action()
        if mode == Mode.EXPLORE:
            return self._explore_action()
        if mode == Mode.STUCK:
            return self._stuck_action()
        return dict(SKIP)

    def _explore_action(self) -> Action:
        step = self._explore_plan.peek() if self._explore_plan is not None else None
        if step is None:
            return dict(SKIP)
        self._wanted = step
        return step.action

    def _stuck_action(self) -> Action:
        if self._ladder is None:
            self._ladder = self._new_ladder()
        probe = self._ladder.peek()
        if probe is None:
            return dict(SKIP)
        self._wanted = probe
        return dict(probe.action)

    def _new_ladder(self) -> StuckLadder:
        game = self.memory.game
        return StuckLadder(build_stuck_attempts(self._probes, game.good_keys, game.bad_keys, self._width, self._height))

    def _commit_wanted(self, action: Action) -> None:
        """Attribute an explore/stuck outcome only to what was emitted after the skip rule and schema validation.

        A step blocked by the skip rule was never wanted (nothing to commit): the plan waits and wants it again. A probe
        whose tool is missing from the live schema came back as skip: it is dropped (not judged, not retried).
        """
        wanted, self._wanted = self._wanted, None
        if wanted is None:
            return
        if isinstance(wanted, PlanStep):
            plan = self._explore_plan
            if plan is None:
                return
            if wanted.kind == PROBE and action.get("tool") != wanted.action.get("tool"):
                plan.drop()
            else:
                plan.commit(wanted)
            return
        ladder = self._ladder
        if ladder is None:
            return
        if action.get("tool") != wanted.action.get("tool"):
            ladder.drop()
        else:
            ladder.commit(wanted)

    def _clear_exploration(self) -> None:
        self._explore_plan = None
        self._ladder = None
        self._ladder_round = 0
        self._wanted = None

    def _observe_attempts(self, perception: Perception, info: Mapping[str, Any], refused: bool = False) -> None:
        """Judge the explore probe / stuck attempt committed on the previous tick against this tick's frame difference.

        A refused previous action never ran: it is discarded (not judged, nothing recorded about the key).
        """
        if self._in_menu:
            return
        if self._explore_plan is not None:
            if refused:
                self._explore_plan.discard_pending()
            else:
                result = self._explore_plan.observe(perception.difference)
                if result is not None:
                    self._record_probe_result(result)
        ladder = self._ladder
        if ladder is None:
            return
        if refused:
            ladder.discard_pending()
            outcome = None
        else:
            outcome = ladder.observe(perception.difference)
        if outcome is not None and outcome[1]:
            self._record_good(outcome[0].label)
            self._ladder = None
            self._ladder_round = 0
        elif ladder.exhausted:
            self._on_ladder_exhausted(ladder, info)

    def _record_good(self, label: str) -> None:
        self.memory.game.good_keys.add(label)
        self.memory.game.bad_keys.discard(label)

    def _record_probe_result(self, result: ProbeResult) -> None:
        """GOOD fills good_keys and flips controllable_known; BAD fills bad_keys unless the key already worked.

        INCONCLUSIVE sets neither. A key that already left the menu stays in good_keys even if it does nothing in the game
        body. Every judged label counts as tried, so a restarted schedule only probes untried keys.
        """
        label = result.probe.label
        self._explore_judged.add(label)
        if result.verdict is Verdict.GOOD:
            self._record_good(label)
            self._controllable_known = True
        elif result.verdict is Verdict.BAD and label not in self.memory.game.good_keys:
            self.memory.game.bad_keys.add(label)

    def _on_ladder_exhausted(self, ladder: StuckLadder, info: Mapping[str, Any]) -> None:
        """Whole ladder tried without effect: re-read the goal card, note the cause and a prohibition, start a new round."""
        tried = list(ladder.tried)
        if tried:
            self._ladder_round += 1
            game = self.memory.game
            self.goal = self.read_goal(info)
            cause = f"stuck: no screen change after {len(tried)} alternatives (round {self._ladder_round})"
            game.death_causes.append(cause)
            del game.death_causes[:-MAX_DEATH_CAUSES]
            game.prohibition = "do not repeat: " + ", ".join(tried) + " (no screen change while stuck)"
            if self._ladder_round <= MAX_STUCK_ROUNDS_REPORTED and self._stuck_errors < MAX_STUCK_REVIEW_ERRORS:
                self.review.record_error("decide_mode", cause, 2)
                self._stuck_errors += 1
        self._ladder = self._new_ladder()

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
        self._clear_exploration()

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
        untried = [p for p in self._probes if p.label not in self._explore_judged]
        self._explore_plan = ExplorePlan(untried)

    def _fail_attempt(self, was_replay: bool) -> None:
        if was_replay:
            self._replay_failures += 1
        elif self._launch_plan is not None:
            self._launch_plan.advance()

    def _update_menu_state(self, perception: Perception, refused: bool = False) -> None:
        """The previous tick's launch action shows up in this tick's frame (one-tick latency).

        Leaving the menu is sustained: the first effective change (difference >= MENU_EXIT_DIFF) is attributed to the
        launch action pending from the tick before and starts a confirmation; the menu is only left once
        MENU_EXIT_CONFIRM_TICKS consecutive ticks were effective. A tick without effective change cancels the
        confirmation and counts as a failed attempt. While confirming, choose_action returns skip.

        A launch attempt the harness refused never ran: it is not judged. A refused candidate moves on to the next one
        (so it is not repeated forever); a refused replay is simply tried again.
        """
        pending, was_replay = self._pending_launch, self._pending_is_replay
        self._pending_launch = None
        if refused and pending is not None:
            if not was_replay and self._launch_plan is not None and self._in_menu and self._confirm_action is None:
                self._launch_plan.advance()
            pending = None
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

    def tick(self, obs: Any, tools: Any = None) -> Action:
        """One decision as a flat action dict. `tools` is None, a name -> schema mapping or a list of ToolSpec-like."""
        if _get(obs, "image") is None:
            return dict(SKIP)
        elapsed = float(_get(obs, "elapsed_s", 0.0) or 0.0)
        info = _get(obs, "info", {}) or {}
        remaining = _remaining_s(info)
        if remaining is not None and remaining <= 0.0:
            return dict(SKIP)
        schemas = None if tools is None else normalize_tools(tools)
        width, height = viewport_from(info, schemas, DEFAULT_WIDTH, DEFAULT_HEIGHT)
        self._width, self._height = width, height
        info = {**info, "width": width, "height": height} if isinstance(info, Mapping) else {}
        refused = self.was_refused(obs)

        if self.is_new_game(obs):
            self.game_count += 1
            self.memory.on_new_game()
            self._probes = parse_control_probe_items(info)
            self._explore_judged.clear()
            self._controllable_known = False
            self._stuck_errors = 0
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
        self._update_menu_state(perception, refused)
        perception.in_menu = self._in_menu
        self._observe_attempts(perception, info, refused)
        tick_s = 0.0 if self._last_elapsed is None else max(0.0, elapsed - self._last_elapsed)
        if self._in_menu or perception.frame_changed:
            self._stalled_s = 0.0
        else:
            self._stalled_s += tick_s
        if self.mode == Mode.EXPLORE:
            self._explored_s += tick_s

        self.mode = self.decide_mode(perception)
        if self.mode != Mode.STUCK:
            self._ladder = None
            self._ladder_round = 0
        action = self.choose_action(self.mode, obs, perception)
        action = validate_action(action, schemas, width, height)
        self._commit_wanted(action)
        if self.mode == Mode.START_MENU and action.get("tool") != "skip":
            self._pending_launch = dict(action)
            self._pending_is_replay = self._next_is_replay
        self.remember(action, perception)
        self.micro_review(elapsed)

        self._last_elapsed = elapsed
        self.tick_count += 1
        return action
