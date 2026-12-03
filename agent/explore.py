"""Pure helpers for the EXPLORE and STUCK modes (docs/play-loop-design.md, stage 3). No I/O, no game knowledge.

EXPLORE learns which controls matter: during the first ~2.4 s of a fresh game body the loop short-presses the core
control keys named in the description, interleaved with empty control beats (`skip`). STUCK breaks inertia when the
screen stops changing: one alternative action per tick, direction keys first, other keys next, generic edge clicks last.

Probe naming (what ends up in `memory.game.good_keys` / `bad_keys`):

* keys are `press_key` actions with a `key` field, named like launch.py does for `Space` / `Enter`: `Space`, `Enter`,
  `ArrowUp`, `ArrowDown`, `ArrowLeft`, `ArrowRight`; WASD letters are lowercase `w`, `a`, `s`, `d`;
* clicks are `click` actions at viewport ratios, labelled `click@<rx>,<ry>`, e.g. `click@0.50,0.50`.

Attribution has one-tick latency like START_MENU: the frame difference seen on tick N+1 belongs to the action emitted on
tick N. Only an action that was actually emitted after the skip rule and schema validation is attributed; the
orchestration lives in agent/play_loop.py, the schedule and judging rules live here so they stay unit-testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from .actions import SKIP, Action
from .launch import DEFAULT_HEIGHT, DEFAULT_WIDTH, _dimension, click_at_ratio
from .perception import FRAME_CHANGE_THRESHOLD

ARROW_KEYS = ("ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight")
WASD_KEYS = ("w", "a", "s", "d")
DIRECTION_KEYS = ARROW_KEYS + WASD_KEYS

# Explore window budget: modes.EXPLORE_WINDOW_S = 2.5 s at ~0.2 s per tick is 12 ticks.
# One settle beat + one baseline beat + MAX_PROBES x (probe + beat) = 2 + 2 * 5 = 12 ticks = 2.4 s <= 2.5 s.
MAX_PROBES = 5
SETTLE_BEATS = 1
# Probe click ratios (x, y): the viewport centre. The same ratio idea as launch.CLICK_RATIOS, no per-game constants.
PROBE_CLICK_RATIOS: tuple[tuple[float, float], ...] = ((0.5, 0.5),)
# STUCK stage 3: generic edge/button spots as viewport ratios: bottom, right, left, top centre.
EDGE_CLICK_RATIOS: tuple[tuple[float, float], ...] = ((0.5, 0.9), (0.9, 0.5), (0.1, 0.5), (0.5, 0.1))

# A probe only counts as GOOD when it exceeds the idle-noise estimate by this margin (half the change tolerance).
NOISE_MARGIN = FRAME_CHANGE_THRESHOLD / 2

# Keep the last few stuck summaries only: game memory must not grow without bound.
MAX_DEATH_CAUSES = 5

SETTLE = "settle"
BEAT = "beat"
PROBE = "probe"


@dataclass
class Probe:
    """One thing to try: a stable memory label plus the action that tries it."""

    label: str
    action: Action


def key_probe(key: str) -> Probe:
    return Probe(key, {"tool": "press_key", "key": key})


def click_label(rx: float, ry: float) -> str:
    return f"click@{rx:.2f},{ry:.2f}"


def click_probe(rx: float, ry: float, width: int, height: int) -> Probe:
    return Probe(click_label(rx, ry), click_at_ratio(rx, ry, width, height))


# --- parsing control cues -------------------------------------------------------------------------------------------

_ARROW_GROUP = re.compile(r"\barrow\s*keys?\b|\barrows\b|\bcursor\s*keys?\b|\bd-?pad\b", re.IGNORECASE)
_WASD = re.compile(r"\bwasd\b|\bw\s*[/,]\s*a\s*[/,]\s*s\s*[/,]\s*d\b", re.IGNORECASE)
_DIRECTION_WORD = re.compile(r"\b(up|down|left|right)\b|([\u2191\u2193\u2190\u2192])", re.IGNORECASE)
_SPACE = re.compile(r"\bspace(?:\s*bar)?\b", re.IGNORECASE)
_ENTER = re.compile(r"\benter\b", re.IGNORECASE)
_CLICK = re.compile(r"\bclick(?:ing)?\b|\btap\b|\bmouse\b|\btouch\b", re.IGNORECASE)

_WORD_TO_KEY = {
    "up": "ArrowUp",
    "down": "ArrowDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
    "\u2191": "ArrowUp",
    "\u2193": "ArrowDown",
    "\u2190": "ArrowLeft",
    "\u2192": "ArrowRight",
}
# "left click", "pick up", "lives left", ... are not direction cues.
_NOT_DIRECTION_AFTER = re.compile(r"\s*-?\s*(?:click|mouse|button)", re.IGNORECASE)
_NOT_DIRECTION_BEFORE = {
    "up": re.compile(
        r"(?:pick|power|set|level|line|speed|give|wake|keep|catch|show|stand|use|look|clean|build|warm|charge|fill)\s*-?\s*$",
        re.IGNORECASE,
    ),
    "left": re.compile(
        r"(?:lives|life|time|seconds|moves|ammo|shots|health|hp|energy|blocks|tiles|items|enemies|bullets)\s+$",
        re.IGNORECASE,
    ),
}
_NOT_DIRECTION_AFTER_WORD = {"right": re.compile(r"\s+(?:now|away)\b", re.IGNORECASE)}


def _is_direction_cue(word: str, text: str, start: int, end: int) -> bool:
    if _NOT_DIRECTION_AFTER.match(text, end):
        return False
    before = _NOT_DIRECTION_BEFORE.get(word)
    if before is not None and before.search(text[max(0, start - 16) : start]):
        return False
    after = _NOT_DIRECTION_AFTER_WORD.get(word)
    return not (after is not None and after.match(text, end))


def _cue_hits(text: str, width: int, height: int) -> list[tuple[int, list[Probe]]]:
    hits: list[tuple[int, list[Probe]]] = []
    for match in _ARROW_GROUP.finditer(text):
        hits.append((match.start(), [key_probe(k) for k in ARROW_KEYS]))
    for match in _WASD.finditer(text):
        hits.append((match.start(), [key_probe(k) for k in WASD_KEYS]))
    for match in _DIRECTION_WORD.finditer(text):
        raw = (match.group(1) or match.group(2)).lower()
        if _is_direction_cue(raw, text, match.start(), match.end()):
            hits.append((match.start(), [key_probe(_WORD_TO_KEY[raw])]))
    for pattern, key in ((_SPACE, "Space"), (_ENTER, "Enter")):
        for match in pattern.finditer(text):
            hits.append((match.start(), [key_probe(key)]))
    for match in _CLICK.finditer(text):
        hits.append((match.start(), [click_probe(rx, ry, width, height) for rx, ry in PROBE_CLICK_RATIOS]))
    return sorted(hits, key=lambda hit: hit[0])


def default_probes(width: int, height: int) -> list[Probe]:
    """Generic order when the text names no control at all: arrows, Space, click."""
    probes = [key_probe(k) for k in ARROW_KEYS]
    probes.append(key_probe("Space"))
    probes.extend(click_probe(rx, ry, width, height) for rx, ry in PROBE_CLICK_RATIOS)
    return probes


def parse_control_probe_items(info: Mapping[str, Any]) -> list[Probe]:
    """Ordered, de-duplicated probes (memory label + action) derived only from info["controls"], then description.

    Cues found in the text come first, in order of appearance (all of controls before any of description). When the text
    has no cue at all the generic default order applies (arrows, Space, click).
    """
    width = _dimension(info, "width", DEFAULT_WIDTH)
    height = _dimension(info, "height", DEFAULT_HEIGHT)
    probes: list[Probe] = []
    seen: set[str] = set()
    for field_name in ("controls", "description"):
        text = str(info.get(field_name, "") or "")
        for _, group in _cue_hits(text, width, height):
            for probe in group:
                if probe.label not in seen:
                    seen.add(probe.label)
                    probes.append(probe)
    return probes or default_probes(width, height)


def parse_control_probes(info: Mapping[str, Any]) -> list[Action]:
    """The probe actions of `parse_control_probe_items`: `press_key` with a `key`, or a viewport-ratio `click`."""
    return [dict(probe.action) for probe in parse_control_probe_items(info)]


# --- EXPLORE --------------------------------------------------------------------------------------------------------


class Verdict(str, Enum):
    GOOD = "good"
    BAD = "bad"
    INCONCLUSIVE = "inconclusive"


def judge_probe(difference: float, noise: float) -> Verdict:
    """Judge one probe from its observed frame difference and the idle-noise estimate (max control-beat difference).

    * noise >= FRAME_CHANGE_THRESHOLD -> INCONCLUSIVE: the screen animates by itself, the probe cannot be separated.
    * difference >= FRAME_CHANGE_THRESHOLD and difference > noise + NOISE_MARGIN -> GOOD (the key does something).
    * difference < FRAME_CHANGE_THRESHOLD while the noise is also below it -> BAD (no effect).
    * anything in between (a change that does not clearly beat the noise) -> INCONCLUSIVE.

    For frames that cannot be decoded differences are only 0.0 or 1.0 and the same rule works: 1.0 vs 0.0 is GOOD, 0.0 vs 0.0 is BAD,
    a noisy control beat of 1.0 makes everything INCONCLUSIVE.
    """
    if noise >= FRAME_CHANGE_THRESHOLD:
        return Verdict.INCONCLUSIVE
    if difference >= FRAME_CHANGE_THRESHOLD:
        return Verdict.GOOD if difference > noise + NOISE_MARGIN else Verdict.INCONCLUSIVE
    return Verdict.BAD


@dataclass
class PlanStep:
    kind: str
    probe: Probe | None = None

    @property
    def action(self) -> Action:
        return dict(self.probe.action) if self.probe is not None else dict(SKIP)


@dataclass
class ProbeResult:
    probe: Probe
    difference: float
    noise: float
    verdict: Verdict


class ExplorePlan:
    """Schedule: settle beat(s), a baseline control beat, then probe, control beat, probe, control beat, ...

    * The settle beat lets the scene transition of the menu exit die down; its difference is ignored.
    * Control beats (`skip`) estimate idle noise/animation: `noise` is the largest control-beat difference seen so far
      (0.0 until the first one). A beat that directly follows a GOOD probe is "afterglow" (the object may still be
      moving because of the key) and is not counted as noise.
    * At most MAX_PROBES probes are scheduled (see the tick budget at the top of this module).

    Protocol per tick: `observe(difference)` first (judges what was committed on the previous tick), then `peek()` for the
    wanted step, then after the action went through the skip rule and schema validation either `commit(step)` (it was
    emitted) or `drop()` (a probe's tool is missing from the schema: not judged, not retried) or nothing (blocked by the
    skip rule: the plan simply waits and the same step is wanted again later).
    """

    def __init__(self, probes: list[Probe], max_probes: int = MAX_PROBES) -> None:
        self.probes = list(probes)[:max_probes]
        steps = [PlanStep(SETTLE) for _ in range(SETTLE_BEATS)] + [PlanStep(BEAT)]
        for probe in self.probes:
            steps.append(PlanStep(PROBE, probe))
            steps.append(PlanStep(BEAT))
        self._steps = steps
        self._index = 0
        self._pending: PlanStep | None = None
        self._afterglow = False
        self.beat_differences: list[float] = []
        self.noise = 0.0
        self.results: dict[str, ProbeResult] = {}
        self.dropped: list[str] = []

    def peek(self) -> PlanStep | None:
        return self._steps[self._index] if self._index < len(self._steps) else None

    def commit(self, step: PlanStep) -> None:
        self._pending = step
        self._index += 1

    def drop(self) -> None:
        step = self.peek()
        if step is None or step.probe is None:
            return
        self.dropped.append(step.probe.label)
        self._index += 1
        following = self.peek()
        if following is not None and following.kind == BEAT:
            self._index += 1

    def discard_pending(self) -> None:
        """The harness refused the step committed on the previous tick: it is neither judged nor retried."""
        step, self._pending = self._pending, None
        if step is not None and step.probe is not None:
            self.dropped.append(step.probe.label)

    def observe(self, difference: float, reliable: bool = True) -> ProbeResult | None:
        """Judge what was committed on the previous tick. An unreliable difference (byte equality instead of a pixel
        measure, see perception.compare_frames) is never noise and never a verdict: probes come out INCONCLUSIVE."""
        step, self._pending = self._pending, None
        if step is None:
            return None
        if step.kind == BEAT:
            if not reliable:
                self._afterglow = False
                return None
            if self._afterglow:
                self._afterglow = False
            else:
                self.beat_differences.append(difference)
                self.noise = max(self.noise, difference)
            return None
        if step.kind != PROBE or step.probe is None:
            return None
        verdict = judge_probe(difference, self.noise) if reliable else Verdict.INCONCLUSIVE
        result = ProbeResult(step.probe, difference, self.noise, verdict)
        self.results[step.probe.label] = result
        self._afterglow = result.verdict is Verdict.GOOD
        return result

    @property
    def done(self) -> bool:
        return self.peek() is None and self._pending is None


# --- STUCK ----------------------------------------------------------------------------------------------------------


def _ranked(probes: list[Probe], good: set[str], bad: set[str]) -> list[Probe]:
    """Learned-good first, unknown next, learned-bad last (never repeat a bad key first); stable within a rank."""
    return sorted(probes, key=lambda p: 0 if p.label in good else 2 if p.label in bad else 1)


def build_stuck_attempts(
    probes: list[Probe], good: set[str], bad: set[str], width: int, height: int
) -> list[Probe]:
    """Ordered alternatives for one stall: (1) direction keys, (2) the other control probes, (3) edge clicks.

    Stage 1 is every direction key named in the controls plus the four arrows; stage 2 is the remaining control probes
    (Space, Enter, clicks, ...); stage 3 are generic viewport-ratio edge clicks. Inside a stage the learned good keys come
    first and the learned bad keys last. Labels never repeat.
    """
    direction = [p for p in probes if p.label in DIRECTION_KEYS]
    direction += [key_probe(k) for k in ARROW_KEYS if k not in {p.label for p in direction}]
    others = [p for p in probes if p.label not in DIRECTION_KEYS]
    edges = [click_probe(rx, ry, width, height) for rx, ry in EDGE_CLICK_RATIOS]
    ordered: list[Probe] = []
    seen: set[str] = set()
    for stage in (direction, others, edges):
        for probe in _ranked(stage, good, bad):
            if probe.label not in seen:
                seen.add(probe.label)
                ordered.append(probe)
    return ordered


class StuckLadder:
    """One attempt per tick through an ordered list of alternatives; the next frame's difference decides success.

    Same protocol as ExplorePlan: `observe(difference)` first, `peek()`, then `commit(probe)` once the action was truly
    emitted or `drop()` when its tool is missing from the schema. A tick blocked by the skip rule changes nothing.
    """

    def __init__(self, attempts: list[Probe]) -> None:
        self.attempts = list(attempts)
        self._index = 0
        self._pending: Probe | None = None
        self.tried: list[str] = []

    def peek(self) -> Probe | None:
        return self.attempts[self._index] if self._index < len(self.attempts) else None

    def commit(self, probe: Probe) -> None:
        self._pending = probe
        self._index += 1
        self.tried.append(probe.label)

    def drop(self) -> None:
        if self._index < len(self.attempts):
            self._index += 1

    def discard_pending(self) -> None:
        """The harness refused the attempt committed on the previous tick: not judged, not counted as tried."""
        probe, self._pending = self._pending, None
        if probe is not None and probe.label in self.tried:
            self.tried.reverse()
            self.tried.remove(probe.label)
            self.tried.reverse()

    def observe(self, difference: float, reliable: bool = True) -> tuple[Probe, bool] | None:
        """(attempt, worked) for the attempt committed on the previous tick, or None when nothing was pending.

        An unreliable difference never counts as "worked"."""
        probe, self._pending = self._pending, None
        if probe is None:
            return None
        return probe, reliable and difference >= FRAME_CHANGE_THRESHOLD

    @property
    def exhausted(self) -> bool:
        return self.peek() is None and self._pending is None
