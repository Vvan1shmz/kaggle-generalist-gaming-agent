"""Stage 2 helper: scene-level change detection relative to the scene's own idle noise. Pure, no I/O, no game knowledge.

Real frames showed that a fixed absolute bar cannot tell "the game started" from "the menu moved": launch differences
on a 32x18 grayscale thumbnail are small (a few percent) while some menus animate by themselves. `SceneTracker` therefore
measures everything relative to what the current scene does when nobody touches it.

Inputs are decoded thumbnails (flat sequences of 0..255 numbers, produced by the decoder hook of `PlayLoop`).

What it keeps
-------------
* **Idle noise** of the current scene: robust statistics over a sliding window of consecutive-frame differences
  (`NOISE_WINDOW` = 10 samples): the larger of the 90th percentile and `median + 3 x 1.4826 x MAD`. Only "quiet" ticks
  (no input emitted in the last ticks, decided by the caller) are samples, and only while the scene is not flagged as
  changed. Until `MIN_NOISE_SAMPLES` (3) quiet samples exist, the lower quartile of all differences seen so far (also used
  as the typical level) is the estimate, because a launch effect inside the first attempt's window would otherwise inflate
  it. Nothing is estimated from a single frame: two consecutive differences (three frames) are the minimum; before that the
  floors alone apply and nothing can be declared (the sustained requirement only counts after the settle window).
* A **reference frame** (the menu as it looked just before an attempt), refreshed by `mark_attempt` so that slow drift
  of an animated background cannot accumulate into a "change", and replaced by `adopt_page` when a verified new menu
  page is entered (which also forgets the noise and the envelope of the old page). `rebase` is the gentler variant for a
  return to the same menu: the reference becomes the last observed frame and the noise and envelope are kept, so the
  reference is never missing when the next attempt goes out.
* The **idle envelope** of the menu: during the caller's idle observation phase (`observe(..., idle=True)`, no input
  emitted; `IDLE_TICKS` ticks at the start of every menu episode) the tracker keeps the reference at the current frame,
  never declares anything, and samples the largest distance (mean and extent) that the *unattended* menu reaches against
  a reference frame `ENV_HORIZON` (10) ticks older, over a window of `ENV_WINDOW` (20) samples. That is what a pulsing,
  scrolling or blinking menu does on its own over about one launch window. Samples of the failed epochs that were not
  elevated (`accept_epoch`), and the whole epoch of a launch that was proven to be a menu again (`proven_menu=True`, after a
  revert), join it, at most `EPOCH_SAMPLES` (40) of them.

Transitions and cuts (cycle 3)
------------------------------
A black or loading frame, a menu fade-in or a slideshow image change is a *transition*, not noise and not a launch.
Every tick whose consecutive difference reaches `BUSY_FLOOR` (or whose extent reaches `EXTENT_FLOOR`) is *busy*; busy
ticks at most `CLUSTER_GAP` apart form one transition cluster. A busy tick of at least `BUSY_FLOOR` mean difference that is
`CUT_K` x above the median of the last `LEVEL_WINDOW` consecutive differences is a *cut* (a whole-scene jump: a pulse,
a scroll or a sprite is busy but never a cut, because it is not far above the scene's own level). The tracker keeps the
last `CUT_HISTORY_TICKS` ticks of cut clusters and derives from them:

* `idle_ready()`: the last transition is over, i.e. `quiet_run` (ticks since the last busy tick) has reached
  `max(ENV_HORIZON, window)`; for a scene whose cuts recur, `CADENCE_K` x the largest gap between their starts (the
  next cut is then overdue). The caller holds the idle phase until then (bounded by `IDLE_MAX_TICKS`).
* a *purge*: once an isolated transition has settled during idle, the envelope and the noise samples taken around it are
  dropped, so one cut inside the first idle ticks no longer inflates the envelope for the rest of the episode.
* `cutting`: at least two cut clusters recently and the next one not yet overdue (a slideshow menu); `prior_gap()` the
  distance from the last earlier cut to the first cut after the last attempt, `cut_period` the median gap.
* the *persisted cut* rule: a cut after an attempt that then stays at a distance clearly above the noise (`CHANGE_K` x
  noise, `EXTENT_FLOOR`) is elevated even if a stale or large envelope would otherwise hide it, unless the scene is
  `cutting`: a cut of a cutting scene is explained by its cadence and is never elevated (cycle 4: whether the cut tick looked like a step used to depend on what the noise window held, which made one period in a hundred leave the menu); only a scene that stays put once the next cut is overdue has changed. Cuts are not excluded from the noise windows (that made spiky noise
  ranges worse); the purge removes the effect of an isolated one.

Cuts are scene-level (cycle 4)
-----------------------------
A cut is a jump of a *block* of the scene: besides the size rule above, at least `BLOCK_SHARE` (0.2) of the cells must change
by `CUT_STEP_SHARE` (0.5) x the mean step or more (cycle 5; cycle 4 required a majority, which let a partial-screen carousel
through). A blinking cursor, a sprite or a highlighted item is a local flip (a few percent of the screen, up to the sixth
tested) however bright, so it is never a cut and never makes a menu "cutting". A uniform brightness step of the whole screen
and an image swap of a fifth of it or more are cuts. A blinking block of 20-25 % repeats its flip and is masked after the
second flip; one that is replaced (a slideshow) is not; a blinking block above 25 % is not masked and counts as cuts (README
lists the cost). Blocks below 20 % that swap by themselves cannot be told from a launch
with a small animated region by the tracker alone: the control audit of `PlayLoop` decides. An unattended local flip is also
*masked*: cells that flip repeatedly in the
same shape while nobody touches the scene (the same set of at most `MASK_MAX` = 0.25 of the cells twice running, Jaccard
overlap >= `MASK_MATCH` = 0.8, remembered for `MASK_MEMORY` flips) join an activity mask that is left out of every distance
(`_view`), so a large cursor does not inflate the idle envelope or the life thresholds. Moving sprites never repeat a flip set
and never join the mask.

Menu baseline and rescue (cycle 4)
----------------------------------
Once the idle envelope is full and the menu has settled, the tracker keeps a *baseline* frame of the verified menu apart from
the local reference. While the caller is in the menu state, `far_streak` counts the ticks the scene stays far from the
baseline (above the usual change bound) and `far_alive` how many of the last `FAR_WINDOW` (6) of them show life above the menu's
own envelope. A game that is running although the loop thinks it is at the menu (a menu look-alike frame lasted long enough
to be taken as a return) therefore shows far and alive; the caller re-declares the launch (`reclaim_baseline`). A static far
page (a game-over card) or a slow pulse is far but not alive and is never rescued.

`active` (a tick on which the scene is alive) must also exceed the largest consecutive difference the envelope window saw,
so a pulsing menu's own steps do not look like game activity.

Two complementary distances to the reference
--------------------------------------------
* mean absolute difference (sees broad changes: a new scene, a fade), and
* spatial extent: the fraction of cells whose difference exceeds a per-cell tolerance relative to the noise (sees a small
  sprite on a dark background or a re-laid-out menu page that moves few pixels on average).

Scene change rule
-----------------
A tick is *elevated* when either distance reaches `max(floor, CHANGE_K x noise, ENV_K x envelope)` (`CHANGE_K` = 2 and
`ENV_K` = 2: a launch has to be clearly above both the frame-to-frame jitter and everything the unattended menu reached
over a launch window; real launches were measured 5x-20x above the idle noise) and the epoch since
the last attempt contained a *step*: a consecutive-frame difference that was itself large against the noise
(`STEP_K` = 2). The step requirement is what separates a cut or fade from slow drift. A scene change is declared after
`confirm_ticks` consecutive elevated ticks counted only after the attempt-settle window (the caller passes `settled`),
so a one-tick blip, a flicker back to the baseline or a menu animating at the noise level never qualifies. A reading
is also *explained* when the noise model is mature and the consecutive difference is not a step against the menu's own
noise; the absolute-difference route of the caller never fires on an explained tick (a pulse or a scroll moves the whole
frame by more than any fixed bar without being a launch).

*Life* (the verification of a tentative launch) compares the new scene's consecutive differences with the quiet level of
the old one and, for a menu that was animating before the attempt, with the high level of its envelope: pre-existing
animation therefore does not pass as a started game.

Floors are generic physical limits, not tuning to a game:

* `JITTER_FLOOR` (0.002): mean difference of two JPEG encodings of the same static screen is below this (real idle screens
  measured 0.0001 - 0.0003); every noise-relative bound is at least a few multiples of it.
* `DIST_FLOOR` (0.01) = 5 x `JITTER_FLOOR`: the smallest mean change ever called a scene change.
* `CELL_FLOOR` (0.04, about 10 grey levels of a 40x40 pixel block average) and `EXTENT_FLOOR` (0.01 of the cells, 6 of
  576): the smallest per-cell change and the smallest spread that count as a spatial change.

`coherent_surface` only describes image structure (a textured surface versus a sparse page); it is not a game
classification. The play loop bounds its effect with `MAX_COHERENT_SURFACE_EXEMPTIONS`, so a mistaken surface can delay
the static-return fallback for at most that many exhausted ladder rounds.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Any, Sequence

MAX_LEVEL = 255.0

JITTER_FLOOR = 0.002
DIST_FLOOR = 5 * JITTER_FLOOR
CELL_FLOOR = 0.04
EXTENT_FLOOR = 0.01
STEP_FLOOR = 2 * JITTER_FLOOR
STEP_EXTENT_FLOOR = 0.0035  # 2 cells of 576

NOISE_WINDOW = 10
MIN_NOISE_SAMPLES = 3
CHANGE_K = 2.0
STEP_K = 2.0
CELL_NOISE_K = 4.0
RETURN_RATIO = 0.5
LIFE_K = 2.0
LATE_EFFECT_TICKS = 2
ENV_WINDOW = 20
ENV_HORIZON = 10
ENV_K = 2.0
EPOCH_SAMPLES = 40
# A *busy* tick is a consecutive difference of at least BUSY_FLOOR (twice the smallest scene change: idle noise of a menu stays
# well below it) or EXTENT_FLOOR of the cells beyond CELL_FLOOR; busy ticks at most CLUSTER_GAP apart form one transition (a cut is one tick, a fade a run).
# A *cut* is a tick of at least BUSY_FLOOR mean difference (a whole-scene jump, not a sprite) CUT_K times above the median of the last few consecutive differences (the scene's own level).
# Transitions and cuts of the last CUT_HISTORY_TICKS ticks (12 s) are remembered; a scene whose transitions keep
# recurring (>= 2 within that window and the next one not yet overdue by CADENCE_K x its largest gap) is *cutting*.
BUSY_FLOOR = 2 * DIST_FLOOR
# A cut moves at least BLOCK_SHARE of the cells by CUT_STEP_SHARE of the mean step or more: a block of the screen was
# replaced (a slideshow, a carousel), not a cursor, a sprite or a highlight flipping on a few percent of it, however bright
# the flip is. A blinking block repeats its shape and is masked after its second flip (see MASK_MAX), a replaced one is not.
# CUT_SPREAD (a majority of the cells) is the whole-scene guard of the activity mask: nothing that large is ever masked.
BLOCK_SHARE = 0.2
CUT_SPREAD = 0.5
CUT_STEP_SHARE = 0.5
CLUSTER_GAP = 2
CUT_K = 3.0
CUT_HISTORY_TICKS = 60
CADENCE_K = 1.5
LEVEL_WINDOW = 10
# Cells that keep changing by themselves while the menu is unattended (a cursor, a highlight, a ticker) form the menu's
# *activity mask* and are left out of every distance (the menu's own blink is not what a launch has to exceed). The mask
# only collects busy ticks that change at most MASK_MAX of the cells and is given up when it would cover more than that:
# a larger animation (a pulse, a scroll) is handled by the noise and the envelope alone.
MASK_MAX = 0.25
# Far from the menu baseline: the scene must be alive on FAR_WINDOW consecutive ticks' worth of recent evidence (the last
# FAR_WINDOW far ticks), not on a few stray ticks of a long drift.
FAR_WINDOW = 6
# A cell only joins the mask when the same set of cells (overlap >= MASK_MATCH) flipped twice within the last MASK_MEMORY
# busy ticks: a blink repeats its shape, a moving sprite or a one-way change does not.
MASK_MATCH = 0.8
MASK_MEMORY = 8

# A textured game surface (a maze, board, map or detailed HUD-backed scene) has changes on both axes and neighbouring
# cells that covary; a transition/error card or sparse menu copy has too few edges, and random/noisy animation has no
# spatial coherence. These are physical image-structure limits, not a layout of any particular game.
GRID_WIDTH = 32
GRID_HEIGHT = 18
SURFACE_EDGE_STEP = 8.0
SURFACE_MIN_EDGE_SHARE = 0.08
SURFACE_MIN_COHERENCE = 0.25
SURFACE_MIN_STDDEV = 4.0

_MAD_SCALE = 1.4826


def _quantile(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    return sorted_values[int(math.ceil(fraction * (len(sorted_values) - 1)))]


def _lower(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    return sorted_values[int(math.floor(fraction * (len(sorted_values) - 1)))]


def _median(sorted_values: Sequence[float]) -> float:
    n = len(sorted_values)
    if not n:
        return 0.0
    mid = n // 2
    return sorted_values[mid] if n % 2 else (sorted_values[mid - 1] + sorted_values[mid]) / 2


def robust_high(values: Sequence[float]) -> float:
    """max(90th percentile, median + 3 x 1.4826 x MAD): a high but outlier-tolerant level of `values`."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    med = _median(ordered)
    mad = _median(sorted(abs(v - med) for v in ordered))
    return max(_quantile(ordered, 0.9), med + 3 * _MAD_SCALE * mad)


def grid_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """Mean absolute difference of two equal-length grids, normalised to [0, 1]."""
    if not a or len(a) != len(b):
        return 0.0
    return min(1.0, sum(abs(x - y) for x, y in zip(a, b)) / (len(a) * MAX_LEVEL))


def grid_extent(a: Sequence[float], b: Sequence[float], tolerance: float) -> float:
    """Fraction of cells whose normalised difference exceeds `tolerance`."""
    if not a or len(a) != len(b):
        return 0.0
    limit = tolerance * MAX_LEVEL
    return sum(1 for x, y in zip(a, b) if abs(x - y) > limit) / len(a)


def is_coherent_surface(grid: Sequence[float]) -> bool:
    """Whether a thumbnail is a dense, spatially coherent surface rather than a sparse text/status page.

    This only describes image structure. It says nothing about the game: a maze, map, board and a textured HUD-backed
    gameplay screen all qualify; a blank page, a card with a few lines of text and independent pixel noise do not.
    """
    if len(grid) != GRID_WIDTH * GRID_HEIGHT:
        return False
    mean = sum(grid) / len(grid)
    stddev = math.sqrt(sum((value - mean) ** 2 for value in grid) / len(grid))
    if stddev < SURFACE_MIN_STDDEV:
        return False

    def axis(dx: int, dy: int) -> tuple[float, float]:
        pairs = [
            (grid[y * GRID_WIDTH + x], grid[(y + dy) * GRID_WIDTH + x + dx])
            for y in range(GRID_HEIGHT - dy)
            for x in range(GRID_WIDTH - dx)
        ]
        edge_share = sum(abs(a - b) > SURFACE_EDGE_STEP for a, b in pairs) / len(pairs)
        covariance = sum((a - mean) * (b - mean) for a, b in pairs) / len(pairs)
        coherence = covariance / (stddev * stddev)
        return edge_share, coherence

    edge_x, coherent_x = axis(1, 0)
    edge_y, coherent_y = axis(0, 1)
    return (
        edge_x >= SURFACE_MIN_EDGE_SHARE
        and edge_y >= SURFACE_MIN_EDGE_SHARE
        and coherent_x >= SURFACE_MIN_COHERENCE
        and coherent_y >= SURFACE_MIN_COHERENCE
    )


@dataclass
class SceneNoise:
    """Idle noise of the current scene: mean-difference level, spread level, and typical (median) values."""

    mean: float = 0.0
    extent: float = 0.0
    median_mean: float = 0.0
    median_extent: float = 0.0
    samples: int = 0
    provisional: bool = True


@dataclass
class SceneReading:
    """What one `observe` call concluded."""

    consecutive: float = 0.0
    consecutive_extent: float = 0.0
    distance: float = 0.0
    extent: float = 0.0
    ready: bool = False
    elevated: bool = False
    streak: int = 0
    scene_changed: bool = False
    in_progress: bool = False
    near_reference: bool = False
    near_streak: int = 0
    active: bool = False
    explained: bool = False
    cut: bool = False
    cut_start: bool = False
    far_streak: int = 0
    far_alive: int = 0
    coherent_surface: bool = False


class SceneTracker:
    """Learns the idle noise of the current scene and reports when it changed for good (see the module docstring)."""

    def __init__(
        self,
        confirm_ticks: int = 2,
        window: int = NOISE_WINDOW,
        change_k: float = CHANGE_K,
        step_k: float = STEP_K,
        min_samples: int = MIN_NOISE_SAMPLES,
    ) -> None:
        self.confirm_ticks = max(1, int(confirm_ticks))
        self.window = max(2, int(window))
        self.change_k = float(change_k)
        self.step_k = float(step_k)
        self.min_samples = max(2, int(min_samples))
        self.reset()

    def reset(self) -> None:
        """Forget everything (a new game)."""
        self._last: list[float] | None = None
        self.reference: list[float] | None = None
        self._t = 0
        self._was_busy = False
        self._clear_baseline()
        self._clear_noise()
        self._clear_epoch()

    def _clear_baseline(self) -> None:
        self._baseline: list[float] | None = None
        self._baseline_bounds: tuple[float, float, float, float, float] | None = None
        self._baseline_windows: dict[str, list[float]] = {}
        self._far_streak = 0
        self._far_alive: deque[bool] = deque(maxlen=FAR_WINDOW)

    def _clear_noise(self) -> None:
        self._quiet_mean: deque[float] = deque(maxlen=self.window)
        self._quiet_extent: deque[float] = deque(maxlen=self.window)
        self._all_mean: deque[float] = deque(maxlen=self.window)
        self._all_extent: deque[float] = deque(maxlen=self.window)
        self._env_mean: deque[float] = deque(maxlen=ENV_WINDOW)
        self._env_extent: deque[float] = deque(maxlen=ENV_WINDOW)
        self._env_step: deque[float] = deque(maxlen=ENV_WINDOW)
        self._env_step_extent: deque[float] = deque(maxlen=ENV_WINDOW)
        self._env_ref: list[float] | None = None
        self._env_age = 0
        self._epoch_samples: list[tuple[float, float, bool, tuple[int, bool] | None]] = []
        self._level_mean: deque[float] = deque(maxlen=LEVEL_WINDOW)
        self._mask: frozenset[int] = frozenset()
        self._mask_dead = False
        self._flip_sets: deque[frozenset[int]] = deque(maxlen=MASK_MEMORY)
        self._clusters: list[list] = []
        self._last_busy: int | None = None
        self._purged_for: int | None = None

    def _clear_epoch(self) -> None:
        self._epoch_cut = False
        self._epoch_cut_tick: int | None = None
        self._step_seen = False
        self._streak = 0
        self._near_streak = 0
        self._since_step = LATE_EFFECT_TICKS + 1

    def break_continuity(self) -> None:
        """The next frame does not follow the last one (reload, new page): no consecutive difference across the gap."""
        self._last = None
        self._far_streak = 0
        self._far_alive.clear()
        self._clear_epoch()

    def mark_attempt(self) -> None:
        """An input is about to go out: the last observed frame is the reference (the scene before the attempt)."""
        self.reference = list(self._last) if self._last is not None else None
        self._epoch_samples = []
        self._env_ref = None
        self._clear_epoch()

    def adopt_page(self, cut_ticks: Sequence[int] = ()) -> None:
        """A verified new menu page is on screen: it is the new reference; the old page's noise and envelope are forgotten.

        `cut_ticks` (tracker ticks, see `tick`) are cuts that the scene made by itself while the loop wrongly took it for
        a launch: they are kept as transitions of the page so that its cadence is known before the next attempt."""
        self.reference = list(self._last) if self._last is not None else None
        self._clear_baseline()
        self._clear_noise()
        self._clear_epoch()
        for tick in cut_ticks:
            self._note_busy(tick, cut=True)
        self._last_busy = self._t

    @property
    def epoch_cut_tick(self) -> int | None:
        """Tick of the first cut since the last attempt (None if there was none)."""
        return self._epoch_cut_tick

    @property
    def tick(self) -> int:
        """Number of frames observed (the clock of cut ticks)."""
        return self._t

    def rebase(self) -> None:
        """Back at the menu (a return, a revert): the frame on screen is the reference for the next attempt.

        Unlike `break_continuity` the last frame stays valid (the caller has just observed it), so the very next
        `mark_attempt` has a reference, and unlike `adopt_page` the idle noise and the idle envelope are kept: it is the
        same menu that was measured before.
        """
        self.reference = list(self._last) if self._last is not None else None
        self._epoch_samples = []
        self._env_ref = None
        self._clear_epoch()

    def accept_epoch(self, proven_menu: bool) -> None:
        """Fold what the scene did since the last attempt into the idle envelope.

        Called when the attempt failed (only the samples that did not look like a change) or when a tentative change
        turned out to be the menu itself (a flicker back to the reference: every sample is menu wander, so all of them).
        A confirmed launch is never folded in: its samples are the launch. Busy ticks of such an epoch are menu
        transitions and join the cut history.
        """
        for distance, extent, elevated, busy_tick in self._epoch_samples:
            if proven_menu or not elevated:
                self._env_mean.append(distance)
                self._env_extent.append(extent)
                if busy_tick is not None:
                    self._note_busy(busy_tick[0], busy_tick[1])
        self._epoch_samples = []

    @property
    def envelope(self) -> tuple[float, float]:
        """(mean, extent) high-water mark of the reference distance seen while the scene was known to be the menu."""
        return (max(self._env_mean, default=0.0), max(self._env_extent, default=0.0))

    # --- transitions and cuts -------------------------------------------------------------------------------------

    def _note_busy(self, tick: int, cut: bool = False) -> None:
        if self._clusters and tick - self._clusters[-1][1] <= CLUSTER_GAP:
            self._clusters[-1][1] = max(self._clusters[-1][1], tick)
            self._clusters[-1][2] = self._clusters[-1][2] or cut
        elif not self._clusters or tick > self._clusters[-1][1]:
            self._clusters.append([tick, tick, cut])
            del self._clusters[:-16]
        if self._last_busy is None or tick > self._last_busy:
            self._last_busy = tick

    def _recent_clusters(self) -> list[list]:
        """Recent transitions that contain a cut (a pulse or a sprite is busy but is not a transition of the scene)."""
        return [c for c in self._clusters if c[2] and self._t - c[1] <= CUT_HISTORY_TICKS]

    def _settle_need(self) -> int:
        """Quiet ticks after the last transition before the scene counts as settled: a full noise window, and for a scene
        whose transitions recur CADENCE_K x the largest gap between their starts (the next one is then overdue)."""
        need = max(ENV_HORIZON, self.window)
        recent = self._recent_clusters()
        if len(recent) >= 2:
            gaps = [b[0] - a[0] for a, b in zip(recent, recent[1:])]
            need = max(need, int(math.ceil(CADENCE_K * max(gaps))))
        return need

    @property
    def quiet_run(self) -> int:
        """Ticks since the last busy tick seen while no attempt was under way (a large number if none)."""
        return 10**6 if self._last_busy is None else self._t - self._last_busy

    def idle_ready(self) -> bool:
        """The last transition of the menu episode is over and the noise window holds only settled ticks."""
        return self._last_busy is None or self.quiet_run >= self._settle_need()

    @property
    def cutting(self) -> bool:
        """The scene keeps cutting: at least two transitions recently and the next one not yet overdue."""
        return len(self._recent_clusters()) >= 2 and self.quiet_run < self._settle_need()

    def prior_gap(self) -> int | None:
        """Ticks between the first cut of the current epoch (the one that moved the scene) and the start of the last
        transition seen before it, within CUT_HISTORY_TICKS; None if there was none. A menu that cuts with that period
        will cut again about that many ticks after the change."""
        if self._epoch_cut_tick is None:
            return None
        recent = [c for c in self._recent_clusters() if c[0] < self._epoch_cut_tick]
        if not recent:
            return None
        return self._epoch_cut_tick - recent[-1][0]

    @property
    def cut_period(self) -> float | None:
        """Median gap between the starts of the recent transitions (None below two)."""
        recent = self._recent_clusters()
        if len(recent) < 2:
            return None
        return _median(sorted(b[0] - a[0] for a, b in zip(recent, recent[1:])))

    def _sample_envelope(self, cur: list[float], consecutive: float, consecutive_extent: float, noise: SceneNoise) -> None:
        """One idle tick: distance of the menu to a reference that is renewed every ENV_HORIZON ticks."""
        self._env_step.append(consecutive)
        self._env_step_extent.append(consecutive_extent)
        if self._env_ref is None or len(self._env_ref) != len(cur):
            self._env_ref, self._env_age = list(cur), 0
            return
        view_ref, view_cur = self._view(self._env_ref), self._view(cur)
        self._env_mean.append(grid_distance(view_ref, view_cur))
        self._env_extent.append(grid_extent(view_ref, view_cur, self._envelope_tolerance(noise)))
        self._env_age += 1
        if self._env_age >= ENV_HORIZON:
            self._env_ref, self._env_age = list(cur), 0

    _WINDOWS = ("_quiet_mean", "_quiet_extent", "_all_mean", "_all_extent", "_env_mean", "_env_extent", "_env_step", "_env_step_extent")

    def _capture_baseline(self, cur: list[float]) -> None:
        """The menu has been observed unattended and settled: remember what it looks like and how much it moves by itself,
        so that a later reference that was dragged onto something else (a game that came back on screen during a short idle
        pause) can be told apart from the menu."""
        noise = self.noise
        if noise is None:
            return
        self._baseline = list(cur)
        self._baseline_bounds = (
            self._mean_bound(noise),
            self._extent_bound(noise),
            max(STEP_FLOOR, LIFE_K * noise.median_mean, noise.mean, max(self._env_step, default=0.0)),
            max(STEP_EXTENT_FLOOR, LIFE_K * noise.median_extent, noise.extent, max(self._env_step_extent, default=0.0)),
            self._tolerance(noise),
        )
        self._baseline_windows = {name: list(getattr(self, name)) for name in self._WINDOWS}

    @property
    def activity_cells(self) -> int:
        """Number of cells of the menu's activity mask (cells that blink on their own and are left out of the distances)."""
        return len(self._mask)

    @property
    def has_baseline(self) -> bool:
        return self._baseline is not None

    def reclaim_baseline(self) -> None:
        """The scene is far from the verified menu and alive: the menu baseline (and the noise and envelope measured with
        it) become the reference again, so that the new scene is judged as a launch from that menu."""
        if self._baseline is None:
            return
        self.reference = list(self._baseline)
        for name, values in self._baseline_windows.items():
            window = getattr(self, name)
            window.clear()
            window.extend(values)
        self._epoch_samples = []
        self._env_ref = None
        self._clear_epoch()
        self._step_seen = True
        self._far_streak = 0
        self._far_alive.clear()

    def _view(self, grid: Sequence[float]) -> Sequence[float]:
        """The grid without the cells of the activity mask."""
        mask = self._mask
        return grid if not mask else [v for i, v in enumerate(grid) if i not in mask]

    def _learn_mask(self, prev: Sequence[float], cur: Sequence[float]) -> bool:
        """One unattended tick: cells that flip on their own on a busy tick that is neither a cut nor a whole-scene change
        join the mask. Returns True if the mask changed, which invalidates the statistics taken with the old one."""
        if self._mask_dead or len(prev) != len(cur):
            return False
        limit = CELL_FLOOR * MAX_LEVEL
        flipped = {i for i, (x, y) in enumerate(zip(prev, cur)) if abs(x - y) > limit}
        new = flipped - self._mask
        if not new or len(flipped) > MASK_MAX * len(cur):
            return False
        vprev, vcur = self._view(prev), self._view(cur)
        visible = grid_extent(vprev, vcur, CELL_FLOOR)
        if not (grid_distance(vprev, vcur) >= BUSY_FLOOR or visible >= EXTENT_FLOOR) or visible >= CUT_SPREAD:
            return False
        if not any(len(flipped & other) >= MASK_MATCH * len(flipped | other) for other in self._flip_sets):
            self._flip_sets.append(frozenset(flipped))
            return False
        merged = self._mask | new
        if len(merged) > MASK_MAX * len(cur):
            self._mask, self._mask_dead = frozenset(), True
        else:
            self._mask = frozenset(merged)
        self._restart_statistics()
        return True

    def _restart_statistics(self) -> None:
        for window in (
            self._quiet_mean, self._quiet_extent, self._all_mean, self._all_extent, self._env_mean, self._env_extent,
            self._env_step, self._env_step_extent, self._level_mean,
        ):
            window.clear()
        self._env_ref, self._env_age = None, 0

    def _purge_transition(self, cur: list[float]) -> None:
        """The last transition is over and nothing followed it: what the envelope measured across it (a loading frame, a
        fade-in, an intro cut) was not the menu's own motion. The envelope restarts from the settled scene."""
        self._env_mean.clear()
        self._env_extent.clear()
        self._env_step.clear()
        self._env_step_extent.clear()
        self._env_ref, self._env_age = list(cur), 0
        self._purged_for = self._last_busy

    # --- noise ----------------------------------------------------------------------------------------------------

    @property
    def model_valid(self) -> bool:
        """The idle noise rests on enough quiet samples (not the provisional estimate)."""
        noise = self.noise
        return noise is not None and not noise.provisional

    @property
    def noise(self) -> SceneNoise | None:
        """None until two consecutive differences exist."""
        quiet = len(self._quiet_mean) >= self.min_samples
        means = self._quiet_mean if quiet else self._all_mean
        extents = self._quiet_extent if quiet else self._all_extent
        if len(means) < 2:
            return None
        sm, se = sorted(means), sorted(extents)
        if quiet:
            return SceneNoise(robust_high(sm), robust_high(se), _median(sm), _median(se), len(sm), False)
        low_m, low_e = _lower(sm, 0.25), _lower(se, 0.25)
        return SceneNoise(low_m, low_e, low_m, low_e, len(sm), True)

    def _tolerance(self, noise: SceneNoise) -> float:
        return max(CELL_FLOOR, CELL_NOISE_K * noise.mean)

    def _envelope_tolerance(self, noise: SceneNoise) -> float:
        """Per-cell tolerance of the envelope's extent samples: from the typical (median) level, so a few cuts inside the
        noise window cannot inflate it until every sample reads zero."""
        return max(CELL_FLOOR, CELL_NOISE_K * noise.median_mean)

    def _mean_bound(self, noise: SceneNoise) -> float:
        return max(DIST_FLOOR, self.change_k * noise.mean, ENV_K * max(self._env_mean, default=0.0))

    def _extent_bound(self, noise: SceneNoise) -> float:
        return max(EXTENT_FLOOR, self.change_k * noise.extent, ENV_K * max(self._env_extent, default=0.0))

    # --- per tick -------------------------------------------------------------------------------------------------

    def observe(
        self,
        thumb: Sequence[Any] | None,
        quiet: bool = False,
        learn: bool = True,
        settled: bool = True,
        idle: bool = False,
    ) -> SceneReading:
        """Feed one decoded thumbnail.

        `quiet`: no input was emitted recently, so the consecutive difference is idle noise. `learn`: the noise windows may
        be updated (the caller turns it off outside the menu). `settled`: the attempt-settle window is over, so elevated
        ticks count towards the sustained requirement. `idle`: no attempt is pending (before the first attempt, during a
        cooldown): the scene is the menu doing whatever it does, so the reference follows it and the reference distance is
        sampled for the idle envelope. A missing or differently sized thumbnail breaks continuity.
        """
        if thumb is None or not len(thumb):
            self.break_continuity()
            return SceneReading()
        cur = [float(v) for v in thumb]
        if self._last is not None and len(self._last) != len(cur):
            self._last = None
            self.reference = None
            self._clear_epoch()
        reading = SceneReading()
        prev, self._last = self._last, cur
        self._t += 1
        reading.coherent_surface = is_coherent_surface(cur)
        known = self.noise
        reading.ready = known is not None
        noise = known if known is not None else SceneNoise()

        consecutive = consecutive_extent = 0.0
        busy = is_cut = False

        was_busy, self._was_busy = self._was_busy, False
        have_pair = prev is not None
        if have_pair:
            if idle and self._learn_mask(prev, cur):
                known = self.noise
                reading.ready = known is not None
                noise = known if known is not None else SceneNoise()
            vprev, vcur = self._view(prev), self._view(cur)
            consecutive = grid_distance(vprev, vcur)
            tol = self._tolerance(noise)
            consecutive_extent = grid_extent(vprev, vcur, tol)
            visible = grid_extent(vprev, vcur, CELL_FLOOR)
            busy = consecutive >= BUSY_FLOOR or visible >= EXTENT_FLOOR
            if consecutive >= BUSY_FLOOR and len(self._level_mean) >= 2 and (
                grid_extent(vprev, vcur, CUT_STEP_SHARE * consecutive) >= BLOCK_SHARE
            ):
                is_cut = consecutive >= CUT_K * max(JITTER_FLOOR, _median(sorted(self._level_mean)))
            self._level_mean.append(consecutive)
        reading.consecutive, reading.consecutive_extent = consecutive, consecutive_extent
        reading.cut = is_cut
        reading.cut_start = is_cut and not was_busy
        self._was_busy = busy

        self._since_step += 1
        if have_pair:
            step_mean = max(STEP_FLOOR, self.step_k * noise.mean)
            step_extent = max(STEP_EXTENT_FLOOR, self.step_k * noise.extent)
            is_step = consecutive >= step_mean or consecutive_extent >= step_extent
            if is_step:
                self._step_seen = True
                self._since_step = 0
            reading.explained = known is not None and not known.provisional and not is_step
            life_mean = max(STEP_FLOOR, LIFE_K * noise.median_mean, noise.mean, max(self._env_step, default=0.0))
            life_extent = max(
                STEP_EXTENT_FLOOR, LIFE_K * noise.median_extent, noise.extent, max(self._env_step_extent, default=0.0)
            )
            reading.active = consecutive >= life_mean or consecutive_extent >= life_extent
        reading.in_progress = self._since_step <= LATE_EFFECT_TICKS
        if have_pair and self._baseline is not None and self._baseline_bounds is not None and len(self._baseline) == len(cur):
            mean_bound, extent_bound, life_mean, life_extent, tol = self._baseline_bounds
            vbase, vcur = self._view(self._baseline), self._view(cur)
            far = grid_distance(vbase, vcur) >= mean_bound or grid_extent(vbase, vcur, tol) >= extent_bound
            if far and not self.cutting:
                self._far_streak += 1
                self._far_alive.append(
                    (consecutive >= life_mean or grid_extent(self._view(prev), vcur, tol) >= life_extent) and not is_cut
                )
            else:
                self._far_streak = 0
                self._far_alive.clear()
        reading.far_streak, reading.far_alive = self._far_streak, sum(self._far_alive)

        if idle:
            if busy:
                self._note_busy(self._t, is_cut)
            self._sample_envelope(cur, consecutive, consecutive_extent, noise)
            if self._last_busy is not None and self._purged_for != self._last_busy and self.quiet_run >= self._settle_need():
                self._purge_transition(cur)
            if self._baseline is None and len(self._env_step) >= ENV_HORIZON and self.idle_ready() and self.model_valid and not self.cutting:
                self._capture_baseline(cur)
            self.reference = list(cur)
            self._clear_epoch()
            self._epoch_samples = []
            if have_pair and learn and quiet:
                self._all_mean.append(consecutive)
                self._all_extent.append(consecutive_extent)
                self._quiet_mean.append(consecutive)
                self._quiet_extent.append(consecutive_extent)
            return reading
        self._env_ref = None
        if is_cut:
            if not self._epoch_cut:
                self._epoch_cut_tick = self._t
            self._epoch_cut = True

        near = False
        if self.reference is not None and len(self.reference) == len(cur):
            tol = self._tolerance(noise)
            view_ref, view_cur = self._view(self.reference), self._view(cur)
            reading.distance = grid_distance(view_ref, view_cur)
            reading.extent = grid_extent(view_ref, view_cur, tol)
            broad = reading.distance >= self._mean_bound(noise)
            spread = reading.extent >= self._extent_bound(noise)
            elevated = (broad or spread) and self._step_seen
            if self._epoch_cut and not self.cutting:
                # A cut that persists is a scene change whatever the envelope says: the envelope bounds continuous
                # motion (pulse, scroll), it cannot hide a one-way jump of a scene that is not itself cutting.
                persists = reading.distance >= max(DIST_FLOOR, self.change_k * noise.mean) or reading.extent >= max(
                    EXTENT_FLOOR, self.change_k * noise.extent
                )
                elevated = elevated or persists
            elif self._epoch_cut:
                # A cut of a scene that keeps cutting is explained by its own cadence: only a scene that stays put once the
                # next cut is overdue has changed (whether this very tick looks like a step depends on what the noise
                # window happens to hold, so it must not decide).
                elevated = False
            reading.elevated = elevated
            near = known is not None and (
                reading.distance <= RETURN_RATIO * self._mean_bound(noise)
                and reading.extent <= RETURN_RATIO * self._extent_bound(noise)
            )
        reading.near_reference = near
        if self.reference is not None and len(self.reference) == len(cur):
            self._epoch_samples.append((reading.distance, reading.extent, reading.elevated, (self._t, is_cut) if busy else None))
            del self._epoch_samples[:-EPOCH_SAMPLES]
        self._near_streak = self._near_streak + 1 if near else 0
        reading.near_streak = self._near_streak

        if settled and reading.elevated:
            self._streak += 1
        elif settled or not reading.elevated:
            self._streak = 0
        reading.streak = self._streak
        reading.scene_changed = self._streak >= self.confirm_ticks

        gated = len(self._all_mean) >= self.min_samples and reading.elevated
        if have_pair and learn and not gated:
            self._all_mean.append(consecutive)
            self._all_extent.append(consecutive_extent)
            if quiet and not reading.elevated:
                self._quiet_mean.append(consecutive)
                self._quiet_extent.append(consecutive_extent)
        return reading
