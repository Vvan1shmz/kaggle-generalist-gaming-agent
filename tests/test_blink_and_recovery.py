"""Local blinks are not cuts (F3), single-control pages verify in ordinary menus (O3), a lost game is found again (O2) and the
STUCK ladder is paced (O4)."""

from __future__ import annotations

import collections
import random
import unittest

from agent.launch import SETTLE_TICKS
from agent.play_loop import MAX_STATIC_RETURNS, RETURN_CONFIRM_TICKS, Mode
from agent.scene import SceneTracker
from tests.synthetic import CELLS, W, Sim, flat, living_game, noisy, offset, pattern, rect
from tests.test_animated_menu import textured
from tests.test_transitions_and_cuts import slideshow, run_tracking

SPACE = {"tool": "press_key", "key": "Space"}
CURSOR_SIZES = (1, 3, 6, 12, 18, 24, 40, 60, 100)
BLINK_PERIODS = (3, 4, 5, 6, 7, 8)
BLINK_STEPS = (100, 200, 255)


def blinking(base, cells, period, step, rng, noise=0.002):
    """A menu frame with a cursor of `cells` cells that is `step` levels brighter every other `period` ticks."""

    def frame(i):
        grid = noisy(base, noise, rng)
        if (i // period) % 2 == 0:
            for c in range(cells):
                index = (8 * W + 2 + c) % CELLS
                grid[index] = min(255.0, grid[index] + step)
        return grid

    return frame


def blink_then_launch(seed, cells, period, step, shift=0.05, latency=2):
    rng = random.Random(seed)
    base = textured(seed)
    menu = blinking(base, cells, period, step, rng)
    state = {"t0": None}

    def scene(i, sim):
        attempts = sim.attempts()
        if state["t0"] is None and attempts:
            state["t0"] = attempts[0] + latency
        if state["t0"] is not None and i >= state["t0"]:
            x = (i * 2) % (W - 4)
            return rect(noisy(offset(base, shift), 0.002, rng), x, 5, x + 3, 9, 250)
        return menu(i)

    return Sim(scene)


class BlinkingCursorTest(unittest.TestCase):
    def test_a_blinking_cursor_of_any_size_up_to_a_sixth_of_the_screen_does_not_hide_a_real_launch(self):
        for cells in CURSOR_SIZES:
            for period in BLINK_PERIODS:
                for step in BLINK_STEPS:
                    with self.subTest(cells=cells, period=period, step=step):
                        sim = blink_then_launch(1, cells, period, step)
                        verified, recorded = run_tracking(sim, 220)
                        self.assertTrue(verified, "the real launch was never verified")
                        self.assertTrue(recorded)
                        self.assertNotEqual(sim.loop.mode, Mode.START_MENU, "the loop is still in START_MENU in the running game")
                        self.assertNotIn("Space", sim.loop.memory.game.bad_keys)

    def test_a_blinking_cursor_alone_never_leaves_the_menu(self):
        for cells in (1, 6, 24, 40, 100):
            for period in (3, 5, 8):
                with self.subTest(cells=cells, period=period):
                    rng = random.Random(2)
                    base = textured(2)
                    menu = blinking(base, cells, period, 255, rng)
                    sim = Sim(lambda i, s: menu(i))
                    sim.run(300)
                    self.assertEqual(collections.Counter(sim.modes)[Mode.START_MENU.value], 300)

    def test_a_cursor_flip_is_not_a_cut_and_does_not_make_the_menu_cutting(self):
        for cells in CURSOR_SIZES:
            with self.subTest(cells=cells):
                rng = random.Random(3)
                menu = blinking(textured(3), cells, 5, 255, rng)
                tracker = SceneTracker()
                readings = [tracker.observe(menu(i), quiet=True, learn=True, settled=True, idle=True) for i in range(60)]
                self.assertFalse(any(r.cut for r in readings))
                self.assertFalse(tracker.cutting)

    def test_a_cursor_that_keeps_flipping_is_left_out_of_the_distances(self):
        rng = random.Random(4)
        menu = blinking(textured(4), 100, 4, 255, rng)
        tracker = SceneTracker()
        for i in range(60):
            tracker.observe(menu(i), quiet=True, learn=True, settled=True, idle=True)
        self.assertGreater(tracker.activity_cells, 90)
        self.assertLess(tracker.envelope[0], 0.02)

    def test_a_moving_sprite_does_not_become_an_activity_mask(self):
        rng = random.Random(5)
        base = textured(5)
        tracker = SceneTracker()
        for i in range(60):
            x = (i * 2) % (W - 4)
            tracker.observe(rect(noisy(base, 0.002, rng), x, 5, x + 3, 9, 250), quiet=True, learn=True, settled=True, idle=True)
        self.assertEqual(tracker.activity_cells, 0)

    def test_full_screen_cuts_are_still_cuts_and_never_verify(self):
        for period in range(4, 11):
            with self.subTest(period=period):
                sim = slideshow(1, period=period)
                verified, recorded = run_tracking(sim, 300)
                self.assertFalse(verified)
                self.assertFalse(recorded)
                self.assertEqual(collections.Counter(sim.modes)[Mode.START_MENU.value], 300)

    def test_a_uniform_brightness_step_of_the_whole_screen_is_a_cut(self):
        tracker = SceneTracker()
        rng = random.Random(6)
        base = textured(6)
        frames = [noisy(base, 0.002, rng) for _ in range(12)] + [noisy(offset(base, 0.05), 0.002, rng) for _ in range(3)]
        readings = [tracker.observe(f, quiet=True, learn=True, settled=True, idle=True) for f in frames]
        self.assertTrue(readings[12].cut)


def mild_slideshow(seed, lo, hi, noise=0.002):
    """A menu whose whole screen steps by a small uniform offset at random intervals of lo..hi ticks."""
    rng = random.Random(seed)
    base = textured(seed)
    segments = []
    t = 0
    while t < 480:
        length = rng.randint(lo, hi)
        segments.append((t, t + length, offset(base, rng.choice([-1, 1]) * rng.uniform(0.04, 0.1))))
        t += length

    def scene(i, sim):
        for a, b, image in segments:
            if a <= i < b:
                return noisy(image, noise, rng)
        return noisy(base, noise, rng)

    return Sim(scene)


class RandomSlideshowTest(unittest.TestCase):
    def test_a_menu_that_steps_at_random_intervals_is_never_verified_by_chance_coincidences(self):
        for seed in range(1, 9):
            for lo, hi in ((13, 30),):
                with self.subTest(seed=seed, gaps=(lo, hi)):
                    sim = mild_slideshow(seed, lo, hi)
                    verified, recorded = run_tracking(sim, 400)
                    self.assertFalse(verified)
                    self.assertFalse(recorded)


def static_page_with_responses(responding, noise=0.002, seed=7, swap=False, oneshot=False):
    """A static page after the launch that toggles by +-0.06 (or, with `swap`, swaps the whole image: a cut-like response) on
    every input that touches one of `responding`."""
    rng = random.Random(seed)
    menu = flat(40)

    def keys_of(action):
        if action["tool"] == "press_key":
            return {action.get("key")}
        if action["tool"] == "sequence":
            return {k for step in action["steps"] for k in (step.get("keys") or [])}
        return set()

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 2:
            return noisy(menu, noise, rng)
        moved = sum(1 for j in sim.input_ticks() if j > first and j <= i - 1 and keys_of(sim.actions[j]) & responding)
        if oneshot:
            moved = min(moved, 1)
        if swap:
            return noisy(pattern(41 if moved % 2 else 40), noise, rng)
        page = offset(menu, 0.05)
        return noisy(offset(page, 0.06) if moved % 2 else page, noise, rng)

    return Sim(scene, controls="Arrow keys move. Space jumps.")


class SingleControlPageTest(unittest.TestCase):
    def test_a_static_page_that_answers_to_one_key_verifies_in_an_ordinary_menu(self):
        for keys in ({"ArrowRight"}, {"ArrowUp"}, {"Space"}, {"ArrowLeft", "ArrowRight"}):
            with self.subTest(keys=sorted(keys)):
                sim = static_page_with_responses(keys)
                verified, recorded = run_tracking(sim, 90)
                self.assertTrue(verified)
                self.assertTrue(recorded)
                self.assertNotEqual(sim.loop.mode, Mode.START_MENU)

    def test_a_static_page_whose_one_key_swaps_the_whole_image_verifies_after_a_hold(self):
        for keys, oneshot in (({"ArrowRight"}, False), ({"Space"}, False), ({"ArrowRight"}, True), ({"ArrowUp"}, True)):
            with self.subTest(keys=sorted(keys), oneshot=oneshot):
                sim = static_page_with_responses(keys, swap=True, oneshot=oneshot)
                verified, recorded = run_tracking(sim, 120)
                self.assertTrue(verified)
                self.assertTrue(recorded)

    def test_a_single_cut_like_answer_still_needs_a_quiet_scene_afterwards(self):
        base = textured(8)
        images = [pattern(k) for k in range(6)]
        rng = random.Random(8)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + 2:
                return noisy(images[((i - first) // 14) % 6], 0.002, rng)
            return noisy(base, 0.002, rng)

        sim = Sim(scene)
        verified, recorded = run_tracking(sim, 300)
        self.assertFalse(verified)
        self.assertFalse(recorded)


def lost_game_scene(duration, seed=9, t_back=40, shift=0.05):
    """Menu, a verified launch into a living game, then `duration` ticks that look exactly like the menu, then the game again."""
    rng = random.Random(seed)
    menu = textured(seed)

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 2:
            return noisy(menu, 0.002, rng)
        t = i - (first + 2)
        if t_back <= t < t_back + duration:
            return noisy(menu, 0.002, rng)
        return living_game(i, rng, base=menu, shift=shift)

    return Sim(scene)


class LostGameTest(unittest.TestCase):
    def start_menu_ticks_after(self, sim, tick):
        return sum(1 for i, m in enumerate(sim.modes) if i >= tick and m == Mode.START_MENU.value)

    def test_a_menu_look_alike_of_one_or_two_ticks_is_not_a_return(self):
        self.assertEqual(RETURN_CONFIRM_TICKS, 3, "the documented confirmation: three ticks near the menu")
        for duration in (1, 2):
            with self.subTest(duration=duration):
                sim = lost_game_scene(duration)
                sim.run(160)
                self.assertEqual(self.start_menu_ticks_after(sim, 30), 0)
                self.assertIn(sim.loop.mode, (Mode.SCORE, Mode.EXPLORE, Mode.STUCK))

    def test_a_longer_look_alike_returns_to_the_menu_and_the_launch_is_replayed(self):
        for duration in (3, 5, 8, 12):
            with self.subTest(duration=duration):
                sim = lost_game_scene(duration)
                sim.run(200)
                self.assertGreater(self.start_menu_ticks_after(sim, 30), 0)
                self.assertLessEqual(self.start_menu_ticks_after(sim, 30), 25)
                self.assertIn(sim.loop.mode, (Mode.SCORE, Mode.EXPLORE, Mode.STUCK))
                self.assertTrue(sim.loop._verified_launch)

    def test_a_game_that_comes_back_during_the_re_entry_pause_is_found_again(self):
        # The frame is the menu for exactly RETURN_CONFIRM_TICKS ticks (the loop declares the return), the game is back
        # while the short re-entry pause still runs, so the pause's reference is the game: only the verified menu
        # baseline can tell that the screen is not the menu.
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                sim = lost_game_scene(3, seed=seed)
                sim.run(400)
                self.assertIn(sim.loop.mode, (Mode.SCORE, Mode.EXPLORE, Mode.STUCK))
                self.assertLessEqual(self.start_menu_ticks_after(sim, 30), 25)
                self.assertTrue(sim.loop._verified_launch)

    def test_a_static_page_that_is_not_the_menu_is_not_taken_for_a_running_game(self):
        rng = random.Random(10)
        menu = textured(10)
        other = pattern(33)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            t = i - (first + 2)
            if 40 <= t:
                return noisy(other, 0.002, rng)
            return living_game(i, rng, base=menu, shift=0.05)

        sim = Sim(scene)
        sim.run(300)
        late = sim.modes[200:]
        self.assertGreater(collections.Counter(late)[Mode.START_MENU.value], 0)

    def test_the_menu_baseline_is_taken_from_a_settled_menu_only(self):
        tracker = SceneTracker()
        rng = random.Random(11)
        base = textured(11)
        for i in range(4):
            tracker.observe(noisy(base, 0.002, rng), quiet=True, learn=True, settled=True, idle=True)
        self.assertFalse(tracker.has_baseline)
        for i in range(20):
            tracker.observe(noisy(base, 0.002, rng), quiet=True, learn=True, settled=True, idle=True)
        self.assertTrue(tracker.has_baseline)

    def test_far_and_alive_readings_need_the_scene_to_stay_away_from_the_baseline(self):
        tracker = SceneTracker()
        rng = random.Random(12)
        base = textured(12)
        for i in range(30):
            tracker.observe(noisy(base, 0.002, rng), quiet=True, learn=True, settled=True, idle=True)
        readings = []
        for i in range(10):
            x = (i * 2) % (W - 4)
            game = rect(noisy(offset(base, 0.1), 0.002, rng), x, 5, x + 3, 9, 250)
            readings.append(tracker.observe(game, quiet=True, learn=True, settled=True, idle=True))
        self.assertEqual([r.far_streak for r in readings], list(range(1, 11)))
        self.assertGreaterEqual(readings[-1].far_alive, 3)
        back = tracker.observe(noisy(base, 0.002, rng), quiet=True, learn=True, settled=True, idle=True)
        self.assertEqual((back.far_streak, back.far_alive), (0, 0))


class StuckPacingTest(unittest.TestCase):
    def frozen_game_scene(self):
        rng = random.Random(2)
        menu = flat(40)
        frozen = pattern(5)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            if i < first + 40:
                return living_game(i, rng, base=menu, shift=0.05)
            return noisy(frozen, 0.0, rng)

        return Sim(scene)

    def test_the_ladder_is_one_attempt_per_settle_window_and_pauses_between_rounds(self):
        sim = self.frozen_game_scene()
        sim.step()
        sim.loop._static_returns = MAX_STATIC_RETURNS
        for _ in range(499):
            sim.step()
        ticks = [i for i in sim.input_ticks() if sim.modes[i] == Mode.STUCK.value]
        self.assertGreater(len(ticks), 18, "the ladder runs more than one round")
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        self.assertGreaterEqual(min(gaps), SETTLE_TICKS)
        self.assertGreater(max(gaps), 4 * SETTLE_TICKS, "a pause separates the rounds")
        self.assertLessEqual(len(ticks), 60, "bounded inputs on a frozen screen")


if __name__ == "__main__":
    unittest.main()
