"""The in-game cognitive loop (docs/play-loop-design.md), as pure logic with no I/O.

Structure first: perception and goal extraction are stubs that a later task fills in
(heuristics first, VLM later). The stage order, mode set, skip rule and memory tiers are fixed by the design.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .actions import SKIP, Action, should_skip, validate_action
from .audit import FAIL, PASS, PASS_MARGIN, ControlRound
from .explore import (
    EDGE_CLICK_RATIOS,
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
from .launch import (
    BACK_KEY,
    IDLE_MAX_TICKS,
    SETTLE_TICKS,
    LaunchPlan,
    LaunchPolicy,
    click_at_ratio,
    launch_label,
    ordered_launch_candidates,
)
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
from .scene import BLOCK_SHARE, CADENCE_K, CELL_FLOOR, JITTER_FLOOR, LATE_EFFECT_TICKS, MAX_LEVEL, SceneReading, SceneTracker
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
# A page opened by a click is often a Settings/Credits/help surface that answers once to a navigation key and then stays.
# Such a click launch needs this many distinct controls before it can be verified; the single-hit hold used by keyboard
# launches does not apply.
CLICK_LAUNCH_CONTROL_HITS = 2
# A single click-page response can only be supporting evidence when the page is already showing life; a static settings page
# has control hits but no ongoing activity.
CLICK_LAUNCH_SUPPORT_HITS = 2
MAX_STATIC_RETURNS = 3
# A coherent surface can suppress the static-return fallback for this many exhausted ladder rounds per game. It is a
# bounded benefit for static gameplay (a maze/board) and cannot turn a textured Settings/Credits/illustration page into an
# unbounded STUCK episode; after the cap the old static-return route runs unchanged.
MAX_COHERENT_SURFACE_EXEMPTIONS = 2
# RETURN_CONFIRM_TICKS: ticks near the pre-launch frame before a verified game counts as back at the menu. MENU_EXIT_CONFIRM_TICKS
# is the other direction and stays 2; a menu look-alike frame that lasts one or two ticks (a pause card, a flash, one blend
# frame on the way to the menu) must not flip the state.
RETURN_CONFIRM_TICKS = 3
# After the first leave from START_MENU, a return to the menu needs the current whole frame to be within twice the measured
# static-frame jitter of the pre-launch menu baseline. Before that first leave the existing adaptive near_reference rule is
# unchanged; this gate prevents a slightly different secondary page from restarting the full launch cycle.
POST_LEAVE_MENU_DISTANCE = 2 * JITTER_FLOOR
POST_LEAVE_ESCAPE_COOLDOWN_TICKS = 10
# ESCAPE_STUCK_AFTER: after this many consecutive failed Escape attempts in the post-leave Escape-only state the loop
# escalates to the generic edge/button click spots (explore.EDGE_CLICK_RATIOS: bottom, right, left, top centre), one per
# attempt window and bounded by the existing burst caps, then gives Escape another turn after a full rotation. The
# LaunchPlan (Space/Enter/centre clicks) stays banned; a hard relaunch stays the only way to re-open it (F32).
ESCAPE_STUCK_AFTER = 3
# Soft withdrawal (F33): once every EDGE_CLICK_RATIOS spot of an escalation has been sent and resolved without leaving
# START_MENU (Escape failed ESCAPE_STUCK_AFTER times, then the whole edge rotation failed too), the screen is no longer
# treated as a menu: the loop resumes explore/score play from it without recording a launch, without condemning any key and
# without replaying anything. The same frame cannot flip the loop straight back to START_MENU (no near-baseline return and
# no static-return fallback) until the screen has moved away from the menu baseline for RETURN_CONFIRM_TICKS ticks. The
# LaunchPlan (Space/Enter/centre clicks) stays banned in START_MENU; a hard relaunch stays the only exception.
# The withdrawal is soft in two more ways: it never fires on a screen already known to move by itself (the scene tracker
# saw the menu cut by itself recently or during this menu episode, or the audit withdrew a launch because the page moved
# without the controls): such a page stays a menu as before. And the resumed play is time-boxed by one exhausted
# stuck-ladder round on the withdrawn frame: a screen that answers nothing re-enters START_MENU (post-leave, Escape first)
# instead of being played forever.
# RESCUE_TICKS: a scene that stays far from the verified menu baseline for this many ticks (a confirm window plus an attempt's
# settle window) and shows activity above the menu's own is re-declared as a launch even though nothing we sent explains it.
RESCUE_TICKS = MENU_EXIT_CONFIRM_TICKS + SETTLE_TICKS
# Control audit (F4, F5): a verified launch is provisional until it is shown that the screen does not merely move by itself. A
# single probe answer is no evidence: a menu region that animates by itself (a carousel, a ticker) answers one press in P by
# coincidence, and every verification path counts such a coincidence.
# * Attribution (F5): screen activity inside the answer window of any input the loop sent (explore probe, SCORE program, stuck
#   attempt, trial press: anything that actually ran) belongs to that input and is never evidence that the screen moves by
#   itself. A tick is "quiet" only when no input and no running program lies within AUDIT_ANSWER_TICKS of it (and it does not
#   continue an answer that began inside the window). AUDIT_ANSWER_TICKS (3.2 s) is the documented bound for the response
#   latency of a game; a slower response is not attributed.
# * The first AUDIT_TRIAL_S seconds are normal play for the audit's judgement; the hold starts AUDIT_HOLD_LEAD_S (3.2 s =
#   AUDIT_ANSWER_TICKS ticks) earlier so that the first quiet tick (one that is not within the answer window of the last input)
#   comes at AUDIT_TRIAL_S. Then, if the screen was not in near-constant motion over those seconds (a
#   game that answers or moves on more than AUDIT_CONSTANT_SHARE of its ticks cannot be told from motion by presses: it is
#   kept), the audit holds all input (skip) so quiet ticks exist. The hold ends, and the launch is kept, at the latest
#   AUDIT_WINDOW_S seconds after the verification whatever the screen shows (also when the frames are unreliable), and it is
#   suspended while one of the last AUDIT_RELIABLE_TICKS ticks was unreliable. A screen is judgeable only if its quiet ticks
#   (at least AUDIT_SHARE_TICKS of them: the screen's own share of active ticks is not estimated from fewer) show at least
#   AUDIT_BURSTS separate bursts of activity, on at most AUDIT_CONSTANT_SHARE of those ticks. A static screen (no burst in
#   AUDIT_STATIC_TICKS quiet ticks) or one with too few quiet ticks is not judgeable and the launch is kept: a game that does
#   nothing until it is pressed is exactly that.
# * Trial (agent/audit.py): only for a judgeable screen. A round presses a lead control, measures its response delay (at most
#   AUDIT_TRIAL_DELAY_TICKS), presses n more times at jittered spacings and counts the follow-up presses followed by activity at
#   that delay (+-1 tick). n is AUDIT_FOLLOWUPS (4) on a quiet screen. When a window of that width would show activity by
#   itself with more than AUDIT_BUSY_NULL probability q (the larger of the independent-ticks estimate and the measured share of
#   3-tick windows among the last AUDIT_QUIET_LOG quiet ticks: periodic activity fills more windows), n grows to the smallest
#   value that leaves the pass bar one unanswered press of room, (PASS_MARGIN + 1) / (1 - q), at least AUDIT_FOLLOWUPS_BUSY (6)
#   and at most AUDIT_FOLLOWUPS_MAX (10). With E the answers the screen's own activity predicts (n x q) and H the answered
#   presses, the round passes at H >= the pass bar (AUDIT_ROUND_PASS, or AUDIT_ROUND_PASS_BUSY when busy) and H - E >=
#   PASS_MARGIN, fails at H - E <= FAIL_MARGIN, and is void between the two bars (the launch is kept). It is also void when
#   the pass bar exceeds n (the screen is too busy for n presses to prove anything: nothing is pressed), on a frozen screen
#   and on an unreliable tick. A pass proves the launch.
# * Footprint (F11): on quiet ticks the loop also records which thumbnail cells changed (by more than the scene tracker's
#   CELL_FLOOR): the cells the screen moves on by itself. When the activity null q is above AUDIT_BUSY_NULL and those cells
#   are known, the round is judged by fresh activity only (a tick that changes a cell outside that set): the lead's delay and
#   every answer are measured on it, and q is the share of 3-tick windows among the last AUDIT_NOVEL_TICKS quiet ticks that
#   brought a cell not seen before (the larger of the independent and the windowed estimate, as above). A cursor, a ticker or
#   a logo block that animates by itself ends up in the set and answers nothing; the player's cells do not. A footprint round
#   that cannot pass (new cells keep appearing) falls back to the activity round, and a round that cannot pass either keeps
#   the launch. A frozen screen is still told by plain activity. What it cannot tell apart: a game whose keys only move the
#   self-moving thing along its own path (their answer is inside the set); two failed footprint rounds withdraw it.
# * Withdrawal needs AUDIT_FAILED_ROUNDS failed rounds that are independent measurements: each has its own lead press and
#   delay and uses the next label of the set (so keys and directions vary); the second starts AUDIT_FRESH_QUIET_TICKS ticks
#   after the first ended with no input (the first's last answer window has passed by then), and the screen must still be
#   judgeable at the second failure. Rounds start until AUDIT_WINDOW_S; the whole audit ends, launch kept, AUDIT_MAX_S after
#   the verification, a round in progress included. A return to the menu interrupts an audit: its evidence is carried to the
#   replay of the launch and to a new verification of the page within AUDIT_MAX_S.
#   The launch whose audit was interrupted joins the chain of the new verification; a withdrawal condemns the whole chain, so
#   that a menu is not "verified" again by the replay (trusted without an audit) of an earlier launch it already inherited.
# * A scene cut is not self-motion: a tick that changes more than AUDIT_SELF_CELL_SHARE of the thumbnail cells never joins the
#   footprint (a death or level change would otherwise make every later answer look like the screen's own motion). The hold
#   is released when a change of more than AUDIT_PAGE_CUT_SHARE of the cells is followed by AUDIT_PAGE_STATIC_TICKS still ticks
#   (a game-over page; the stuck handler can then return the loop to the menu) and resumes when the page moves again.
# * Labels the audit may press: the controls that answered inside the game (explore/stuck probes judged GOOD), the launch
#   label and the parsed control probes, except Enter/Return/Escape and a click at the launch position. No label, no
#   trial, no withdrawal. A verified launch is pressed at most AUDIT_MAX_PRESSES times by the audit in total.
AUDIT_WINDOW_S = 20.0
AUDIT_MAX_S = 40.0
AUDIT_RELIABLE_TICKS = 3
AUDIT_SHARE_TICKS = 30
AUDIT_FRESH_QUIET_TICKS = 3
AUDIT_BUSY_NULL = 0.25
AUDIT_FOLLOWUPS_BUSY = 6
AUDIT_FOLLOWUPS_MAX = 10
AUDIT_QUIET_LOG = 200
AUDIT_NOVEL_TICKS = 20
AUDIT_SELF_CELL_SHARE = 0.25
AUDIT_PAGE_CUT_SHARE = 0.5
AUDIT_PAGE_STATIC_TICKS = 16
AUDIT_ROUND_PASS_BUSY = 4
AUDIT_TRIAL_S = 5.0
AUDIT_HOLD_LEAD_S = 3.2
AUDIT_BURSTS = 3
AUDIT_CONSTANT_SHARE = 0.4
AUDIT_ANSWER_TICKS = 16
AUDIT_TRIAL_DELAY_TICKS = 8
AUDIT_MIN_QUIET_TICKS = 10
AUDIT_MIN_TICKS = 8
AUDIT_NEAR_CONSTANT_SHARE = 0.8
AUDIT_STATIC_TICKS = 40
AUDIT_FOLLOWUPS = 4
AUDIT_ROUND_PASS = 3
AUDIT_FAILED_ROUNDS = 2
AUDIT_MAX_LABELS = 3
AUDIT_SPACING_JITTER = (0, 1, 2, 1)
AUDIT_MAX_PRESSES = 32
AUDIT_FORBIDDEN_KEYS = frozenset({"enter", "return", "numpadenter", "escape", "esc"})


# Dropped-request codes that mean the game restarted (see `is_reload`). `reload` is the soft form: the page left (the
# game reloaded itself, e.g. a death that restarts the run). `relaunch` is the hard form: the browser crashed and the
# harness relaunched it. Both re-enter START_MENU; after a verified leave only the hard form may replay the remembered
# launch (F28): a soft page-left reload is an ordinary post-leave menu return and uses Escape like every other one.
RELOAD_CODES = ("reload", "relaunch")
HARD_RELOAD_CODES = ("relaunch",)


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


def _elapsed_s(obs: Any) -> float | None:
    """obs["elapsed_s"] as a float, None when absent/None/bool/unparseable/NaN.

    Callers must not invent 0.0 for an unusable mid-episode clock: storing that in `_last_elapsed` would hide a later
    real restart at 0 (not backwards vs 0) and let stall/explore timers jump by the previous clock (F29 Bugbot).
    """
    value = _get(obs, "elapsed_s")
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _dropped_code_matches(dropped: Any, codes: tuple[str, ...]) -> bool:
    """Whether a dropped-requests value carries one of the given codes. Official form: a list of {"tool", "code",
    "reason"}; only the code decides (input_failed/release_failed do not match, reason text does not). The legacy form
    (a plain string, or a list of strings) is matched by substring as before.
    """
    if not dropped:
        return False
    if isinstance(dropped, str):
        return any(code in dropped for code in codes)
    if isinstance(dropped, (list, tuple)):
        for entry in dropped:
            if isinstance(entry, str):
                if any(code in entry for code in codes):
                    return True
            elif _get(entry, "code") in codes:
                return True
        return False
    return _get(dropped, "code") in codes


def _dropped_requests_reload(dropped: Any) -> bool:
    """Any dropped reload-ish code (soft page-left reload or hard browser relaunch): the menu must be re-entered."""
    return _dropped_code_matches(dropped, RELOAD_CODES)


def _dropped_hard_reload(dropped: Any) -> bool:
    """Only the hard code (the browser crashed and the harness relaunched it): the one that may replay the launch."""
    return _dropped_code_matches(dropped, HARD_RELOAD_CODES)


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
        decoder (default: Pillow, then the pure-stdlib JPEG decoder of agent/jpeg_thumb.py; the hook for tests). When no
        decoder works (progressive/corrupt JPEG, unknown format) the loop only has byte equality, which is flagged
        unreliable and never decides anything about the game."""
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
        self._has_left_start_menu = False
        self._strong_reentry = False
        self._post_leave_escape_failures = 0
        self._post_leave_click_index = 0
        self._post_leave_edge_clicks = 0
        self._next_is_edge = False
        self._pending_is_edge = False
        self._false_menu_withdrawn = False
        self._withdrawn_play = False
        self._withdrawn_return_due = False
        self._post_leave_menu_cut = False
        self._post_leave_escape_cooldown = 0
        self._post_leave_escape_restore_verified = False
        self._static_returns = 0
        self._coherent_surface_exemptions = 0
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
        self._audit_launch_s = 0.0
        self._audit_actions: dict[str, Action] = {}
        self._audit_tried: list[str] = []
        self._audit_ticks = self._audit_active = 0
        self._audit_quiet_ticks = self._audit_quiet_active = self._audit_alive = 0
        self._audit_was_active = False
        self._audit_attributed = False
        self._audit_settled = -1
        self._audit_checked = False
        self._audit_fails = 0
        self._audit_presses = 0
        self._audit_since_unreliable = 10**6
        self._audit_gap_left = 0
        self._audit_quiet_log: list[bool] = []
        self._audit_self_cells: set[int] = set()
        self._audit_novel_log: list[bool] = []
        self._audit_chain: list[Action] = []
        self._audit_prev_thumb: list[float] | None = None
        self._audit_carry: tuple[_Tentative, tuple[Any, ...]] | None = None
        self._since_busy = 10**6
        self._trial: ControlRound | None = None
        self._trial_wanted: Probe | None = None
        self._unresponsive_page = False
        self._rescue_blocked = False

    @property
    def _post_leave_escape_only(self) -> bool:
        """The post-leave Escape-only state, derived live (the F30 belt): the menu was left — tentatively or verified
        (the ban arms on the first leave, F31) — and no hard relaunch armed the current menu entry. Every reader
        (`_launch_action`, the menu-exit classification, the Escape cooldown) sees the same live condition, so no
        menu-entry path can re-open the launch cycle by forgetting a flag write: after the first leave, START_MENU
        emits Escape or nothing unless a dropped `relaunch` armed `_strong_reentry` for this entry."""
        return self._in_menu and self._has_left_start_menu and not self._strong_reentry

    def is_new_game(self, obs: Any) -> bool:
        """The episode clock went backwards; the very first observation starts the first game.

        A frozen clock (a page-left reload whose observation stalls the harness and carries no action echo) or an
        unusable one (absent, None, bool, unparseable, NaN) is not a new game: a spurious reset after a verified menu
        exit would clear the post-leave gate and the remembered launch action and re-arm the first-boot
        Space/Enter/click launch cycle (F29, a death-restart reload that dropped nothing).
        """
        if self._last_elapsed is None:
            return True
        elapsed = _elapsed_s(obs)
        if elapsed is None:
            return False
        return elapsed < self._last_elapsed

    def is_reload(self, obs: Any) -> bool:
        """The previous action was dropped because the game restarted (a page-left reload or a browser relaunch)."""
        last_action = _get(obs, "last_action")
        if not last_action:
            return False
        return _dropped_requests_reload(_get(last_action, "dropped"))

    def is_hard_reload(self, obs: Any) -> bool:
        """Only the hard form of `is_reload`: the browser crashed and the harness relaunched it. A hard reload is the
        one post-leave re-entry that may replay the remembered launch action."""
        last_action = _get(obs, "last_action")
        if not last_action:
            return False
        return _dropped_hard_reload(_get(last_action, "dropped"))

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
        if self._false_menu_withdrawn and self._reading is not None and self._reading.far_streak >= RETURN_CONFIRM_TICKS:
            self._false_menu_withdrawn = False  # the screen left the withdrawn menu look: ordinary return detection again
        changed = difference > 0.0 and difference >= FRAME_CHANGE_THRESHOLD
        returned = (
            self._verified_launch
            and not self._in_menu
            and self._tentative is None
            and self._reading is not None
            and self._reading.near_streak >= RETURN_CONFIRM_TICKS
            and (not self._has_left_start_menu or self._reading.distance <= POST_LEAVE_MENU_DISTANCE)
            and not self._false_menu_withdrawn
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
        self._score_pending = None
        if should_skip(program_left, emergency):
            return dict(SKIP)
        if mode == Mode.START_MENU:
            if self._confirm_action is not None or self._pending_launch is not None:
                return dict(SKIP)
            return self._launch_action()
        if self._trial is not None:
            return self._trial_action()
        if self._audit_holding():
            return dict(SKIP)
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
            game.good_keys,
            game.bad_keys,
            blind_ok=(self._verified_launch or self._withdrawn_play) and self._tentative is None,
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
        if tentative.action.get("tool") == "click":
            credited = len(tentative.hits) >= CLICK_LAUNCH_CONTROL_HITS or (
                bool(tentative.hits) and tentative.active >= CLICK_LAUNCH_SUPPORT_HITS
            )
        elif tentative.animated:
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

    def _on_ladder_exhausted(self, ladder: StuckLadder, info: Mapping[str, Any]) -> None:
        """Whole ladder tried without effect: re-read the goal card, note the cause and a prohibition, start a new round.

        With a launch still tentative this is the end of its verification window (EXPLORE plus the first ladder round
        without a change or a good key): the launch is unverified. After a verified launch, a ladder round that ends on a
        screen that never moved is treated as a return to the menu (bounded by MAX_STATIC_RETURNS per game). A dense,
        spatially coherent game surface far from the menu baseline (a static maze, map or board) may suppress that fallback
        for at most MAX_COHERENT_SURFACE_EXEMPTIONS rounds per game; after that the original static-return route runs.
        Play resumed by a soft false-menu withdrawal (F33) is time-boxed by the same round: a whole ladder without effect
        while the withdrawn frame is still latched (or the play never verified) re-enters START_MENU, post-leave again.
        """
        if self._tentative is not None:
            self._unverified_launch()
            return
        reading = self._reading
        surface = reading is not None and reading.coherent_surface and reading.far_streak >= RETURN_CONFIRM_TICKS
        if self._withdrawn_play and (self._false_menu_withdrawn or not self._verified_launch):
            self._withdrawn_return_due = True
        elif self._verified_launch and self._last_thumb is not None and self._static_returns < MAX_STATIC_RETURNS:
            exempt = surface and self._coherent_surface_exemptions < MAX_COHERENT_SURFACE_EXEMPTIONS
            if exempt:
                self._coherent_surface_exemptions += 1
            else:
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
        self._next_is_edge = False
        if self._cooldown_left > 0 or self._idle_left > 0:
            return dict(SKIP)
        if self._post_leave_escape_only:
            if self._post_leave_escape_cooldown > 0:
                return dict(SKIP)
            if self._post_leave_escape_failures >= ESCAPE_STUCK_AFTER:
                # The sticky false menu ignores Escape: escalate to the generic edge/button spots, bounded like every
                # other blind-click burst. Never the centre click, never Space/Enter.
                if self._burst_clicks >= self._policy.max_clicks_per_burst:
                    self._start_cooldown()
                    return dict(SKIP)
                rx, ry = EDGE_CLICK_RATIOS[self._post_leave_click_index]
                self._post_leave_click_index = (self._post_leave_click_index + 1) % len(EDGE_CLICK_RATIOS)
                if self._post_leave_click_index == 0:
                    self._post_leave_escape_failures = 0  # a full rotation: give Escape another turn
                self._next_is_replay = False
                self._next_is_edge = True
                return click_at_ratio(rx, ry, self._width, self._height)
            self._next_is_replay = False
            return {"tool": "press_key", "key": BACK_KEY}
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

    def _enter_menu(
        self,
        adopt_page: bool = False,
        continuous: bool = False,
        cut_ticks: Any = (),
        strong_reentry: bool = False,
    ) -> None:
        """(Re-)enter START_MENU.

        `adopt_page`: the frame on screen is a verified new menu page (new reference, noise and envelope forgotten, a full
        idle observation phase). `continuous`: the frame just observed belongs to the menu the loop returns to (the game
        ended, a flicker reverted): it becomes the reference for the next attempt and the measured idle model is kept, so
        only a short pause is needed when that model is valid. Otherwise (a new game, a reload) continuity is broken and
        the menu is observed for the full idle phase before the first attempt.

        `strong_reentry`: an explicit harness hard reload (a dropped `relaunch`: the browser crashed and the harness
        relaunched it) may use the remembered launch action. Every other post-leave entry — including a dropped
        `reload` (the page left: the game reloaded itself, e.g. a death that restarts the run) — uses a back action
        instead of the first-boot launch cycle.
        """
        self._in_menu = True
        self.mode = Mode.START_MENU
        self._strong_reentry = bool(strong_reentry)
        self._post_leave_escape_failures = 0
        self._post_leave_click_index = 0
        self._post_leave_edge_clicks = 0
        self._false_menu_withdrawn = False
        self._withdrawn_play = False
        self._withdrawn_return_due = False
        self._post_leave_menu_cut = False
        if strong_reentry:
            self._post_leave_escape_cooldown = 0
        self._pending_launch = None
        self._pending_is_edge = False
        self._attempt_age = None
        self._replay_failures = 0
        self._baseline_pending = True
        self._tentative = None
        if self._audit is not None:
            self._audit_carry = (
                self._audit,
                (
                    self._now_s - self._audit_start_s,
                    self._audit_ticks,
                    self._audit_active,
                    self._audit_quiet_ticks,
                    self._audit_quiet_active,
                    self._audit_alive,
                    self._audit_fails,
                    self._audit_presses,
                    list(self._audit_tried),
                    self._now_s,
                    list(self._audit_quiet_log),
                    set(self._audit_self_cells),
                    list(self._audit_novel_log),
                    [dict(a) for a in self._audit_chain],
                ),
            )
        self._post_leave_escape_restore_verified = self._verified_launch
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
        self._has_left_start_menu = True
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
        if self._post_leave_escape_only and action.get("key") == BACK_KEY:
            self._resume_from_escape()
            return
        # F31: the post-leave launch ban arms on the first leave from START_MENU — tentative or verified — so a
        # reverted/unverified false-menu exit re-enters Escape-only instead of walking the launch plan again.
        self._has_left_start_menu = True
        self._clear_confirmation()
        self._pending_launch = None
        self._pending_is_edge = False
        self._attempt_age = None
        self._in_menu = False
        self._strong_reentry = False
        self._post_leave_escape_failures = 0
        self._post_leave_click_index = 0
        self._post_leave_edge_clicks = 0
        self._false_menu_withdrawn = False
        self._withdrawn_play = False
        self._withdrawn_return_due = False
        self._replay_failures = 0
        untried = [p for p in self._probes if p.label not in self._explore_judged]
        self._explore_plan = ExplorePlan(untried)
        game = self.memory.game
        self._audit_actions = {}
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

    def _resume_from_escape(self) -> None:
        """The post-leave Escape changed the surface: resume play without recording it as a launch.

        After a proven false-launch withdrawal the launch is no longer verified. Escape may advance that secondary page,
        but the change is not evidence that play resumed, so stay in START_MENU and retry Escape after the normal cooldown.
        """
        self._clear_confirmation()
        self._pending_launch = None
        self._pending_is_edge = False
        self._attempt_age = None
        self._post_leave_escape_failures = 0
        self._post_leave_click_index = 0
        self._post_leave_edge_clicks = 0
        if not self._post_leave_escape_restore_verified:
            self._in_menu = True
            self.mode = Mode.START_MENU
            self._strong_reentry = False
            self._idle_left = 0
            return
        self._resume_play()

    def _soft_withdraw_due(self) -> bool:
        """F33: the escalation sent every edge/button spot and each resolved without leaving START_MENU (nothing pending,
        nothing confirming): the menu classification itself is what failed. Never on a screen known to move by itself."""
        block_masked = (
            self._last_thumb is not None
            and self._tracker.activity_cells >= BLOCK_SHARE * len(self._last_thumb)
        )
        return (
            self._post_leave_escape_only
            and self._post_leave_edge_clicks >= len(EDGE_CLICK_RATIOS)
            and self._pending_launch is None
            and self._confirm_action is None
            and self._tentative is None
            and not self._unresponsive_page
            and self._tracker.cut_period is None
            and not self._post_leave_menu_cut
            and not block_masked
        )

    def _soft_withdraw_false_menu(self) -> None:
        """F33: withdraw the false-menu classification and resume explore/score play on the current screen.

        Soft: nothing is recorded as a launch (no `menu_exit_action`, no verification), no key or spot is condemned
        (`bad_keys` / `_failed_labels` untouched) and nothing is replayed. The launch state the menu entry interrupted is
        restored as `_resume_from_escape` restores it (verified or not). `_false_menu_withdrawn` keeps the same frame from
        flipping the loop straight back to START_MENU until the screen moves away from the menu baseline; `_withdrawn_play`
        time-boxes the play by one exhausted stuck-ladder round on that frame. A later menu entry is post-leave again and
        starts with Escape; the Space/Enter/centre LaunchPlan stays banned.
        """
        self._clear_confirmation()
        self._pending_launch = None
        self._pending_is_edge = False
        self._attempt_age = None
        self._post_leave_escape_failures = 0
        self._post_leave_click_index = 0
        self._post_leave_edge_clicks = 0
        self._idle_left = 0
        self._cooldown_left = 0
        self._burst_attempts = 0
        self._burst_clicks = 0
        self._stalled_s = 0.0
        self._resume_play()
        self._false_menu_withdrawn = True
        self._withdrawn_play = True

    def _resume_play(self) -> None:
        """Leave START_MENU for play without recording a launch, restoring the verification the menu entry interrupted."""
        self._in_menu = False
        self._verified_launch = self._post_leave_escape_restore_verified
        self._strong_reentry = False
        self._post_leave_escape_cooldown = 0
        self._tentative = None
        self._audit = None
        self._trial = None
        self._score = None
        untried = [p for p in self._probes if p.label not in self._explore_judged]
        self._explore_plan = ExplorePlan(untried)
        carry, self._audit_carry = self._audit_carry, None
        if carry is not None and self._verified_launch and self._now_s - carry[1][9] <= AUDIT_MAX_S:
            chain = [dict(action) for action in carry[1][13]]
            action = carry[0].action
            if action and all(self._label(earlier) != self._label(action) for earlier in chain):
                chain.append(dict(action))
            self._begin_audit(carry[0], carry[1][:13] + (chain,) + carry[1][14:])

    def _rescue_launch(self) -> None:
        """The loop is in START_MENU but the screen is far from the menu it verified and alive: the game is running (the
        launch was lost to a menu look-alike frame). Declare the launch again, tentatively, from the menu baseline."""
        self._tracker.reclaim_baseline()
        action = dict(self.memory.game.menu_exit_action or self._last_attempt or {})
        # F31 Bugbot High: after a never-verified / reverted leave, Escape-only re-entry snapshots
        # `_post_leave_escape_restore_verified` as False. Attributing rescue to BACK_KEY would re-enter
        # `_resume_from_escape` and stay in START_MENU forever. Rescue already saw far+alive gameplay, so
        # leave without the Escape attribution (empty action → ordinary tentative leave).
        if (
            action.get("key") == BACK_KEY
            and self._post_leave_escape_only
            and not self._post_leave_escape_restore_verified
        ):
            action = {}
        self._confirm_action = action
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
            carry, self._audit_carry = self._audit_carry, None
            fresh = carry is not None and self._now_s - carry[1][9] <= AUDIT_MAX_S
            self._begin_audit(tentative, carry[1] if fresh else None, replay=False)
            if fresh and carry[0].action:
                self._audit_chain.append(dict(carry[0].action))

    def _begin_audit(self, tentative: _Tentative, carried: tuple[Any, ...] | None = None, replay: bool = True) -> None:
        """A launch was just verified: it stays provisional until the screen is shown not to move by itself (see AUDIT_*).

        `carried`: the audit was interrupted by a return to the menu before it concluded and this is the replay of that launch:
        the evidence and the time already spent count, so a screen that happens to look like the menu every few seconds cannot
        keep restarting the audit. A launch of the same page that was verified anew (`replay` False, within AUDIT_MAX_S of the
        interruption) inherits the evidence (quiet statistics, failed rounds, presses) but starts its own clock: the screen that
        returned to the menu look is the same one, and a carousel whose period is longer than one audit would otherwise be
        audited from scratch again and again."""
        self._audit = tentative
        self._audit_start_s = self._now_s
        self._audit_launch_s = tentative.started_s
        self._audit_tried = []
        self._audit_ticks = self._audit_active = 0
        self._audit_quiet_ticks = self._audit_quiet_active = self._audit_alive = 0
        self._audit_was_active = False
        self._audit_attributed = False
        self._audit_settled = -1
        self._audit_checked = False
        self._audit_fails = 0
        self._audit_presses = 0
        self._audit_since_unreliable = 10**6
        self._audit_gap_left = 0
        self._audit_quiet_log = []
        self._audit_self_cells = set()
        self._audit_novel_log = []
        self._audit_chain = []
        self._audit_prev_thumb = None
        self._trial = None
        if carried is not None:
            elapsed, ticks, active, quiet_ticks, quiet_active, alive, fails, presses, tried, _, quiet_log, cells, novel, chain = carried
            if replay:
                self._audit_start_s = self._audit_launch_s = self._now_s - elapsed
            else:
                elapsed = 0.0
            self._audit_ticks, self._audit_active = ticks, active
            self._audit_quiet_ticks, self._audit_quiet_active, self._audit_alive = quiet_ticks, quiet_active, alive
            self._audit_fails, self._audit_presses = fails, presses
            self._audit_tried = list(tried)
            self._audit_quiet_log = list(quiet_log)
            self._audit_self_cells = set(cells)
            self._audit_novel_log = list(novel)
            self._audit_chain = [dict(a) for a in chain]
            self._audit_checked = self._audit_ticks >= AUDIT_MIN_TICKS and (elapsed >= AUDIT_TRIAL_S or not replay)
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

    def _audit_holding(self) -> bool:
        """The audit holds all input from AUDIT_TRIAL_S on (and between trial rounds) so that quiet ticks exist."""
        return (
            self._audit is not None
            and not self._in_menu
            and self._tentative is None
            and self._now_s - self._audit_launch_s >= AUDIT_TRIAL_S - AUDIT_HOLD_LEAD_S
            and self._audit_since_unreliable >= AUDIT_RELIABLE_TICKS
            and self._audit_settled < AUDIT_PAGE_STATIC_TICKS
        )

    def _audit_observe_tick(self, perception: Perception, cells: frozenset[int] | None) -> tuple[bool, bool]:
        """Count this tick; returns whether the screen is active and whether it moved on cells that never moved by themselves
        (`cells`: the cells that changed this tick, None without a pair of thumbnails). Ticks explained by an input are never
        self-motion; the cells of a quiet active tick join the screen's own cells, and whether such a tick brought a cell
        that was not among them yet is logged as novelty."""
        reading = self._reading
        active = perception.frame_changed or (reading is not None and reading.active)
        fresh = bool(active and cells and not cells <= self._audit_self_cells)
        self._audit_ticks += 1
        total = len(self._last_thumb) if self._last_thumb is not None else 0
        cut = bool(cells) and len(cells) > AUDIT_PAGE_CUT_SHARE * total
        if active:
            self._audit_active += 1
        attributed = self._since_busy <= AUDIT_ANSWER_TICKS or (active and self._audit_attributed)
        self._audit_attributed = active and attributed
        if not attributed:
            self._audit_quiet_ticks += 1
            self._audit_quiet_log.append(active)
            del self._audit_quiet_log[:-AUDIT_QUIET_LOG]
            self._audit_novel_log.append(fresh)
            del self._audit_novel_log[:-AUDIT_QUIET_LOG]
            if active:
                self._audit_quiet_active += 1
                if cells and len(cells) <= AUDIT_SELF_CELL_SHARE * total:
                    self._audit_self_cells |= cells
                if not self._audit_was_active:
                    self._audit_alive += 1
        if active and cut:
            # A secondary page may auto-advance whole slides forever. Start a quiet window only after a released/ambient
            # re-lock state; a cut in the middle of a current settle or after release must not restart it.
            if self._audit_settled < 0:
                self._audit_settled = 0
        elif active and not attributed:
            self._audit_settled = -1
        elif not active and self._audit_settled >= 0:
            self._audit_settled += 1
        self._audit_was_active = active
        return active, fresh

    def _audit_changed_cells(self, prev: list[float] | None) -> frozenset[int] | None:
        """The thumbnail cells that changed by more than the scene tracker's cell floor since the previous tick."""
        cur = self._last_thumb
        if prev is None or cur is None or len(prev) != len(cur):
            return None
        limit = CELL_FLOOR * MAX_LEVEL
        return frozenset(i for i, (a, b) in enumerate(zip(prev, cur)) if abs(a - b) > limit)

    def _audit_step(self, perception: Perception) -> None:
        """Per tick while a verified launch is provisional: count quiet ticks, run a control round, or withdraw the launch."""
        if self._audit is None:
            return
        prev, self._audit_prev_thumb = self._audit_prev_thumb, self._last_thumb
        if self._in_menu or self._tentative is not None:
            return
        active = fresh = False
        cells = None
        if perception.reliable:
            self._audit_since_unreliable += 1
            cells = self._audit_changed_cells(prev)
            active, fresh = self._audit_observe_tick(perception, cells)
        else:
            self._audit_since_unreliable = 0
        elapsed = self._now_s - self._audit_start_s
        if elapsed >= AUDIT_MAX_S:
            self._audit_clear(proven=False)
            return
        if self._trial is not None:
            self._trial.observe(active, perception.reliable and (cells is not None or not self._trial.footprint), fresh)
            if self._trial.done:
                self._finish_round()
            return
        if self._audit_gap_left > 0:
            self._audit_gap_left -= 1
        if self._now_s - self._audit_launch_s < AUDIT_TRIAL_S:
            return
        if not self._audit_checked and self._audit_ticks >= AUDIT_MIN_TICKS:
            self._audit_checked = True
            if self._audit_active > AUDIT_NEAR_CONSTANT_SHARE * self._audit_ticks:
                self._audit_clear(proven=False)
                return
        quiet = self._audit_quiet_ticks
        if quiet >= AUDIT_MIN_QUIET_TICKS and self._audit_quiet_active > AUDIT_CONSTANT_SHARE * quiet:
            self._audit_clear(proven=False)
            return
        if self._audit_checked and self._audit_judgeable():
            if self._audit_fresh_gap():
                self._start_round()
        elif elapsed >= AUDIT_WINDOW_S or (self._audit_alive == 0 and quiet >= AUDIT_STATIC_TICKS):
            self._audit_clear(proven=False)

    def _audit_fresh_gap(self) -> bool:
        """The first round may start at once; a later one only after a quiet gap longer than any answer window, so that
        nothing it sees belongs to the presses of the round before."""
        return self._audit_gap_left <= 0

    def _audit_judgeable(self) -> bool:
        """A press can only be told from the screen's own motion when quiet ticks show it moving by itself in separate events,
        and on some of those ticks, not on nearly all of them."""
        quiet = self._audit_quiet_ticks
        return (
            quiet >= AUDIT_SHARE_TICKS
            and self._audit_alive >= AUDIT_BURSTS
            and 0 < self._audit_quiet_active <= AUDIT_CONSTANT_SHARE * quiet
        )

    def _audit_probes(self) -> list[Probe]:
        """The controls the audit may press, best first (see AUDIT_*): none of Enter/Return/Escape, no click at the launch."""
        tentative = self._audit
        launch = self._label(tentative.action) if tentative is not None and tentative.action else ""
        actions: dict[str, Action] = dict(self._audit_actions)
        for probe in self._probes:
            actions.setdefault(probe.label, dict(probe.action))
        if launch.startswith("click@"):
            actions.pop(launch, None)
        bad = self.memory.game.bad_keys
        order = {p.label: i for i, p in enumerate(self._probes)}
        usable = [
            label
            for label, action in actions.items()
            if label.lower() not in AUDIT_FORBIDDEN_KEYS
            and str(action.get("key", "")).lower() not in AUDIT_FORBIDDEN_KEYS
            and action.get("tool") in ("press_key", "click")
        ]
        usable.sort(key=lambda label: (label not in self._audit_actions or label in bad, order.get(label, len(order)), label))
        return [Probe(label, dict(actions[label])) for label in usable[:AUDIT_MAX_LABELS]]

    def _start_round(self) -> None:
        probes = self._audit_probes()
        quiet = self._audit_quiet_ticks
        share = self._audit_quiet_active / quiet
        null = max(1.0 - (1.0 - share) ** 3, self._audit_window_share())
        trial = None
        if null > AUDIT_BUSY_NULL and self._audit_self_cells and self._audit_prev_thumb is not None:
            recent = self._audit_novel_log[-AUDIT_NOVEL_TICKS:]
            novel_share = sum(recent) / max(1, len(recent))
            novel_null = max(1.0 - (1.0 - novel_share) ** 3, self._audit_window_share(recent))
            trial = self._make_round(probes, novel_null, True)
        if trial is None:
            trial = self._make_round(probes, null, False)
        if not probes or trial is None or self._audit_presses + trial.followups + 1 > AUDIT_MAX_PRESSES:
            self._audit_clear(proven=False)
            return
        self._trial = trial

    def _make_round(self, probes: list[Probe], null: float, footprint: bool) -> ControlRound | None:
        """A round for this null probability, or None when n presses cannot prove anything against it."""
        busy = null > AUDIT_BUSY_NULL
        followups = AUDIT_FOLLOWUPS
        if busy:
            room = int(math.ceil((PASS_MARGIN + 1.0) / max(1.0 - null, 1e-6)))
            followups = min(AUDIT_FOLLOWUPS_MAX, max(AUDIT_FOLLOWUPS_BUSY, room))
        if not probes:
            return None
        shift = self._audit_fails % len(probes)
        trial = ControlRound(
            probes[shift:] + probes[:shift],
            followups=followups,
            max_delay=AUDIT_TRIAL_DELAY_TICKS,
            pass_hits=AUDIT_ROUND_PASS_BUSY if busy else AUDIT_ROUND_PASS,
            spacing_jitter=AUDIT_SPACING_JITTER,
            null_hit_prob=null,
            event_rate=self._audit_alive / self._audit_quiet_ticks,
            footprint=footprint,
        )
        return trial if trial.can_pass else None

    def _audit_window_share(self, log: list[bool] | None = None) -> float:
        """The measured share of quiet-tick windows (3 ticks wide, like a press's answer window) that show activity: a screen
        whose activity is periodic fills more windows than independent ticks of the same share would."""
        log = self._audit_quiet_log if log is None else log
        windows = len(log) - 2
        if windows <= 0:
            return 0.0
        return sum(1 for i in range(1, len(log) - 1) if log[i - 1] or log[i] or log[i + 1]) / windows

    def _finish_round(self) -> None:
        trial, self._trial = self._trial, None
        if trial is None:
            return
        if trial.verdict == PASS:
            self._audit_clear(proven=True)
        elif trial.verdict != FAIL:
            self._audit_clear(proven=False)
        else:
            self._audit_fails += 1
            self._audit_gap_left = AUDIT_FRESH_QUIET_TICKS
            if self._audit_fails >= AUDIT_FAILED_ROUNDS:
                if self._audit_judgeable():
                    self._withdraw_launch()
                else:
                    self._audit_clear(proven=False)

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
        for earlier in self._audit_chain:
            name = self._label(earlier)
            game.bad_keys.add(name)
            self._failed_labels.add(name)
            if game.menu_exit_action is not None and self._label(game.menu_exit_action) == name:
                game.menu_exit_action = None
        self._unresponsive_page = True
        self._rescue_blocked = True
        self._fail_attempt(False)
        self.memory.on_death_or_reload()
        self._verified_launch = False
        self._enter_menu(adopt_page=True)

    def _trial_action(self) -> Action:
        trial = self._trial
        probe = trial.peek() if trial is not None else None
        if probe is None:
            return dict(SKIP)
        self._trial_wanted = probe
        return dict(probe.action)

    def _commit_trial(self, action: Action) -> None:
        wanted, self._trial_wanted = self._trial_wanted, None
        trial = self._trial
        if wanted is None or trial is None:
            return
        if action.get("tool") != wanted.action.get("tool"):
            trial.drop()
            return
        trial.commit()
        self._audit_presses += 1
        if wanted.label not in self._audit_tried:
            self._audit_tried.append(wanted.label)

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
            if self._pending_is_edge and self._post_leave_edge_clicks > 0:
                self._post_leave_edge_clicks -= 1
            if not was_replay and self._launch_plan is not None and self._in_menu and self._confirm_action is None:
                self._launch_plan.advance()
            self._pending_launch = None
            self._pending_is_edge = False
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
            if self._post_leave_escape_only and (pending or self._last_attempt or {}).get("key") == BACK_KEY:
                # F32: a failed Escape in the post-leave Escape-only state counts towards the sticky-menu escalation.
                self._post_leave_escape_failures += 1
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
        parsed_elapsed = _elapsed_s(obs)
        if parsed_elapsed is not None:
            elapsed = parsed_elapsed
        elif self._last_elapsed is not None:
            # Unusable mid-episode clocks keep the previous episode time. Inventing 0.0 here used to rewrite
            # `_last_elapsed` and then hide a real restart at 0 / inflate stall timers (F29 Bugbot).
            elapsed = self._last_elapsed
        else:
            # First observation: absent/None still starts at 0. Present-but-unparseable values fail closed
            # (raise → Agent.step returns skip) so garbage obs cannot start a launch cycle.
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
            self._has_left_start_menu = False
            self._post_leave_escape_cooldown = 0
            self._post_leave_escape_restore_verified = False
            self._static_returns = 0
            self._coherent_surface_exemptions = 0
            self._enter_menu()
            self._game_started_s = elapsed
            self._stalled_s = 0.0
            self._explored_s = 0.0
        elif self.is_reload(obs):
            self.memory.on_death_or_reload()
            hard = self.is_hard_reload(obs)
            # Soft page-left reload while already post-leave in START_MENU must not call `_enter_menu` again:
            # that path would snapshot `_post_leave_escape_restore_verified` from the already-cleared
            # `_verified_launch` and trap `_resume_from_escape` in Escape-only forever (F28 Bugbot).
            # First-boot soft reloads (gate not left yet) still re-enter so confirmation / idle reset.
            if hard or not self._in_menu or not self._has_left_start_menu:
                self._enter_menu(strong_reentry=hard)

        self._now_s = elapsed
        self._since_input += 1
        self._since_busy = 0 if float(_get(obs, "program_left_s", 0.0) or 0.0) > 0.0 else self._since_busy + 1
        if self._attempt_age is not None:
            self._attempt_age += 1
        if self._in_menu and self._cooldown_left > 0:
            self._cooldown_left -= 1
        if self._post_leave_escape_cooldown > 0:
            self._post_leave_escape_cooldown -= 1

        perception = self.perceive(obs)
        if perception.returned_to_menu and not self._in_menu:
            self.memory.on_death_or_reload()
            self._enter_menu(continuous=True)
            perception.scene_changed = True
        self._update_menu_state(perception, refused)
        reading = self._reading
        if self._post_leave_escape_only and reading is not None and (reading.cut or reading.cut_start):
            self._post_leave_menu_cut = True  # F33: this menu episode cut (a block or the whole screen): not a sticky page
        if self._soft_withdraw_due():
            self._soft_withdraw_false_menu()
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
        if self._withdrawn_return_due:
            # F33: the withdrawn frame answered no control for a whole ladder round: it is a menu again (post-leave).
            self._withdrawn_return_due = False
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
            self._since_busy = 0
            self._last_input_labels = self._input_labels(action)
        if self.mode == Mode.START_MENU and action.get("tool") != "skip":
            is_edge = bool(self._next_is_edge and self._post_leave_escape_only and action.get("tool") == "click")
            self._pending_launch = dict(action)
            self._pending_is_replay = self._next_is_replay
            self._pending_is_edge = is_edge
            self._last_attempt = dict(action)
            self._last_attempt_replay = self._next_is_replay
            self._attempt_age = 0
            self._tracker.mark_attempt()
            self._burst_attempts += 1
            if action.get("tool") == "click":
                self._burst_clicks += 1
                if is_edge:
                    self._post_leave_edge_clicks += 1  # F33: an escalation spot actually went out
            if self._post_leave_escape_only and action.get("key") == BACK_KEY:
                self._post_leave_escape_cooldown = POST_LEAVE_ESCAPE_COOLDOWN_TICKS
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

        if parsed_elapsed is not None or self._last_elapsed is None:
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
