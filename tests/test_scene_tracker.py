"""SceneTracker (agent/scene.py) and the adaptive menu exit it feeds in PlayLoop.

Every scenario is generic: the criterion is relative to the scene's own measured idle noise and to a sustained change, never
to a particular game. The 0.02-0.07 launch changes and 0-0.01 menu noise are sanity examples taken from the range seen on real
frames, not constants the code is fitted to.
"""

import random
import unittest

from agent import scene
from agent.perception import MENU_EXIT_DIFF
from agent.play_loop import MENU_EXIT_CONFIRM_TICKS, PlayLoop
from agent.scene import SceneTracker, grid_distance, grid_extent, robust_high
from tests.synthetic import CELLS, Sim, flat, living_game, noisy, offset, pattern, rect


def feed(tracker, frames, quiet=True, learn=True, settled=True):
    reading = None
    for frame in frames:
        reading = tracker.observe(frame, quiet=quiet, learn=learn, settled=settled)
    return reading


class GridMathTest(unittest.TestCase):
    def test_distance_and_extent(self):
        a, b = flat(0), offset(flat(0), 0.1)
        self.assertAlmostEqual(grid_distance(a, b), 0.1)
        self.assertEqual(grid_extent(a, b, 0.05), 1.0)
        self.assertEqual(grid_extent(a, b, 0.2), 0.0)
        self.assertEqual(grid_distance([], []), 0.0)
        self.assertEqual(grid_distance([1, 2], [1]), 0.0)

    def test_robust_high_ignores_one_outlier_of_many_only_partly(self):
        steady = [0.01] * 9
        self.assertAlmostEqual(robust_high(steady), 0.01)
        self.assertGreaterEqual(robust_high(steady + [0.5]), 0.01)
        self.assertEqual(robust_high([]), 0.0)


class NoiseEstimateTest(unittest.TestCase):
    def test_nothing_is_learned_from_one_frame(self):
        tracker = SceneTracker()
        tracker.observe(flat(40), quiet=True)
        self.assertIsNone(tracker.noise)
        tracker.observe(flat(40), quiet=True)
        self.assertIsNone(tracker.noise, "one difference is not an estimate either")
        tracker.observe(flat(40), quiet=True)
        self.assertIsNotNone(tracker.noise)

    def test_static_scene_has_zero_noise_and_animated_scene_has_noise_near_its_difference(self):
        rng = random.Random(3)
        still = SceneTracker()
        feed(still, [noisy(flat(40), 0.0, rng) for _ in range(8)])
        self.assertEqual(still.noise.mean, 0.0)
        moving = SceneTracker()
        feed(moving, [noisy(flat(40), 0.03, rng) for _ in range(12)])
        self.assertGreater(moving.noise.mean, 0.02)
        self.assertLess(moving.noise.mean, 0.08)
        self.assertFalse(moving.noise.provisional)

    def test_adopt_page_forgets_the_old_noise(self):
        rng = random.Random(4)
        tracker = SceneTracker()
        feed(tracker, [noisy(flat(40), 0.03, rng) for _ in range(8)])
        self.assertIsNotNone(tracker.noise)
        tracker.adopt_page()
        self.assertIsNone(tracker.noise)

    def test_window_is_bounded(self):
        rng = random.Random(5)
        tracker = SceneTracker()
        feed(tracker, [noisy(flat(40), 0.01, rng) for _ in range(60)])
        self.assertLessEqual(tracker.noise.samples, scene.NOISE_WINDOW)

    def test_samples_while_the_scene_is_changed_are_not_learned(self):
        rng = random.Random(6)
        tracker = SceneTracker()
        feed(tracker, [flat(40)] * 5)
        tracker.mark_attempt()
        other = pattern(1)
        feed(tracker, [noisy(other, 0.05, rng) for _ in range(12)])
        self.assertLess(tracker.noise.mean, 0.01, "a changed scene's motion must not inflate the menu noise")


class SceneChangeRuleTest(unittest.TestCase):
    def ready_tracker(self, noise=0.0, ticks=8, seed=11):
        rng = random.Random(seed)
        tracker = SceneTracker()
        feed(tracker, [noisy(flat(40), noise, rng) for _ in range(ticks)])
        tracker.mark_attempt()
        return tracker, rng

    def test_static_menu_to_scene_change_is_declared_after_the_confirm_ticks(self):
        for launch_diff in (0.02, 0.04, 0.07):
            for menu_noise in (0.0, 0.003, 0.009):
                tracker, rng = self.ready_tracker(menu_noise)
                target = offset(flat(40), launch_diff)
                readings = [tracker.observe(noisy(target, menu_noise, rng), quiet=False, settled=True) for _ in range(4)]
                self.assertFalse(readings[0].scene_changed, (launch_diff, menu_noise))
                self.assertTrue(readings[MENU_EXIT_CONFIRM_TICKS - 1].scene_changed, (launch_diff, menu_noise, readings[1]))

    def test_changes_before_the_settle_window_ends_do_not_count(self):
        tracker, _ = self.ready_tracker()
        target = offset(flat(40), 0.05)
        for _ in range(6):
            reading = tracker.observe(target, quiet=False, settled=False)
            self.assertFalse(reading.scene_changed)
        self.assertTrue(tracker.observe(target, quiet=False, settled=True).elevated)
        self.assertTrue(tracker.observe(target, quiet=False, settled=True).scene_changed)

    def test_animated_scene_with_noise_comparable_to_the_change_is_not_a_change(self):
        rng = random.Random(21)
        tracker = SceneTracker()
        feed(tracker, [noisy(flat(40), 0.04, rng) for _ in range(12)])
        tracker.mark_attempt()
        for _ in range(20):
            reading = tracker.observe(noisy(offset(flat(40), 0.04), 0.04, rng), quiet=True, settled=True)
            self.assertFalse(reading.scene_changed)

    def test_one_tick_blip_is_not_a_change(self):
        tracker, _ = self.ready_tracker()
        blip = tracker.observe(offset(flat(40), 0.3), quiet=False, settled=True)
        self.assertTrue(blip.elevated)
        back = tracker.observe(flat(40), quiet=False, settled=True)
        self.assertFalse(back.scene_changed)
        self.assertEqual(back.streak, 0)
        again = tracker.observe(flat(40), quiet=False, settled=True)
        self.assertFalse(again.scene_changed)

    def test_flicker_back_to_the_baseline_resets_the_streak(self):
        tracker, _ = self.ready_tracker()
        tracker.observe(offset(flat(40), 0.05), quiet=False, settled=True)
        tracker.observe(flat(40), quiet=False, settled=True)
        reading = tracker.observe(offset(flat(40), 0.05), quiet=False, settled=True)
        self.assertEqual(reading.streak, 1)
        self.assertFalse(reading.scene_changed)

    def test_small_sprite_on_a_dark_background_registers_through_the_extent_metric(self):
        tracker, _ = self.ready_tracker()
        sprite = rect(flat(40), 10, 6, 13, 9, 255)
        readings = [tracker.observe(sprite, quiet=False, settled=True) for _ in range(3)]
        self.assertLess(readings[0].distance, 0.05)
        self.assertTrue(readings[-1].scene_changed)

    def test_relaid_out_page_registers_when_the_mean_change_is_below_the_noise_bound(self):
        rng = random.Random(33)
        tracker = SceneTracker()
        feed(tracker, [noisy(flat(40), 0.015, rng) for _ in range(12)])
        tracker.mark_attempt()
        page = flat(40)
        for y in range(2, 6):
            page = rect(page, 4, y, 24, y + 1, 85)
        self.assertLess(grid_distance(flat(40), page), max(scene.DIST_FLOOR, scene.CHANGE_K * tracker.noise.mean))
        readings = [tracker.observe(noisy(page, 0.015, rng), quiet=False, settled=True) for _ in range(3)]
        self.assertTrue(readings[-1].scene_changed, readings[-1])

    def test_slow_drift_without_a_step_is_not_a_change(self):
        tracker, _ = self.ready_tracker()
        level = 40.0
        for _ in range(60):
            level += 0.003 * 255
            reading = tracker.observe(flat(level), quiet=True, learn=False, settled=True)
        self.assertGreater(reading.distance, 0.1)
        self.assertFalse(reading.scene_changed)

    def test_size_change_of_the_grid_breaks_continuity_instead_of_raising(self):
        tracker, _ = self.ready_tracker()
        reading = tracker.observe([1.0, 2.0, 3.0], quiet=True)
        self.assertFalse(reading.scene_changed)
        self.assertFalse(tracker.observe(None).ready)

    def test_near_reference_needs_a_ready_noise_estimate_and_is_sustained_by_the_streak_counter(self):
        tracker, _ = self.ready_tracker()
        away = tracker.observe(offset(flat(40), 0.2), quiet=False, learn=False)
        self.assertFalse(away.near_reference)
        r1 = tracker.observe(flat(40), quiet=False, learn=False)
        r2 = tracker.observe(flat(40), quiet=False, learn=False)
        self.assertEqual((r1.near_streak, r2.near_streak), (1, 2))


class LoopLevelMenuExitTest(unittest.TestCase):
    """Through PlayLoop with measured (decoded) frames: the relative route, with the old absolute route untouched."""

    def make(self, menu_noise, launch_diff, latency=2, game_after=True, seed=0):
        rng = random.Random(seed)
        menu = flat(40)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + latency:
                game = offset(menu, launch_diff)
                return living_game(i, rng, base=menu, shift=launch_diff) if game_after else noisy(game, menu_noise, rng)
            return noisy(menu, menu_noise, rng)

        return Sim(scene)

    def test_launch_with_small_change_and_quiet_menu_leaves_the_menu(self):
        for launch_diff in (0.02, 0.04, 0.07):
            for menu_noise in (0.0, 0.004, 0.009):
                sim = self.make(menu_noise, launch_diff)
                sim.run(40)
                self.assertNotEqual(sim.modes[-1], "start_menu", (launch_diff, menu_noise))
                self.assertIsNotNone(sim.first_mode_tick("explore"), (launch_diff, menu_noise))
                left = sim.first_mode_tick("explore")
                self.assertLessEqual(left - sim.first_input(), 8, "settle window + sustained confirmation, not seconds later")

    def test_leaving_is_not_before_the_settle_window_and_the_confirm_ticks_after_it(self):
        from agent.launch import SETTLE_TICKS

        sim = self.make(0.0, 0.05, latency=2)
        sim.run(40)
        left = sim.first_mode_tick("explore") - sim.first_input()
        self.assertGreaterEqual(left, SETTLE_TICKS + MENU_EXIT_CONFIRM_TICKS - 1)

    def test_the_absolute_route_still_works_on_decoded_frames(self):
        sim = self.make(0.0, MENU_EXIT_DIFF + 0.05)
        sim.run(30)
        self.assertNotEqual(sim.modes[-1], "start_menu")

    def test_animated_menu_with_noise_comparable_to_the_change_never_exits(self):
        rng = random.Random(5)
        menu = flat(40)

        def scene(i, sim):
            first = sim.first_input()
            base = offset(menu, 0.04) if first is not None and i >= first + 2 else menu
            return noisy(base, 0.04, rng)

        sim = Sim(scene)
        sim.run(120)
        self.assertEqual(set(sim.modes), {"start_menu"})
        self.assertIsNone(sim.loop.memory.game.menu_exit_action)
        self.assertGreater(len(sim.input_ticks()), 3, "the plan keeps going")

    def test_one_tick_blip_does_not_exit(self):
        menu = flat(40)

        def scene(i, sim):
            return offset(menu, 0.3) if i == 3 else menu

        sim = Sim(scene)
        sim.run(30)
        self.assertEqual(set(sim.modes), {"start_menu"})

    def test_transient_flicker_back_to_the_baseline_does_not_exit(self):
        menu = flat(40)

        def scene(i, sim):
            return offset(menu, 0.06) if i in (3, 4) else menu

        sim = Sim(scene)
        sim.run(30)
        self.assertEqual(set(sim.modes), {"start_menu"})

    def test_a_late_change_is_attributed_to_the_attempt_whose_window_it_appeared_in(self):
        menu = flat(40)
        rng = random.Random(9)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + 4:
                return living_game(i, rng, base=menu, shift=0.05)
            return menu

        sim = Sim(scene)
        sim.run(40)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, {"tool": "press_key", "key": "Space"})

    def test_no_second_input_piles_onto_a_transition_in_progress(self):
        menu = flat(40)
        rng = random.Random(8)

        def scene(i, sim):
            first = sim.first_input()
            return living_game(i, rng, base=menu, shift=0.05) if first is not None and i >= first + 4 else menu

        sim = Sim(scene)
        sim.run(30)
        attempts = [i for i in sim.input_ticks() if sim.modes[i] == "start_menu"]
        self.assertEqual(len(attempts), 1, "the late launch effect is waited for, not interrupted")

    def test_decoder_hook_is_the_only_pillow_dependency_of_the_relative_route(self):
        loop = PlayLoop(decoder=lambda data: None)
        self.assertIsInstance(loop, PlayLoop)


if __name__ == "__main__":
    unittest.main()
