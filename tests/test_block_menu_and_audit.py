"""F4: a menu whose central block swaps images by itself (a partial-screen carousel), and the control-evidence audit.

The block is 10 - 80 % of the screen and ignores every input. Large blocks are cuts (`BLOCK_SHARE`) and keep the menu cutting;
small ones look like a launch with a small animated region, so the launch is provisional until a control answers repeatedly
(`AUDIT_*` in agent/play_loop.py). A game that answers, or one in constant motion, must not be withdrawn.
"""

from __future__ import annotations

import collections
import random
import unittest

from agent.play_loop import (
    AUDIT_BURSTS,
    AUDIT_CONSTANT_SHARE,
    AUDIT_TRIAL_S,
    AUDIT_WINDOW_S,
    Mode,
)
from agent.scene import BLOCK_SHARE, SceneTracker
from tests.synthetic import CELLS, H, W, Sim, living_game, noisy, offset, pattern
from tests.test_animated_menu import textured

TICK_S = 0.2


def block_cells(share):
    n = int(share * CELLS)
    rows = max(1, round(n / W))
    y0 = (H - rows) // 2
    return [y * W + x for y in range(y0, min(H, y0 + rows)) for x in range(W)]


def block_menu(seed, share, period, images=None, noise=0.002):
    """A static textured menu whose central block shows another image every `period` ticks (never repeating, or `images` long)."""
    rng = random.Random(seed)
    base = textured(seed + 500)
    cells = block_cells(share)

    def scene(i, sim):
        grid = noisy(base, noise, rng)
        step = i // period if images is None else (i // period) % images
        image = pattern(seed * 100 + step)
        for c in cells:
            grid[c] = image[c]
        return grid

    return Sim(scene)


def run_counting(sim, ticks):
    """(launches verified at any time, ticks outside START_MENU, tick of the first verification)."""
    seen = {"n": 0, "first": None}
    original = sim.loop._verify_launch

    def counting(*args, **kwargs):
        seen["n"] += 1
        if seen["first"] is None:
            seen["first"] = len(sim.modes)
        return original(*args, **kwargs)

    sim.loop._verify_launch = counting
    sim.run(ticks)
    outside = sum(1 for m in sim.modes if m != Mode.START_MENU.value)
    return seen["n"], outside, seen["first"]


class BlockCutTest(unittest.TestCase):
    def test_a_replaced_block_of_a_fifth_of_the_screen_or_more_is_a_cut(self):
        for share in (0.25, 0.4, 0.8):
            with self.subTest(share=share):
                rng = random.Random(4)
                base = textured(4)
                cells = block_cells(share)
                other = pattern(44)
                tracker = SceneTracker()
                frames = [noisy(base, 0.002, rng) for _ in range(12)]
                swapped = noisy(base, 0.002, rng)
                for c in cells:
                    swapped[c] = other[c]
                frames += [swapped] * 3
                readings = [tracker.observe(f, quiet=True, learn=True, settled=True, idle=True) for f in frames]
                self.assertTrue(readings[12].cut)

    def test_a_cursor_below_the_block_share_is_not_a_cut_however_bright_it_flips(self):
        self.assertAlmostEqual(BLOCK_SHARE, 0.2)
        for cells_count in (1, 12, 40, int(0.15 * CELLS)):
            with self.subTest(cells=cells_count):
                rng = random.Random(5)
                base = textured(5)
                tracker = SceneTracker()
                readings = []
                for i in range(30):
                    grid = noisy(base, 0.002, rng)
                    if (i // 4) % 2 == 0:
                        for c in range(cells_count):
                            grid[(8 * W + 2 + c) % CELLS] = 255.0
                    readings.append(tracker.observe(grid, quiet=True, learn=True, settled=True, idle=True))
                self.assertFalse(any(r.cut for r in readings))


class MaskLifetimeTest(unittest.TestCase):
    def test_a_new_menu_page_forgets_the_activity_mask_of_the_old_one(self):
        rng = random.Random(1)
        base = textured(1)
        tracker = SceneTracker()
        for i in range(40):
            grid = noisy(base, 0.002, rng)
            if (i // 4) % 2 == 0:
                for c in range(30):
                    grid[8 * W + 2 + c] = 255.0
            tracker.observe(grid, quiet=True, learn=True, settled=True, idle=True)
        self.assertEqual(tracker.activity_cells, 30)
        tracker.adopt_page()
        self.assertEqual(tracker.activity_cells, 0)


class PartialScreenCarouselTest(unittest.TestCase):
    SHARES = (0.1, 0.2, 0.3, 0.4, 0.5, 0.8)
    PERIODS = (6, 8, 12, 15, 20)

    def test_a_block_that_swaps_by_itself_never_ends_as_a_verified_launch(self):
        for share in self.SHARES:
            for period in self.PERIODS:
                for seed in (1, 2):
                    with self.subTest(share=share, period=period, seed=seed):
                        sim = block_menu(seed, share, period)
                        launches, outside, _ = run_counting(sim, 600)
                        self.assertFalse(sim.loop._verified_launch, "a carousel is not a game")
                        self.assertIsNone(sim.loop.memory.game.menu_exit_action)
                        self.assertLessEqual(outside, 420, "bounded: a few launches cost a few windows each, not the run")
                        if share >= 0.4:
                            self.assertEqual(launches, 0, "a block of 40 % or more is a cut: no launch ever verifies")
                            self.assertLessEqual(outside, 60)

    def test_the_same_with_a_carousel_of_eight_images_that_repeat(self):
        for share in (0.1, 0.3, 0.6):
            for period in (6, 12):
                with self.subTest(share=share, period=period):
                    sim = block_menu(3, share, period, images=8)
                    run_counting(sim, 600)
                    self.assertFalse(sim.loop._verified_launch)
                    self.assertLessEqual(sum(1 for m in sim.modes if m != Mode.START_MENU.value), 420)

    def test_a_withdrawn_launch_is_forgotten_and_its_key_is_not_pressed_again(self):
        sim = block_menu(1, 0.1, 12)
        launches, outside, first = run_counting(sim, 600)
        self.assertGreaterEqual(launches, 1, "the small block is taken for a launch first")
        game = sim.loop.memory.game
        self.assertIn("Space", game.bad_keys)
        self.assertIsNone(game.menu_exit_action)
        self.assertFalse(sim.loop._verified_launch)
        withdrawn = next(
            (i for i in range(first, len(sim.modes)) if sim.modes[i] == Mode.START_MENU.value), None
        )
        self.assertIsNotNone(withdrawn)
        self.assertLessEqual((withdrawn - first) * TICK_S, AUDIT_WINDOW_S + 5.0, "the audit window bounds the wait")
        later = [sim.actions[i] for i in sim.attempts() if i > withdrawn + 1]
        self.assertGreaterEqual(len(later), 3)
        self.assertTrue(all(a.get("key") != "Space" for a in later[:3]), "the next candidates come first: a key judged bad waits")

    def test_the_audit_does_not_loop_quickly_on_a_menu_that_keeps_moving(self):
        sim = block_menu(2, 0.2, 8)
        launches, _, _ = run_counting(sim, 600)
        self.assertLessEqual(launches, 8, "each withdrawn launch costs a window and a cooldown; the labels run out")
        starts = [i for i in range(1, len(sim.modes)) if sim.modes[i - 1] == "start_menu" and sim.modes[i] != "start_menu"]
        self.assertTrue(all(b - a >= 40 for a, b in zip(starts, starts[1:])), starts)


class ControlEvidenceAuditTest(unittest.TestCase):
    """A launch verified by life alone stays provisional; real games with any answer or constant motion are untouched."""

    def responsive_game(self, seed, period=25):
        """A game that is still, moves by itself every `period` ticks and jumps whenever any key is pressed."""
        rng = random.Random(seed)
        base = textured(seed)
        state = {"t0": None}

        def scene(i, sim):
            attempts = sim.attempts()
            if state["t0"] is None and attempts:
                state["t0"] = attempts[0] + 2
            if state["t0"] is None or i < state["t0"]:
                return noisy(base, 0.002, rng)
            grid = noisy(offset(base, 0.05), 0.002, rng)
            presses = sum(1 for k in sim.input_ticks() if k <= i - 1)
            x = ((presses * 5) + (i // period) * 7) % (W - 5)
            for dy in range(5, 10):
                for dx in range(4):
                    grid[dy * W + x + dx] = 250.0
            return grid

        return Sim(scene)

    def test_a_game_that_answers_its_controls_stays_verified(self):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                sim = self.responsive_game(seed)
                run_counting(sim, 400)
                game = sim.loop.memory.game
                self.assertTrue(sim.loop._verified_launch)
                self.assertNotIn("Space", game.bad_keys)
                self.assertIsNotNone(game.menu_exit_action)
                self.assertNotEqual(sim.loop.mode, Mode.START_MENU)

    def carousel_game_with_a_flash(self, seed, period=12):
        """The 10 % carousel, plus a persistent change when the launch works and a one-tick flash for every later press."""
        rng = random.Random(seed)
        base = textured(seed + 500)
        cells = block_cells(0.1)

        def scene(i, sim):
            first = sim.first_input()
            launched = first is not None and i >= first + 2
            grid = noisy(offset(base, 0.05) if launched else base, 0.002, rng)
            image = pattern(seed * 100 + i // period)
            for c in cells:
                grid[c] = image[c]
            if launched and (i - 1) in set(sim.input_ticks()) and i - 1 > first + 16:
                for dy in range(1, 5):
                    for dx in range(W // 2):
                        grid[dy * W + 2 + dx] = 255.0
            return grid

        return Sim(scene)

    def test_a_launch_whose_control_answers_stays_verified_where_the_bare_carousel_is_withdrawn(self):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                sim = self.carousel_game_with_a_flash(seed)
                tried = []
                original = sim.loop._audit_step

                def watching(perception):
                    original(perception)
                    tried.extend(label for label in sim.loop._audit_tried if label not in tried)

                sim.loop._audit_step = watching
                run_counting(sim, 400)
                game = sim.loop.memory.game
                self.assertTrue(sim.loop._verified_launch)
                self.assertNotIn("Space", game.bad_keys)
                self.assertIsNotNone(game.menu_exit_action)
                self.assertIsNone(sim.loop._audit, "the audit ended with the evidence")
                self.assertTrue(tried, "the trial presses were spent")
                self.assertFalse(sim.loop._unresponsive_page)

    def test_a_game_in_constant_motion_is_never_withdrawn_and_spends_no_trial(self):
        for seed in (1, 2):
            with self.subTest(seed=seed):
                rng = random.Random(seed)
                menu = textured(seed)
                state = {"t0": None}

                def scene(i, sim):
                    attempts = sim.attempts()
                    if state["t0"] is None and attempts:
                        state["t0"] = attempts[0] + 2
                    if state["t0"] is None or i < state["t0"]:
                        return noisy(menu, 0.002, rng)
                    return living_game(i, rng, base=menu, shift=0.05)

                sim = Sim(scene)
                tried = []
                original = sim.loop._audit_step

                def watching(perception):
                    original(perception)
                    tried.extend(sim.loop._audit_tried)

                sim.loop._audit_step = watching
                sim.run(300)
                self.assertTrue(sim.loop._verified_launch)
                self.assertNotIn("Space", sim.loop.memory.game.bad_keys)
                self.assertEqual(tried, [], "a screen that moves on nearly every tick cannot be judged: no trial presses")
                self.assertNotIn(Mode.START_MENU.value, sim.modes[40:])

    def test_a_game_that_moves_then_stops_is_a_game_over_not_a_withdrawn_launch(self):
        rng = random.Random(13)
        menu = textured(13)
        over = pattern(9)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            if i >= first + 30:
                return noisy(over, 0.0, rng)
            return living_game(i, rng, base=menu, shift=0.05)

        sim = Sim(scene)
        sim.run(160)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, {"tool": "press_key", "key": "Space"})
        self.assertNotIn("Space", sim.loop.memory.game.bad_keys)

    def test_an_unreliable_stretch_voids_a_trial(self):
        for seed in (1, 2):
            with self.subTest(seed=seed):
                sim = self.carousel_game_with_a_flash(seed, period=5)
                for _ in range(200):
                    sim.step()
                    if sim.loop._trial is not None:
                        break
                self.assertIsNotNone(sim.loop._trial, "a trial is running")
                self.assertGreaterEqual(sim.loop._audit_alive, 3, "the screen has shown its events")
                sim.loop._decoder = lambda data: None
                sim.run(40)
                self.assertNotIn("Space", sim.loop.memory.game.bad_keys)
                self.assertFalse(sim.loop._unresponsive_page)

    def test_the_constants_leave_room_for_the_documented_behaviour(self):
        self.assertEqual(AUDIT_WINDOW_S, 20.0)
        self.assertEqual(AUDIT_TRIAL_S, 5.0)
        self.assertEqual(AUDIT_BURSTS, 3)
        self.assertAlmostEqual(AUDIT_CONSTANT_SHARE, 0.4)
        self.assertLess(AUDIT_TRIAL_S, AUDIT_WINDOW_S)


if __name__ == "__main__":
    unittest.main()
