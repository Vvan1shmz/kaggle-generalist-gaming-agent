"""SCORE mode, minimal and generic: replay what exploration learned works, as short `sequence` programs.

No game knowledge: the only inputs are the verified `good_keys` / `bad_keys` of the game memory and the parsed control
probes (`explore.parse_control_probe_items`). A program is a timed sequence of "complete held sets" (kit semantics):

* exploit: hold one good key, then a different good key (rotating through the pool), then a final release step
  `{"keys": [], "duration_ms": ...}`. Total 0.55 - 0.8 s, inside the design's 0.5 - 1.5 s combo range and far below the
  kit's 200-step / 8-key / 10 s limits. A good click label becomes a press-and-release step at its viewport ratio.
* explore/exploit rhythm: every `PROBE_EVERY`-th program (the 5th) is a short tap (0.4 s) of a control that is not yet
  known good or bad: untried controls first, then neutral ones (tried, inconclusive) in rotation. Its effect is judged
  over the next `PROBE_JUDGE_TICKS` ticks against the largest consecutive difference seen recently (`judge_probe`); an
  unreliable difference (byte equality) is never a verdict. A GOOD control joins the exploit pool, a BAD one is excluded.
* no good key known (no thumbnails, a screen that never settles, inconclusive probes): rotate through the parsed controls,
  not known bad, one short tap (0.4 s) every `FALLBACK_PERIOD_TICKS` ticks (slow on purpose: blind input is cheap to
  start and expensive to stop). When every parsed control has been judged bad, the same rotation runs over all of them.

The skip rule is applied by the caller before `next_action` is reached (program_left_s > 0.25 means skip).
"""

from __future__ import annotations

import re
from collections import deque
from typing import Any

from .actions import Action
from .explore import Probe, ProbeResult, judge_probe, Verdict

PROBE_EVERY = 5
PROBE_JUDGE_TICKS = 3
FALLBACK_PERIOD_TICKS = 4
NOISE_HISTORY_TICKS = 8

HOLD_MS = 400
SECOND_HOLD_MS = 300
SOLO_HOLD_MS = 500
RELEASE_MS = 100
SOLO_RELEASE_MS = 150
TAP_MS = 250
TAP_RELEASE_MS = 150
CLICK_MS = 100

EXCLUDED_LABELS = frozenset({"Escape"})
_CLICK_LABEL = re.compile(r"^click@([0-9.]+),([0-9.]+)$")


def _release(ms: int) -> dict[str, Any]:
    return {"keys": [], "duration_ms": ms}


def _segment(label: str, ms: int, width: int, height: int) -> list[dict[str, Any]]:
    """The steps that press `label` for about `ms` (a key is held, a click is pressed and released)."""
    match = _CLICK_LABEL.match(label)
    if match:
        x = max(0, min(width - 1, int(round(float(match.group(1)) * (width - 1)))))
        y = max(0, min(height - 1, int(round(float(match.group(2)) * (height - 1)))))
        steps: list[dict[str, Any]] = [{"buttons": ["left"], "x": x, "y": y, "duration_ms": CLICK_MS}]
        if ms > CLICK_MS:
            steps.append(_release(ms - CLICK_MS))
        return steps
    return [{"keys": [label], "duration_ms": ms}]


def _usable(label: str) -> bool:
    return label not in EXCLUDED_LABELS and bool(label) and len(label) <= 32


class ScorePolicy:
    """Chooses the next SCORE program. One instance per game; `reset` on a new game."""

    def __init__(self, probes: list[Probe], width: int, height: int) -> None:
        self.probes = list(probes)
        self.width, self.height = width, height
        self.tried: set[str] = set()
        self.programs = 0
        self._rotation = 0
        self._neutral_rotation = 0
        self._fallback_rotation = 0
        self._since_emit = FALLBACK_PERIOD_TICKS
        self._pending: tuple[Probe, int, float, bool] | None = None
        self._noise: deque[float] = deque(maxlen=NOISE_HISTORY_TICKS)

    # --- bookkeeping ----------------------------------------------------------------------------------------------

    def commit(self, probe: Probe | None) -> None:
        """A program really went out (after the skip rule and schema validation); `probe` is set for a control probe."""
        self.programs += 1
        self._since_emit = 0
        if probe is not None:
            self.tried.add(probe.label)
            self._pending = (probe, PROBE_JUDGE_TICKS, 0.0, True)

    def observe(self, difference: float, reliable: bool = True) -> ProbeResult | None:
        """This tick's frame difference: feeds the noise history and judges a probe whose window just ended."""
        self._since_emit += 1
        if self._pending is None:
            if reliable:
                self._noise.append(difference)
            return None
        probe, left, peak, all_reliable = self._pending
        peak = max(peak, difference if reliable else 0.0)
        all_reliable = all_reliable and reliable
        left -= 1
        if left > 0:
            self._pending = (probe, left, peak, all_reliable)
            return None
        self._pending = None
        noise = max(self._noise) if self._noise else 0.0
        verdict = judge_probe(peak, noise) if all_reliable else Verdict.INCONCLUSIVE
        return ProbeResult(probe, peak, noise, verdict)

    # --- choosing -------------------------------------------------------------------------------------------------

    def _pool(self, good: set[str]) -> list[str]:
        order = {p.label: i for i, p in enumerate(self.probes)}
        usable = [label for label in good if _usable(label)]
        return sorted(usable, key=lambda label: (order.get(label, len(order)), label))

    def _candidate_probe(self, good: set[str], bad: set[str]) -> Probe | None:
        known = good | bad
        untried = [p for p in self.probes if p.label not in known and p.label not in self.tried and _usable(p.label)]
        if untried:
            return untried[0]
        neutral = [p for p in self.probes if p.label not in known and _usable(p.label)]
        if not neutral:
            return None
        self._neutral_rotation += 1
        return neutral[(self._neutral_rotation - 1) % len(neutral)]

    def next_action(
        self, good: set[str], bad: set[str], blind_ok: bool = True
    ) -> tuple[Action | None, Probe | None]:
        """(program, probe): the next program, or (None, None) to wait. `probe` is set when the program tries a control."""
        pool = self._pool(good)
        if not pool:
            return self._fallback(bad, blind_ok)
        if (self.programs + 1) % PROBE_EVERY == 0:
            probe = self._candidate_probe(good, bad)
            if probe is not None:
                steps = _segment(probe.label, TAP_MS, self.width, self.height) + [_release(TAP_RELEASE_MS)]
                return {"tool": "sequence", "steps": steps}, probe
        first = pool[self._rotation % len(pool)]
        second = pool[(self._rotation + 1) % len(pool)] if len(pool) > 1 else None
        self._rotation += 1
        if second is None or second == first:
            steps = _segment(first, SOLO_HOLD_MS, self.width, self.height) + [_release(SOLO_RELEASE_MS)]
        else:
            steps = (
                _segment(first, HOLD_MS, self.width, self.height)
                + _segment(second, SECOND_HOLD_MS, self.width, self.height)
                + [_release(RELEASE_MS)]
            )
        return {"tool": "sequence", "steps": steps}, None

    def _fallback(self, bad: set[str], blind_ok: bool = True) -> tuple[Action | None, Probe | None]:
        usable = [p for p in self.probes if p.label not in bad and _usable(p.label)]
        if not usable and blind_ok:
            # Every control was judged bad: a verdict can be wrong (noise, a late effect) and sending nothing never scores.
            # Only once the launch is verified: while it is not, more input only adds chance coincidences to the verdict.
            usable = [p for p in self.probes if _usable(p.label)]
        if not usable or self._since_emit < FALLBACK_PERIOD_TICKS:
            return None, None
        probe = usable[self._fallback_rotation % len(usable)]
        self._fallback_rotation += 1
        steps = _segment(probe.label, TAP_MS, self.width, self.height) + [_release(TAP_RELEASE_MS)]
        return {"tool": "sequence", "steps": steps}, probe
