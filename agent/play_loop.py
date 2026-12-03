"""The in-game cognitive loop (docs/play-loop-design.md), as pure logic with no I/O.

Structure first: perception and goal extraction are stubs that a later task fills in
(heuristics first, VLM later). The stage order, mode set, skip rule and memory tiers are fixed by the design.
"""

from __future__ import annotations

import math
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
from .launch import IDLE_MAX_TICKS, SETTLE_TICKS, LaunchPlan, LaunchPolicy, launch_label, ordered_launch_candidates
from .memory import Memory
from .modes import Mode, ModeSignals, decide_mode
from .perception import (
    FRAME_CHANGE_THRESHOLD,
    MENU_EXIT_DIFF,
    Decoder,
    bytes_difference,
    decode_with,
    thumbnail_difference,
)
from .protocol_adapter import normalize_tools, viewport_from
from .review import ReviewLedger
from .scene import CADENCE_K, LATE_EFFECT_TICKS, SceneReading, SceneTracker
from .score import ScorePolicy

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900
REPLAY_RETRY_LIMIT = 2
# Leaving START_MENU needs an effective change (difference >= MENU_EXIT_DIFF) on this many consecutive ticks, so a
# one-tick blip or an animated menu is not mistaken for the game starting.
MENU_EXIT_CONFIRM_TICKS = 2
# STUCK bookkeeping is bounded: review errors per stall episode (ladder rounds) and per game.
MAX_STUCK_ROUNDS_REPORTED = 3
MAX_STUCK_REVIEW_ERRORS = 10

# A scene change is only tentative ("launch candidate worked") until the new scene shows life or control.
# QUIET_AFTER_INPUT_TICKS: a consecutive difference counts as idle noise only more than this many ticks after the last input
# (the attempt's own effect shows within the settle window). LIFE_TICKS: ticks of activity above the menu's own idle level
# that count as "the new scene is alive" (0.6 s); the first TENTATIVE_SETTLE_TICKS after the exit are the tail of the
# transition itself and are not counted. TENTATIVE_MAX_S bounds the verification (EXPLORE 2.5 s + stall 3 s + one stuck
# ladder round is about 8.5 s) so an unverified launch can never linger. MAX_STATIC_RETURNS caps how often a long
# static screen after a verified launch is treated as "back at the menu" per game.
QUIET_AFTER_INPUT_TICKS = 2
# Entering SCORE (from EXPLORE or STUCK) first sends nothing for this many ticks (0.4 s): the screen still shows the
# afterglow of the last probe/attempt, and the first reading of the scene's own motion comes before the first program.
SCORE_HANDOVER_BEATS = 2
LIFE_TICKS = 3
TENTATIVE_SETTLE_TICKS = 2
TENTATIVE_MAX_S = 12.0
# ANIMATED_CONTROL_HITS: a tentative launch out of a menu that keeps cutting is verified only by this many distinct
# controls that visibly changed the screen (EXPLORE probes judged against the control-beat noise); life alone cannot tell.
ANIMATED_CONTROL_HITS = 2
# A scene change that followed an earlier transition of the menu by G ticks may be a menu that cuts with period G: nothing is
# verified for CADENCE_K x G ticks (at most MAX_HOLD_TICKS, the idle wait) after it, and a cut that nobody caused inside that
# window marks the scene as cutting by itself (probes and ladder attempts keep inputs frequent, so a cut cannot be
# attributed to a missing input). Without an earlier transition two such cuts are needed.
# A tentative launch whose only evidence is ONE cut-like response to a control (a page that answers to one key and then stays
# put) is credited SINGLE_HIT_HOLD_TICKS after that response if no cut follows that a repeated press of the same key (same
# latency +-1) does not explain: cutting menus need two distinct controls.
MAX_HOLD_TICKS = IDLE_MAX_TICKS
SPONTANEOUS_CUTS_ALONE = 2
SINGLE_HIT_HOLD_TICKS = MAX_HOLD_TICKS
MAX_STATIC_RETURNS = 3
# RETURN_CONFIRM_TICKS: ticks near the pre-launch frame before a verified game counts as back at the menu. MENU_EXIT_CONFIRM_TICKS
# is the other direction and stays 2; a menu look-alike frame that lasts one or two ticks (a pause card, a flash, one blend
# frame on the way to the menu) must not flip the state.
RETURN_CONFIRM_TICKS = 3
# RESCUE_TICKS: a scene that stays far from the verified menu baseline for this many ticks (a confirm window plus an attempt's
# settle window) and shows activity above the menu's own is re-declared as a launch even though nothing we sent explains it.
RESCUE_TICKS = MENU_EXIT_CONFIRM_TICKS + SETTLE_TICKS
# Control audit: a verified launch is provisional until a control has answered *repeatedly*. A single probe answer is no
# evidence: a menu region that animates by itself (a carousel, a ticker) answers one press in P by coincidence, and every
# verification path counts such a coincidence. After AUDIT_TRIAL_S seconds of game the loop presses a label that answered once
# (or, failing that, the launch action) AUDIT_TRIALS times with control beats in between (the explore schedule). The press is
# *answered* when the screen shows activity above its own noise (the tracker's `active`) inside the probe's judging window:
# AUDIT_TRIAL_PASS answers, and more than the control beats showed by themselves, are evidence (a coincidence passes with
# probability of the order of (1/P)^4 for a screen that swaps every P ticks).
# The launch is withdrawn as unverified only on conclusive negative evidence: at most AUDIT_TRIALS - AUDIT_TRIAL_PASS answers
# in the trial of every tried label (a trial with an unreliable tick is void), or no label to try and AUDIT_BAD_PROBES probes
# judged BAD by AUDIT_WINDOW_S; and only for a screen that is judgeable: it moves on its own in at least AUDIT_BURSTS separate
# bursts (several events, not one run of motion that ends in a static screen: that is a game that ended, which STUCK and the
# return-to-menu rules handle) and on at most AUDIT_CONSTANT_SHARE of the ticks (a sprite, an animation or a scrolling world
# moves on nearly all of them: a press cannot be told from the motion, so such a launch is kept and no trial is spent on it).
AUDIT_WINDOW_S = 20.0
AUDIT_TRIAL_S = 5.0
AUDIT_TRIALS = 6
AUDIT_TRIAL_PASS = 4
AUDIT_BAD_PROBES = 3
AUDIT_MAX_LABELS = 2
AUDIT_BURSTS = 3
# A screen that moves on more than this share of the ticks is in constant motion (a sprite, an animation, a scrolling world):
# whether a press changed anything cannot be told from the motion, so such a launch is never withdrawn on that evidence.
AUDIT_CONSTANT_SHARE = 0.4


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
    # `difference` is a pixel measure ("thumbnail", or an injected difference function) or byte equality ("bytes").
    # Byte equality is unreliable: it never confirms a menu exit, never judges a probe and never resets the stall timer.
    reliable: bool = True
    difference_source: str = "thumbnail"


@dataclass
class _Tentative:
    """A scene change that has not yet shown life or control (see PlayLoop._leave_menu)."""

    action: dict[str, Any]
    started_s: float
    judged: set[str]
    bad: set[str]
    controllable: bool
    causes: list[str]
    prohibition: str
    ticks: int = 0
    active: int = 0
    animated: bool = False
    hits: dict[str, bool] = field(default_factory=dict)
    hold_ticks: int = 0
    spontaneous: int = 0
    cut_ticks: list[int] = field(default_factory=list)
    hit_tick: int | None = None
    hit_latency: int | None = None
    good: set[str] = field(default_factory=set)
    prior_exit: dict[str, Any] | None = None


class PlayLoop:
    """Runs the six stages once per ~200 ms tick."""

    def __init__(
        self,
        difference_fn: Callable[[Any, Any], float] | None = None,
        decoder: Decoder | None = None,
        policy: LaunchPolicy | None = None,
    ) -> None:
        """`difference_fn` replaces the pixel measurement (an exact oracle: unit tests); `decoder` replaces the thumbnail
        decoder (Pillow by default; the hook for tests and for a future pure-Python decoder). Without a decoder that works
        the loop only has byte equality, which is flagged unreliable and never decides anything about the game."""
        self._difference_fn = difference_fn
        self._decoder = decoder
        self._policy = policy or (LaunchPolicy.oracle() if difference_fn is not None else LaunchPolicy())
        self._tracker = SceneTracker(confirm_ticks=MENU_EXIT_CONFIRM_TICKS)
        self._last_thumb: list[float] | None = None
        self._reading: SceneReading | None = None
        self._attempt_age: int | None = None
        self._since_input = 10**6
        self._last_input_labels: frozenset[str] = frozenset()
        self._cut_latency = 0
        self._now_s = 0.0
        self._cooldown_left = 0
        self._idle_left = 0
        self._idle_used = 0
        self._burst_attempts = 0
        self._burst_clicks = 0
        self._failed_labels: set[str] = set()
        self._last_attempt: Action | None = None
        self._last_attempt_replay = False
        self._tentative: _Tentative | None = None
        self._verified_launch = False
        self._static_returns = 0
        self._static_return_due = False
        self._score: ScorePolicy | None = None
        self._score_pending: tuple[Action, Any] | None = None
        self._score_beats = 0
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
        self._stuck_pause = 0
        self._stuck_errors = 0
        self._wanted: PlanStep | Probe | None = None
        self._audit: _Tentative | None = None
        self._audit_start_s = 0.0
        self._audit_evidence = False
        self._audit_actions: dict[str, Action] = {}
        self._audit_tried: list[str] = []
        self._audit_alive = 0
        self._audit_ticks = self._audit_active = 0
        self._trial_window_active = False
        self._audit_carry: tuple[_Tentative, tuple[Any, ...]] | None = None
        self._audit_was_active = False
        self._trial_void = False
        self._trial: ExplorePlan | None = None
        self._trial_label = ""
        self._trial_good = 0
        self._audit_bad = 0
        self._audit_failed = False
        self._trial_wanted: PlanStep | None = None
        self._unresponsive_page = False
        self._rescue_blocked = False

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
        `reliable` says whether the difference is a pixel measure (both thumbnails decoded, or an injected difference
        function) or only byte equality. The decoded thumbnail also feeds the scene tracker (agent/scene.py), whose
        reading is kept for the menu logic. Detecting a return to the menu uses that reading after a verified launch.
        """
        image = _get(obs, "image")
        thumb = decode_with(image, self._decoder)
        prev_thumb = self._last_thumb
        injected = self._difference_fn is not None
        if self._baseline_pending:
            self._baseline_pending = False
            difference, reliable = 0.0, injected or thumb is not None
            source = "injected" if injected else ("thumbnail" if thumb is not None else "bytes")
        elif injected:
            difference, reliable, source = self._safe_difference(self._last_frame, image), True, "injected"
        else:
            value = thumbnail_difference(prev_thumb, thumb) if prev_thumb and thumb else None
            if value is None:
                difference, reliable, source = bytes_difference(self._last_frame, image), False, "bytes"
            else:
                difference, reliable, source = value, True, "thumbnail"
        self._last_frame = image
        self._last_thumb = thumb
        age = self._attempt_age
        settled = age is None or age >= self._policy.settle_ticks
        quiet = self._since_input > QUIET_AFTER_INPUT_TICKS
        idle = (
            self._in_menu
            and age is None
            and self._tentative is None
            and self._confirm_action is None
            and (self._idle_left > 0 or self._since_input > self._policy.settle_ticks + 2 * LATE_EFFECT_TICKS)
        )
        self._reading = self._tracker.observe(thumb, quiet=quiet, learn=self._in_menu, settled=settled, idle=idle)
        if thumb is None:
            self._reading = None
            self._idle_left = 0
        changed = difference > 0.0 and difference >= FRAME_CHANGE_THRESHOLD
        returned = (
            self._verified_launch
            and not self._in_menu
            and self._tentative is None
            and self._reading is not None
            and self._reading.near_streak >= RETURN_CONFIRM_TICKS
        )
        return Perception(
            frame_changed=changed,
            difference=difference,
            returned_to_menu=returned,
            in_menu=self._in_menu,
            reliable=reliable,
            difference_source=source,
        )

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
        """Obey the skip rule, otherwise the policy of the mode (menu launch, explore probe, stuck ladder, score program)."""
        program_left = float(_get(obs, "program_left_s", 0.0) or 0.0)
        emergency = perception.scene_changed
        self._wanted = None
        self._trial_wanted = None
        self._score_pending = None
        if should_skip(program_left, emergency):
            return dict(SKIP)
        if mode == Mode.START_MENU:
            if self._confirm_action is not None or self._pending_launch is not None:
                return dict(SKIP)
            return self._launch_action()
        if self._trial is not None:
            return self._trial_action()
        if mode == Mode.EXPLORE:
            return self._explore_action()
        if mode == Mode.STUCK:
            return self._stuck_action()
        return self._score_action()

    def _score_action(self) -> Action:
        """SCORE (agent/score.py): short sequences from the verified good keys, with an explore/exploit rhythm."""
        if self._score is None:
            self._score = ScorePolicy(self._probes, self._width, self._height)
        if self._score_beats > 0:
            self._score_beats -= 1
            return dict(SKIP)
        game = self.memory.game
        action, probe = self._score.next_action(
            game.good_keys, game.bad_keys, blind_ok=self._verified_launch and self._tentative is None
        )
        if action is None:
            return dict(SKIP)
        self._score_pending = (action, probe)
        return action

    def _explore_action(self) -> Action:
        step = self._explore_plan.peek() if self._explore_plan is not None else None
        if step is None:
            return dict(SKIP)
        self._wanted = step
        return step.action

    def _stuck_action(self) -> Action:
        # One alternative per settle window (the oracle policy's window is one tick, so unit tests see one per tick), and a
        # pause after a whole round: a static screen must not turn the ladder into an input on every tick.
        if self._stuck_pause > 0:
            self._stuck_pause -= 1
            return dict(SKIP)
        if self._since_input < self._policy.settle_ticks:
            return dict(SKIP)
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
        self._stuck_pause = 0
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
                result = self._explore_plan.observe(perception.difference, perception.reliable)
                if result is not None:
                    self._record_probe_result(result)
        ladder = self._ladder
        if ladder is None:
            return
        if refused:
            ladder.discard_pending()
            outcome = None
        else:
            outcome = ladder.observe(perception.difference, perception.reliable)
        tentative = self._tentative
        if outcome is not None and outcome[1] and tentative is not None and tentative.animated:
            outcome = None
        if outcome is not None and outcome[1]:
            self._audit_actions[outcome[0].label] = dict(outcome[0].action)
            self._record_good(outcome[0].label)
            self._ladder = None
            self._ladder_round = 0
        elif ladder.exhausted:
            self._on_ladder_exhausted(ladder, info)

    def _record_good(self, label: str) -> None:
        tentative = self._tentative
        if tentative is not None:
            # While a launch is tentative a response is only a candidate: a response that coincides with a cut of the scene
            # may be the scene cutting by itself (the whole screen changing is what a slideshow does, and what a probe on a
            # static screen looks like), a scene that is known to cut needs several distinct controls, and nothing is
            # credited inside the window in which a menu that cuts with the period of its last transition would cut again.
            cutlike = self._reading is not None and self._reading.cut_start
            tentative.hits[label] = tentative.hits.get(label, True) and cutlike
            if cutlike and tentative.hit_tick is None:
                tentative.hit_tick = tentative.ticks
                tentative.hit_latency = self._cut_latency
            self._credit_hits(tentative)
            return
        self.memory.game.good_keys.add(label)
        self.memory.game.bad_keys.discard(label)

    def _credit_hits(self, tentative: _Tentative) -> None:
        if tentative.ticks < tentative.hold_ticks or not tentative.hits:
            return
        strong = any(not cutlike for cutlike in tentative.hits.values())
        if tentative.animated:
            credited = len(tentative.hits) >= ANIMATED_CONTROL_HITS
        else:
            credited = strong or len(tentative.hits) >= ANIMATED_CONTROL_HITS
            if not credited and tentative.hit_tick is not None:
                credited = tentative.ticks - tentative.hit_tick >= SINGLE_HIT_HOLD_TICKS
        if not credited:
            return
        for hit in tentative.hits:
            self.memory.game.good_keys.add(hit)
            self.memory.game.bad_keys.discard(hit)
        self._verify_launch()

    def _record_probe_result(self, result: ProbeResult) -> None:
        """GOOD fills good_keys and flips controllable_known; BAD fills bad_keys unless the key already worked.

        INCONCLUSIVE sets neither. A key that already left the menu stays in good_keys even if it does nothing in the game
        body. Every judged label counts as tried, so a restarted schedule only probes untried keys.
        """
        label = result.probe.label
        self._explore_judged.add(label)
        if result.verdict is Verdict.GOOD:
            self._audit_actions[label] = dict(result.probe.action)
            self._record_good(label)
            self._controllable_known = True
        elif result.verdict is Verdict.BAD and label not in self.memory.game.good_keys:
            self.memory.game.bad_keys.add(label)
            self._audit_bad += 1

    def _on_ladder_exhausted(self, ladder: StuckLadder, info: Mapping[str, Any]) -> None:
        """Whole ladder tried without effect: re-read the goal card, note the cause and a prohibition, start a new round.

        With a launch still tentative this is the end of its verification window (EXPLORE plus the first ladder round
        without a change or a good key): the launch is unverified. After a verified launch, a ladder round that ends on a
        screen that never moved is treated as a return to the menu (bounded by MAX_STATIC_RETURNS per game).
        """
        if self._tentative is not None:
            self._unverified_launch()
            return
        if self._verified_launch and self._last_thumb is not None and self._static_returns < MAX_STATIC_RETURNS:
            self._static_return_due = True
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
        self._stuck_pause = self._policy.cooldown_ticks

    def _label(self, action: Action) -> str:
        return launch_label(action, self._width, self._height)

    def _input_labels(self, action: Action) -> frozenset[str]:
        """Every control an emitted action touches (the key of a press, the keys of a sequence, the click spot)."""
        if action.get("tool") == "sequence":
            keys = {k for step in action.get("steps") or [] if isinstance(step, Mapping) for k in step.get("keys") or []}
            return frozenset(k for k in keys if isinstance(k, str))
        return frozenset({self._label(action)})

    def _start_cooldown(self) -> None:
        self._cooldown_left = self._policy.cooldown_ticks
        self._burst_attempts = 0
        self._burst_clicks = 0

    def _launch_action(self) -> Action:
        """Replay the learned menu-exit action first; otherwise the next untried candidate, within the attempt budget.

        Candidates a verification found unverified (`_failed_labels`) are skipped; when every candidate failed the list is
        reopened after a cooldown. A burst of attempts (and of blind clicks) is bounded, then the loop waits (cooldown).
        """
        if self._cooldown_left > 0 or self._idle_left > 0:
            return dict(SKIP)
        learned = self.memory.game.menu_exit_action
        if learned and self._replay_failures < REPLAY_RETRY_LIMIT:
            self._next_is_replay = True
            return dict(learned)
        self._next_is_replay = False
        plan = self._launch_plan
        if plan is None:
            return dict(SKIP)
        if learned and plan.current == learned:
            plan.advance()
        for _ in range(len(plan.candidates)):
            if self._label(plan.current) not in self._failed_labels:
                break
            plan.advance()
        else:
            self._failed_labels.clear()
            self._start_cooldown()
            return dict(SKIP)
        candidate = plan.current
        policy = self._policy
        is_click = candidate.get("tool") == "click"
        if self._burst_attempts >= policy.max_attempts_per_burst or (
            is_click and self._burst_clicks >= policy.max_clicks_per_burst
        ):
            self._start_cooldown()
            return dict(SKIP)
        return candidate

    def _enter_menu(self, adopt_page: bool = False, continuous: bool = False, cut_ticks: Any = ()) -> None:
        """(Re-)enter START_MENU.

        `adopt_page`: the frame on screen is a verified new menu page (new reference, noise and envelope forgotten, a full
        idle observation phase). `continuous`: the frame just observed belongs to the menu the loop returns to (the game
        ended, a flicker reverted): it becomes the reference for the next attempt and the measured idle model is kept, so
        only a short pause is needed when that model is valid. Otherwise (a new game, a reload) continuity is broken and
        the menu is observed for the full idle phase before the first attempt.
        """
        self._in_menu = True
        self.mode = Mode.START_MENU
        self._pending_launch = None
        self._attempt_age = None
        self._replay_failures = 0
        self._baseline_pending = True
        self._tentative = None
        if self._audit is not None:
            tried = list(self._audit_tried)
            if self._trial is not None and tried:
                tried.pop()
            self._audit_carry = (
                self._audit,
                (self._now_s - self._audit_start_s, self._audit_alive, self._audit_active, self._audit_ticks, tried, self._audit_failed),
            )
        self._audit = None
        self._trial = None
        self._verified_launch = False
        self._static_return_due = False
        self._score = None
        self._cooldown_left = 0
        self._burst_attempts = 0
        self._burst_clicks = 0
        self._clear_confirmation()
        self._clear_exploration()
        self._idle_used = 0
        if adopt_page:
            self._tracker.adopt_page(cut_ticks)
            self._idle_left = self._policy.idle_ticks
        elif continuous and self._tracker.model_valid:
            self._tracker.rebase()
            self._idle_left = self._policy.reentry_idle_ticks
        else:
            if continuous:
                self._tracker.rebase()
            else:
                self._tracker.break_continuity()
            self._idle_left = self._policy.idle_ticks

    def _clear_confirmation(self) -> None:
        self._confirm_action = None
        self._confirm_is_replay = False
        self._confirm_ticks = 0

    def _commit_launch(self, action: Action) -> None:
        """The launch is verified (or needs no verification): remember its action for replay and credit its key."""
        self._verified_launch = True
        self.memory.game.menu_exit_action = dict(action)
        key = action.get("key")
        if isinstance(key, str):
            self.memory.game.good_keys.add(key)
            self.memory.game.bad_keys.discard(key)
        label = self._label(action) if action else ""
        self.memory.game.bad_keys.discard(label)
        self._failed_labels.discard(label)

    def _leave_menu(self) -> None:
        """The menu exit is confirmed (sustained absolute change or a sustained scene change).

        With verification on (the default for measured frames) the exit is tentative: nothing is recorded for replay yet,
        EXPLORE starts, and the launch counts as worked only once the new scene shows life or control (`_verify_launch`);
        a replay of an already verified action is not re-verified. Without verification (an injected difference function)
        the action is recorded at once.
        """
        action = self._confirm_action or {}
        was_replay = self._confirm_is_replay
        self._clear_confirmation()
        self._pending_launch = None
        self._attempt_age = None
        self._in_menu = False
        self._replay_failures = 0
        untried = [p for p in self._probes if p.label not in self._explore_judged]
        self._explore_plan = ExplorePlan(untried)
        game = self.memory.game
        self._audit_actions = {}
        self._audit_bad = 0
        if self._policy.verify and not was_replay:
            self._tentative = _Tentative(
                action=dict(action),
                started_s=self._now_s,
                judged=set(self._explore_judged),
                bad=set(game.bad_keys),
                controllable=self._controllable_known,
                causes=list(game.death_causes),
                prohibition=game.prohibition,
                animated=self._tracker.cutting or self._unresponsive_page,
                hold_ticks=self._hold_ticks(),
                cut_ticks=[] if self._tracker.epoch_cut_tick is None else [self._tracker.epoch_cut_tick],
                good=set(game.good_keys),
                prior_exit=None if game.menu_exit_action is None else dict(game.menu_exit_action),
            )
        else:
            self._commit_launch(action)
            carry, self._audit_carry = self._audit_carry, None
            if carry is not None and was_replay:
                self._begin_audit(carry[0], carry[1])

    def _rescue_launch(self) -> None:
        """The loop is in START_MENU but the screen is far from the menu it verified and alive: the game is running (the
        launch was lost to a menu look-alike frame). Declare the launch again, tentatively, from the menu baseline."""
        self._tracker.reclaim_baseline()
        self._confirm_action = dict(self.memory.game.menu_exit_action or self._last_attempt or {})
        self._confirm_is_replay = False
        self._leave_menu()

    def _hold_ticks(self) -> int:
        gap = self._tracker.prior_gap()
        if gap is None:
            return 0
        return min(MAX_HOLD_TICKS, int(math.ceil(CADENCE_K * gap)))

    def _verify_launch(self) -> None:
        tentative, self._tentative = self._tentative, None
        if tentative is not None:
            self._commit_launch(tentative.action)
            self._begin_audit(tentative)

    def _begin_audit(self, tentative: _Tentative, carried: tuple[Any, ...] | None = None) -> None:
        """A launch was just verified: it stays provisional until a control answers repeatedly (see AUDIT_* above).

        `carried`: the audit was interrupted by a return to the menu before it concluded and this is the replay of that launch:
        the evidence and the time already spent count, so a screen that happens to look like the menu every few seconds cannot
        keep restarting the audit."""
        self._audit = tentative
        self._audit_start_s = self._now_s
        self._audit_tried = []
        self._audit_alive = self._audit_active = self._audit_ticks = 0
        self._audit_was_active = False
        self._trial_void = False
        self._trial_window_active = False
        self._audit_failed = False
        self._trial = None
        if carried is not None:
            elapsed, self._audit_alive, self._audit_active, self._audit_ticks, tried, self._audit_failed = carried
            self._audit_start_s = self._now_s - elapsed
            self._audit_tried = list(tried)
        if tentative.action:
            label = self._label(tentative.action)
            if label not in tentative.bad:
                self._audit_actions.setdefault(label, dict(tentative.action))

    def _audit_clear(self, proven: bool) -> None:
        self._audit = None
        self._audit_carry = None
        self._trial = None
        if proven:
            self._unresponsive_page = False
            self._rescue_blocked = False

    def _audit_step(self, perception: Perception) -> None:
        """Per tick while a verified launch is provisional: judge the control trial, start one, or withdraw the launch."""
        if self._audit is None or self._in_menu or self._tentative is not None:
            return
        reading = self._reading
        if perception.reliable:
            self._audit_ticks += 1
            active = perception.frame_changed or (reading is not None and reading.active)
            if active:
                self._audit_active += 1
                if not self._audit_was_active:
                    self._audit_alive += 1
            self._audit_was_active = active
        if self._trial is not None:
            result = self._trial.observe(perception.difference, perception.reliable)
            if perception.reliable and self._audit_was_active:
                self._trial_window_active = True
            if result is not None:
                if self._trial_window_active and perception.reliable:
                    self._trial_good += 1
                self._trial_window_active = False
            if not perception.reliable:
                self._trial_void = True
            if not self._trial.done:
                return
            void, self._trial_void = self._trial_void, False
            beat_events = sum(1 for d in self._trial.beat_differences if d >= FRAME_CHANGE_THRESHOLD)
            self._trial = None
            if self._trial_good >= AUDIT_TRIAL_PASS and self._trial_good > beat_events + 1:
                self._audit_clear(proven=True)
                return
            if self._trial_good <= AUDIT_TRIALS - AUDIT_TRIAL_PASS and not void:
                self._audit_failed = True
        elapsed = self._now_s - self._audit_start_s
        untried = [label for label in self._audit_actions if label not in self._audit_tried]
        if elapsed >= AUDIT_TRIAL_S and untried and len(self._audit_tried) < AUDIT_MAX_LABELS:
            if not self._audit_judgeable():
                self._audit_clear(proven=False)
                return
            label = untried[0]
            self._audit_tried.append(label)
            probe = Probe(label, dict(self._audit_actions[label]))
            self._trial = ExplorePlan([probe] * AUDIT_TRIALS, max_probes=AUDIT_TRIALS)
            self._trial_good = 0
            return
        if untried and len(self._audit_tried) < AUDIT_MAX_LABELS and elapsed < AUDIT_WINDOW_S:
            return
        if self._audit_tried:
            conclusive = self._audit_failed
        else:
            conclusive = elapsed >= AUDIT_WINDOW_S and self._audit_bad >= AUDIT_BAD_PROBES
        if not conclusive:
            if self._audit_tried or elapsed >= AUDIT_WINDOW_S:
                self._audit_clear(proven=False)
        elif self._audit_judgeable() and self._audit_alive >= AUDIT_BURSTS:
            self._withdraw_launch()
        elif elapsed >= AUDIT_WINDOW_S:
            self._audit_clear(proven=False)

    def _audit_judgeable(self) -> bool:
        """A press can only be told from the screen's own motion when the screen moves some of the time, not all of it."""
        return 0 < self._audit_active <= AUDIT_CONSTANT_SHARE * self._audit_ticks

    def _withdraw_launch(self) -> None:
        """The verified launch never got an answer from a control: the screen moves by itself. Treat the launch as unverified.

        Its label joins `bad_keys` and the failed set, what the probes concluded is forgotten, the replay action is dropped, the
        page's later launches need two controls to answer (`animated`), and the baseline rescue stays off for the game."""
        tentative, self._audit = self._audit, None
        self._audit_carry = None
        if tentative is None:
            return
        game = self.memory.game
        self._undo_tentative_exploration(tentative)
        game.good_keys.clear()
        game.good_keys.update(tentative.good)
        game.menu_exit_action = tentative.prior_exit
        label = self._label(tentative.action) if tentative.action else ""
        if label:
            game.bad_keys.add(label)
            self._failed_labels.add(label)
        self._unresponsive_page = True
        self._rescue_blocked = True
        self._fail_attempt(False)
        self.memory.on_death_or_reload()
        self._enter_menu(adopt_page=True)

    def _trial_action(self) -> Action:
        trial = self._trial
        step = trial.peek() if trial is not None else None
        if step is None:
            return dict(SKIP)
        self._trial_wanted = step
        return step.action

    def _commit_trial(self, action: Action) -> None:
        wanted, self._trial_wanted = self._trial_wanted, None
        trial = self._trial
        if wanted is None or trial is None:
            return
        if wanted.kind == PROBE:
            self._trial_window_active = False
        if wanted.kind == PROBE and action.get("tool") != wanted.action.get("tool"):
            trial.drop()
        else:
            trial.commit(wanted)

    def _undo_tentative_exploration(self, tentative: _Tentative) -> None:
        """Forget what EXPLORE/STUCK concluded on a scene that turned out not to be the game."""
        game = self.memory.game
        self._explore_judged.clear()
        self._explore_judged.update(tentative.judged)
        game.bad_keys.clear()
        game.bad_keys.update(tentative.bad)
        self._controllable_known = tentative.controllable
        game.death_causes[:] = tentative.causes
        game.prohibition = tentative.prohibition
        self._explored_s = 0.0
        self._stalled_s = 0.0

    def _unverified_launch(self) -> None:
        """The scene changed but stayed static and unresponsive: not the game. Record the candidate as failed and go on.

        The candidate's label joins `bad_keys` (and the per-menu failed set, so the next attempts skip it), what the probes
        concluded on this page is forgotten, the frame on screen becomes the new menu-page baseline, and START_MENU
        continues with the remaining candidates (including the generic back key).
        """
        tentative, self._tentative = self._tentative, None
        if tentative is None:
            return
        self._undo_tentative_exploration(tentative)
        label = self._label(tentative.action) if tentative.action else ""
        game = self.memory.game
        if label and label not in game.good_keys:
            game.bad_keys.add(label)
            self._failed_labels.add(label)
        self._fail_attempt(False)
        self.memory.on_death_or_reload()
        self._enter_menu(adopt_page=True, cut_ticks=tentative.cut_ticks if tentative.animated else ())

    def _revert_tentative(self) -> None:
        """The frame went back to the pre-attempt menu: the change was a flicker, not a launch."""
        tentative, self._tentative = self._tentative, None
        if tentative is None:
            return
        self._undo_tentative_exploration(tentative)
        self._tracker.accept_epoch(proven_menu=True)
        self._fail_attempt(False)
        self.memory.on_death_or_reload()
        self._enter_menu(continuous=True)

    def _verify_tentative(self, perception: Perception) -> None:
        """Per tick while a launch is tentative: life, a flicker back to the baseline, or the time limit decide."""
        tentative = self._tentative
        if tentative is None or self._in_menu:
            return
        tentative.ticks += 1
        reading = self._reading
        cut_start = reading is not None and perception.reliable and reading.cut_start
        if cut_start:
            self._cut_latency = self._since_input
        # A cut explained by pressing the hit key again must come with the latency of the first response (a page answers at
        # its own pace): inputs are never more than a settle window apart, so any cut is "near" one of them.
        repeats_hit = (
            self._since_input <= self._policy.settle_ticks
            and not self._last_input_labels.isdisjoint(tentative.hits)
            and (tentative.hit_latency is None or abs(self._since_input - tentative.hit_latency) <= 1)
        )
        if cut_start and not repeats_hit:
            tentative.spontaneous += 1
            tentative.cut_ticks.append(self._tracker.tick)
            if tentative.hit_tick is not None and tentative.ticks > tentative.hit_tick:
                # The page that "responded" cuts again although nothing we sent explains it: it was the scene cutting.
                tentative.animated = True
                tentative.hits.clear()
                tentative.hit_tick = None
            if tentative.spontaneous >= (1 if tentative.hold_ticks else SPONTANEOUS_CUTS_ALONE):
                tentative.animated = True
        if reading is not None and perception.reliable and tentative.ticks > TENTATIVE_SETTLE_TICKS:
            if reading.active and not reading.cut and not tentative.animated:
                tentative.active += 1
            if tentative.active >= LIFE_TICKS and tentative.ticks >= tentative.hold_ticks:
                self._verify_launch()
                return
            if reading.near_streak >= MENU_EXIT_CONFIRM_TICKS:
                self._revert_tentative()
                return
        if tentative.hits:
            self._credit_hits(tentative)
            if self._tentative is None:
                return
        if self._now_s - tentative.started_s >= TENTATIVE_MAX_S:
            self._unverified_launch()

    def _fail_attempt(self, was_replay: bool) -> None:
        self._tracker.accept_epoch(proven_menu=False)
        if was_replay:
            self._replay_failures += 1
        elif self._launch_plan is not None:
            self._launch_plan.advance()

    def _update_menu_state(self, perception: Perception, refused: bool = False) -> None:
        """Judge the launch attempt(s) against what the screen did, one tick at a time.

        An attempt owns a settle window of `policy.settle_ticks` ticks (1 for an injected oracle difference function, the
        old one-tick latency; SETTLE_TICKS for measured frames). Nothing else is sent while it runs (`choose_action` skips).
        Two routes leave the menu, both only on reliable differences:

        * absolute: the first effective change (difference >= MENU_EXIT_DIFF, and not merely the frame snapping back to
          the pre-attempt baseline: a blip is two big differences, in and out) is attributed to the pending attempt and
          starts a confirmation; the menu is left once MENU_EXIT_CONFIRM_TICKS consecutive ticks were effective. A tick
          without effective change cancels it (a failed attempt once the window is over);
        * relative: the scene tracker (agent/scene.py) reports a change that is large against the scene's own idle noise
          and sustained for MENU_EXIT_CONFIRM_TICKS ticks after the window.

        When the window is over and nothing is under way the attempt failed and the plan moves on; while a transition is
        visibly under way (a step in the last ticks, or an elevated reference distance) the loop waits a few more ticks
        instead of piling a second input on it. Unreliable differences never confirm anything: the attempt simply
        expires and the next candidate follows after the cooldown rules.

        A launch attempt the harness refused never ran: it is not judged. A refused candidate moves on to the next one
        (so it is not repeated forever); a refused replay is simply tried again.
        """
        pending, was_replay = self._pending_launch, self._pending_is_replay
        if refused and pending is not None:
            if not was_replay and self._launch_plan is not None and self._in_menu and self._confirm_action is None:
                self._launch_plan.advance()
            self._pending_launch = None
            self._attempt_age = None
            pending = None
        if not self._in_menu:
            self._pending_launch = None
            self._attempt_age = None
            return
        settle = self._policy.settle_ticks
        age = self._attempt_age
        window_over = pending is None or age is None or age >= settle
        reliable = perception.reliable
        reading = self._reading if reliable else None
        back_at_baseline = reading is not None and reading.near_reference
        explained = reading is not None and reading.explained
        effective = reliable and perception.difference >= MENU_EXIT_DIFF and not back_at_baseline and not explained

        if (
            reading is not None
            and self._tentative is None
            and self._confirm_action is None
            and not self._rescue_blocked
            and reading.far_streak >= RESCUE_TICKS
            and reading.far_alive >= LIFE_TICKS
        ):
            self._rescue_launch()
            return
        if reading is not None and reading.scene_changed:
            attributed = pending if pending is not None else self._last_attempt
            self._confirm_action = dict(attributed or {})
            self._confirm_is_replay = was_replay if pending is not None else self._last_attempt_replay
            self._leave_menu()
            return
        if self._confirm_action is not None:
            if effective:
                self._confirm_ticks += 1
                if self._confirm_ticks >= MENU_EXIT_CONFIRM_TICKS:
                    self._leave_menu()
                return
            was = self._confirm_is_replay
            self._clear_confirmation()
            if pending is None:
                self._fail_attempt(was)
                self._attempt_age = None
                return
        if pending is None:
            return
        if effective:
            self._confirm_action = dict(pending)
            self._confirm_is_replay = was_replay
            self._confirm_ticks = 1
            if window_over:
                self._pending_launch = None
                self._attempt_age = None
            if self._confirm_ticks >= MENU_EXIT_CONFIRM_TICKS:
                self._leave_menu()
            return
        if window_over:
            if reading is not None and age is not None and age < settle + 2 * LATE_EFFECT_TICKS:
                if reading.streak > 0 or reading.elevated or reading.in_progress:
                    return
            self._fail_attempt(was_replay)
            self._pending_launch = None
            self._attempt_age = None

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
            self._unresponsive_page = False
            self._rescue_blocked = False
            self._audit_carry = None
            self._stuck_errors = 0
            self.goal = self.read_goal(info)
            self._launch_plan = LaunchPlan(ordered_launch_candidates(info))
            self._tracker.reset()
            self._last_thumb = None
            self._failed_labels.clear()
            self._last_attempt = None
            self._last_attempt_replay = False
            self._static_returns = 0
            self._enter_menu()
            self._game_started_s = elapsed
            self._stalled_s = 0.0
            self._explored_s = 0.0
        elif self.is_reload(obs):
            self.memory.on_death_or_reload()
            self._enter_menu()

        self._now_s = elapsed
        self._since_input += 1
        if self._attempt_age is not None:
            self._attempt_age += 1
        if self._in_menu and self._cooldown_left > 0:
            self._cooldown_left -= 1

        perception = self.perceive(obs)
        if perception.returned_to_menu and not self._in_menu:
            self.memory.on_death_or_reload()
            self._enter_menu(continuous=True)
            perception.scene_changed = True
        self._update_menu_state(perception, refused)
        perception.in_menu = self._in_menu
        self._verify_tentative(perception)
        self._audit_step(perception)
        self._observe_score(perception)
        self._observe_attempts(perception, info, refused)
        if self._static_return_due:
            self._static_return_due = False
            self._static_returns += 1
            self.memory.on_death_or_reload()
            self._enter_menu(continuous=True)
            perception.scene_changed = True
        perception.in_menu = self._in_menu
        tick_s = 0.0 if self._last_elapsed is None else max(0.0, elapsed - self._last_elapsed)
        reading = self._reading
        moving = perception.frame_changed or (reading is not None and reading.active)
        if self._in_menu or (perception.reliable and moving):
            self._stalled_s = 0.0
        elif perception.reliable:
            self._stalled_s += tick_s
        if self.mode == Mode.EXPLORE:
            self._explored_s += tick_s

        previous_mode = self.mode
        self.mode = self.decide_mode(perception)
        if self.mode == Mode.SCORE and previous_mode != Mode.SCORE:
            self._score_beats = SCORE_HANDOVER_BEATS
        if self.mode != Mode.STUCK:
            self._ladder = None
            self._ladder_round = 0
            self._stuck_pause = 0
        action = self.choose_action(self.mode, obs, perception)
        action = validate_action(action, schemas, width, height)
        self._commit_wanted(action)
        self._commit_trial(action)
        self._commit_score(action)
        if action.get("tool") != "skip":
            self._since_input = 0
            self._last_input_labels = self._input_labels(action)
        if self.mode == Mode.START_MENU and action.get("tool") != "skip":
            self._pending_launch = dict(action)
            self._pending_is_replay = self._next_is_replay
            self._last_attempt = dict(action)
            self._last_attempt_replay = self._next_is_replay
            self._attempt_age = 0
            self._tracker.mark_attempt()
            self._burst_attempts += 1
            if action.get("tool") == "click":
                self._burst_clicks += 1
        if self._in_menu and self._idle_left > 0:
            self._idle_used += 1
            holding = (
                self._idle_left <= 1
                and self._idle_used < self._policy.idle_max_ticks
                and not self._tracker.idle_ready()
            )
            if not holding:
                self._idle_left -= 1
        self.remember(action, perception)
        self.micro_review(elapsed)

        self._last_elapsed = elapsed
        self.tick_count += 1
        return action

    def _observe_score(self, perception: Perception) -> None:
        """Feed this tick's difference to the SCORE policy; a finished control probe is judged like an EXPLORE probe."""
        if self._score is None or self._in_menu:
            return
        result = self._score.observe(perception.difference, perception.reliable)
        if result is not None:
            self._record_probe_result(result)

    def _commit_score(self, action: Action) -> None:
        pending, self._score_pending = self._score_pending, None
        if pending is None or self._score is None:
            return
        sent, probe = pending
        if action.get("tool") == sent.get("tool"):
            self._score.commit(probe)
