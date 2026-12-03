"""Pure helper of the control audit (agent/play_loop.py, AUDIT_* constants): one round of control presses.

A verified launch stays provisional until a control has answered. The round measures the screen's response time to a first
("lead") press, presses again FOLLOWUPS times at spacings that are a little different each time (so a screen that changes
with its own period cannot line up with the presses), and counts how many of the follow-up presses were followed by screen
activity at the measured delay (+-1 tick). Nothing here knows a game: the loop feeds one observation per tick and asks which
press, if any, is due.

Protocol per tick (like agent/explore.py): `observe(active, reliable)` first (this tick's screen, which shows the answer to
earlier presses), then `peek()` for the press that is due, then `commit()` once that press was really emitted (after the skip
rule and schema validation) or `drop()` when its tool is missing from the live schema.

Verdicts: "pass" (the presses were answered clearly above what the screen shows by itself), "fail" (they were answered no
more often than the screen's own activity would explain), "void" (nothing can be concluded: an unreliable tick, a frozen
screen, a press that could not be sent, a round that could not pass even if every press were answered, or an answer rate
between the two bars, a little above chance).
"""

from __future__ import annotations

from dataclasses import dataclass

from .explore import Probe

PASS = "pass"
FAIL = "fail"
VOID = "void"

# Chance coincidences are judged against the screen's own activity. With H answered presses of n and the expected number of
# coincidences E = n x null probability: the round passes when H >= pass_hits and H - E >= PASS_MARGIN; it fails when
# H - E <= FAIL_MARGIN (the answers are no more than the screen's own activity explains: a clear zero answer on a quiet screen);
# in between (a little above chance) nothing can be concluded and the round is void. A round whose pass bar is above n (the
# screen is too busy for n presses to prove anything) is void before any press is sent.
PASS_MARGIN = 2.0
FAIL_MARGIN = 1.0
# A screen that showed no activity at all although it would have shown at least this many events by itself (at the rate seen
# before the round) is frozen: a pause or a loading screen. That says nothing about the controls, the round is void.
FROZEN_EVENTS = 2.0
# Answer window around the measured delay, in ticks on each side. Presses are at least MIN_SPACING ticks apart, so the windows of
# two presses never overlap and the spacing does not depend on the measured delay (a slow game is not tested slowly).
DELAY_TOLERANCE = 1
MIN_SPACING = 2 * DELAY_TOLERANCE + 1


@dataclass
class _Press:
    tick: int
    label: str


class ControlRound:
    """An optional lead press, then `followups` presses (all at jittered spacings, none waits for the lead's answer); the verdict
    is known once the last answer window has passed."""

    def __init__(
        self,
        probes: list[Probe],
        followups: int,
        max_delay: int,
        pass_hits: int,
        spacing_jitter: tuple[int, ...],
        null_hit_prob: float,
        event_rate: float,
        delay: int | None = None,
        pass_margin: float = PASS_MARGIN,
        fail_margin: float = FAIL_MARGIN,
        footprint: bool = False,
    ) -> None:
        """`null_hit_prob`: chance that a window of 2 x DELAY_TOLERANCE + 1 ticks shows activity with no press at all.
        `event_rate`: separate events per tick the screen showed by itself before the round (0 when unknown); a screen that
        shows none although it would have shown FROZEN_EVENTS or more is frozen (a pause), which says nothing about the controls.
        `delay`: a response delay measured by an earlier round: no lead press is needed and every press is judged.
        `footprint`: judge a press by `fresh` (activity on cells the screen never moved by itself on, see `observe`) instead of
        by activity alone; `null_hit_prob` is then the chance that a window shows such activity with no press. The plain
        activity still tells a frozen screen from a live one."""
        self.probes = list(probes)
        self.followups = followups
        self.max_delay = max_delay
        self.pass_hits = pass_hits
        self.jitter = tuple(spacing_jitter) or (0,)
        self.null_hit_prob = null_hit_prob
        self.event_rate = event_rate
        self.pass_margin = pass_margin
        self.fail_margin = fail_margin
        self.footprint = footprint
        self.tick = 0
        self.presses: list[_Press] = []
        self.delay: int | None = None
        self.hits = 0
        self.verdict: str | None = None
        self._lead = delay is None
        self._total = followups + (1 if self._lead else 0)
        self._active: set[int] = set()
        self._raw: set[int] = set()
        self._due = 0
        self._wanted: Probe | None = None
        self._response_tick = 0
        if delay is not None:
            self.delay = max(1, min(int(delay), max_delay))
        if self._needed() > followups:
            self.verdict = VOID

    @property
    def can_pass(self) -> bool:
        """Whether n presses can prove anything on this screen at all (the pass bar is not above n)."""
        return self._needed() <= self.followups

    # --- per tick ---------------------------------------------------------------------------------------------------

    def observe(self, active: bool, reliable: bool = True, fresh: bool = False) -> None:
        """`active`: the screen changed this tick. `fresh`: it changed on cells outside the set that moved by themselves while
        no input was near (only read when the round is a footprint round)."""
        self.tick += 1
        if self.verdict is not None:
            return
        if not reliable:
            self.verdict = VOID
            return
        signal = fresh if self.footprint else active
        if active:
            self._raw.add(self.tick)
        if signal:
            self._active.add(self.tick)
        if not self.presses:
            return
        if self.delay is None:
            lead = self.presses[0].tick
            if signal and self.tick > lead:
                self.delay = self.tick - lead
                self._response_tick = self.tick
            elif self.tick - lead >= self.max_delay:
                self.verdict = VOID if self._frozen(lead, self.max_delay) else FAIL
            return
        self._maybe_conclude()

    def peek(self) -> Probe | None:
        """The press due now (the lead press first), None while the round waits."""
        if self.verdict is not None:
            return None
        index = len(self.presses)
        if index >= self._total:
            return None
        if index > 0 and self.tick < self._due:
            return None
        self._wanted = self.probes[index % len(self.probes)]
        return self._wanted

    def commit(self) -> None:
        wanted, self._wanted = self._wanted, None
        if wanted is None or self.verdict is not None:
            return
        self.presses.append(_Press(self.tick, wanted.label))
        index = len(self.presses)
        if index < self._total:
            self._due = self.tick + MIN_SPACING + self.jitter[index % len(self.jitter)]

    def drop(self) -> None:
        """The press could not be sent (its tool is missing from the schema): nothing can be concluded."""
        self._wanted = None
        self.verdict = VOID

    # --- verdict ----------------------------------------------------------------------------------------------------

    def _answered(self, press: _Press) -> bool:
        assert self.delay is not None
        low = max(1, self.delay - DELAY_TOLERANCE)
        return any(press.tick + step in self._active for step in range(low, self.delay + DELAY_TOLERANCE + 1))

    def _judged(self) -> list[_Press]:
        return self.presses[1:] if self._lead else self.presses

    def _needed(self) -> float:
        return max(self.pass_hits, self.followups * self.null_hit_prob + self.pass_margin)

    def _maybe_conclude(self) -> None:
        """Conclude as soon as the answers so far prove the controls, or as soon as even answers to all the remaining presses
        could not lift the round above the failure bar; at the end a round between the two bars is void."""
        assert self.delay is not None
        window = self.delay + DELAY_TOLERANCE
        settled = [press for press in self._judged() if self.tick >= press.tick + window]
        hits = sum(1 for press in settled if self._answered(press))
        remaining = self.followups - len(settled)
        expected = self.followups * self.null_hit_prob
        self.hits = hits
        if hits >= self._needed():
            self.verdict = PASS
            return
        if hits + remaining - expected > self.fail_margin:
            if remaining == 0:
                self.verdict = VOID
            return
        if self._frozen(self._response_tick, self.tick - self._response_tick):
            self.verdict = VOID
            return
        self.verdict = FAIL

    def _frozen(self, since: int, span: int) -> bool:
        """The screen showed no activity at all after `since` although it would have shown FROZEN_EVENTS by itself."""
        return self.event_rate * span >= FROZEN_EVENTS and not any(t > since for t in self._raw)

    @property
    def done(self) -> bool:
        return self.verdict is not None
