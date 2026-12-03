"""Animated menus are not launches: the idle observation phase, the idle envelope and the life comparison (R2).

Every scenario runs synthetic 32x18 thumbnails through `PlayLoop(decoder=...)`, so it needs no Pillow and passes with and
without it. The grids mirror what an independent checker found failing: a global brightness pulse, a scrolling background,
a slow brightness drift and a blinking block, all on a menu nobody ever launches. Parameters are generic examples (no game
data); what is asserted is relative: the loop stays in START_MENU for the whole run.
"""

import math
import random
import unittest

from agent.launch import IDLE_TICKS, SETTLE_TICKS
from agent.scene import ENV_K, SceneTracker
from tests.synthetic import CELLS, H, W, Sim, flat, living_game, noisy, offset, rect

TICKS = 220


def textured(seed):
    rng = random.Random(seed + 100)
    return [rng.uniform(80, 170) for _ in range(CELLS)]


def menu_run(kind, level, seed=1, period=10, phase=0.0, ticks=TICKS, noise=0.002):
    """A menu that is never launched, animating by itself in the given way; returns the finished Sim."""
    rng = random.Random(seed)
    base = textured(seed)
    texture = [math.sin(2 * math.pi * x / 8.0) * 40 for x in range(W)]

    def scene(i, sim):
        frame = list(base)
        t = i + phase
        if kind == "pulse":
            frame = offset(base, level * math.sin(2 * math.pi * t / period))
        elif kind == "blink":
            if int(t // 3) % 2 == 0:
                frame = rect(base, 0, 0, W, max(1, int(round(level * H))), 250)
        elif kind == "scroll":
            shift = int(level * t)
            frame = [min(255, max(0, base[y * W + x] + texture[(x + shift) % W])) for y in range(H) for x in range(W)]
        elif kind == "drift":
            cycle = 2 * 0.25 / level
            fraction = (t % cycle) / cycle
            frame = offset(base, 0.25 * (fraction * 4 - 1 if fraction < 0.5 else 3 - fraction * 4))
        return noisy(frame, noise, rng)

    sim = Sim(scene)
    sim.run(ticks)
    return sim


def non_menu_ticks(sim):
    return sum(1 for mode in sim.modes if mode != "start_menu")


class IdlePhaseTest(unittest.TestCase):
    def test_nothing_is_sent_before_the_idle_phase_is_over(self):
        sim = Sim(lambda i, s: flat(40))
        sim.run(IDLE_TICKS + 3 * SETTLE_TICKS)
        self.assertEqual(sim.input_ticks()[0], IDLE_TICKS)
        self.assertTrue(all(sim.actions[i] == {"tool": "skip"} for i in range(IDLE_TICKS)))

    def test_the_idle_phase_measures_noise_and_envelope_before_the_first_attempt(self):
        rng = random.Random(3)
        base = textured(3)
        sim = Sim(lambda i, s: noisy(offset(base, 0.04 * math.sin(2 * math.pi * i / 8)), 0.002, rng))
        sim.run(IDLE_TICKS)
        tracker = sim.loop._tracker
        self.assertTrue(tracker.model_valid)
        self.assertGreater(tracker.noise.mean, 0.02, "the pulse's own consecutive differences are the menu's noise")
        self.assertGreater(tracker.envelope[0], 0.03, "...and its reach from a reference is the envelope")

    def test_undecodable_frames_have_nothing_to_observe_and_do_not_wait(self):
        sim = Sim(lambda i, s: [0.0])
        sim.loop._decoder = lambda data: None
        sim.run(3)
        self.assertEqual(sim.input_ticks()[0], 0)

    def test_a_cut_during_the_idle_phase_is_not_a_launch(self):
        menu = flat(40)
        sim = Sim(lambda i, s: offset(menu, 0.2) if i >= 4 else menu)
        sim.run(IDLE_TICKS + 40)
        self.assertEqual(set(sim.modes), {"start_menu"}, "nobody pressed anything: nothing to credit")


class NeverLaunchedMenuTest(unittest.TestCase):
    def assert_stays_in_the_menu(self, sim, label):
        self.assertEqual(non_menu_ticks(sim), 0, label)
        self.assertIsNone(sim.loop.memory.game.menu_exit_action, label)
        self.assertGreaterEqual(len(sim.attempts()), 3, "the candidates keep being tried: " + label)

    def test_global_brightness_pulse(self):
        for amp in (0.01, 0.02, 0.03, 0.05, 0.08):
            for period in (4, 6, 10, 20, 40):
                for phase in (0.0, period / 3.0):
                    with self.subTest(amp=amp, period=period, phase=phase):
                        self.assert_stays_in_the_menu(menu_run("pulse", amp, period=period, phase=phase), "pulse")

    def test_slow_pulse_longer_than_the_idle_window(self):
        for period in (80, 160):
            for phase in (0.0, period / 4.0, period / 2.0):
                with self.subTest(period=period, phase=phase):
                    self.assert_stays_in_the_menu(menu_run("pulse", 0.06, period=period, phase=phase, ticks=260), "slow pulse")

    def test_scrolling_background(self):
        for speed in (1, 2, 3):
            with self.subTest(speed=speed):
                self.assert_stays_in_the_menu(menu_run("scroll", speed), "scroll")

    def test_slow_brightness_drift(self):
        for step in (0.004, 0.008, 0.016):
            with self.subTest(step=step):
                self.assert_stays_in_the_menu(menu_run("drift", step), "drift")

    def test_blinking_block(self):
        for fraction in (0.005, 0.02, 0.05, 0.2):
            with self.subTest(fraction=fraction):
                self.assert_stays_in_the_menu(menu_run("blink", fraction), "blink")

    def test_per_cell_flicker_and_static_noise(self):
        for noise in (0.0, 0.01, 0.05):
            with self.subTest(noise=noise):
                self.assert_stays_in_the_menu(menu_run("none", 0, noise=noise), "noise")

    def test_a_menu_that_toggles_between_two_offsets_every_6_seconds_is_never_committed_as_a_launch(self):
        """Slow square-wave toggling of a whole-screen offset (period 60 ticks). Full-screen slideshows with periods
        4-30 ticks, which used to be verified, are covered by tests/test_transitions_and_cuts.py."""
        base = textured(5)
        for phase in (0, 7, 19):
            rng = random.Random(phase)
            with self.subTest(phase=phase):
                sim = Sim(lambda i, s: noisy(offset(base, 0.05 if ((i + phase) // 30) % 2 else 0.0), 0.002, rng))
                sim.run(300)
                self.assertIsNone(sim.loop.memory.game.menu_exit_action)
                self.assertFalse(sim.loop._verified_launch)


class RealLaunchStillExitsTest(unittest.TestCase):
    def launch_scene(self, n, c, seed, latency=2, animated_after=True):
        rng = random.Random(seed)
        base = textured(seed)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + latency:
                frame = noisy(offset(base, c), n, rng)
                if animated_after:
                    x = (i * 2) % (W - 4)
                    frame = rect(frame, x, 5, x + 3, 9, 250)
                return frame
            return noisy(base, n, rng)

        return Sim(scene)

    def test_static_menu_launch_grid_exits_about_three_ticks_after_the_change(self):
        for noise in (0.0, 0.002, 0.005, 0.01):
            for change in (0.015, 0.03, 0.06, 0.12, 0.3):
                if noise == 0.01 and change == 0.015:
                    continue
                for seed in (1, 2):
                    with self.subTest(noise=noise, change=change, seed=seed):
                        sim = self.launch_scene(noise, change, seed)
                        sim.run(80)
                        left = sim.first_mode_tick("explore")
                        self.assertIsNotNone(left)
                        self.assertLessEqual(left - (sim.first_input() + 2), 4)
                        self.assertTrue(sim.loop._verified_launch or sim.loop._tentative is not None)

    def test_pure_static_offset_launch_with_a_change_above_the_noise_bound(self):
        for noise in (0.0, 0.002, 0.005, 0.01):
            for change in (0.03, 0.12):
                with self.subTest(noise=noise, change=change):
                    sim = self.launch_scene(noise, change, 3, animated_after=False)
                    sim.run(60)
                    self.assertLessEqual(sim.first_mode_tick("explore") - (sim.first_input() + 2), 4)

    def test_a_cut_on_top_of_a_pulsing_menu_that_is_larger_than_its_envelope_exits_and_verifies(self):
        rng = random.Random(8)
        base = textured(8)

        def scene(i, sim):
            pulse = offset(base, 0.03 * math.sin(2 * math.pi * i / 10))
            first = sim.first_input()
            if first is not None and i >= first + 2:
                return living_game(i, rng, base=pulse, shift=0.12)
            return noisy(pulse, 0.002, rng)

        sim = Sim(scene)
        sim.run(80)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, {"tool": "press_key", "key": "Space"})
        self.assertTrue(sim.loop._verified_launch)

    def test_an_animation_that_already_ran_before_the_attempt_is_not_life(self):
        """The menu has a moving sprite. A static-looking different page that keeps the same sprite moving is a cut
        but not life: it must not be verified from the animation alone and must not be recorded as the launch."""
        rng = random.Random(9)
        base = textured(9)

        def sprite(frame, i):
            x = (i * 2) % (W - 4)
            return rect(frame, x, 5, x + 3, 9, 250)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + 2:
                return sprite(noisy(offset(base, 0.12), 0.002, rng), i)
            return sprite(noisy(base, 0.002, rng), i)

        sim = Sim(scene)
        sim.run(200)
        self.assertIsNone(sim.loop.memory.game.menu_exit_action)
        self.assertFalse(sim.loop._verified_launch)
        self.assertIn("Space", sim.loop.memory.game.bad_keys, "the candidate is recorded as an unverified launch")


class TrackerEnvelopeTest(unittest.TestCase):
    def pulse_frames(self, amp, period, count, base=None, rng=None):
        base = base if base is not None else flat(100)
        rng = rng or random.Random(1)
        return [noisy(offset(base, amp * math.sin(2 * math.pi * i / period)), 0.002, rng) for i in range(count)]

    def feed_idle(self, tracker, frames):
        for frame in frames:
            tracker.observe(frame, quiet=True, learn=True, settled=True, idle=True)

    def test_idle_samples_build_the_envelope_and_never_declare_a_change(self):
        tracker = SceneTracker()
        frames = self.pulse_frames(0.06, 12, 40)
        readings = [tracker.observe(f, quiet=True, learn=True, settled=True, idle=True) for f in frames]
        self.assertFalse(any(r.scene_changed or r.elevated for r in readings))
        self.assertGreater(tracker.envelope[0], 0.05)

    def test_change_within_the_envelope_is_not_a_scene_change_but_a_larger_one_is(self):
        tracker = SceneTracker()
        base = flat(100)
        self.feed_idle(tracker, self.pulse_frames(0.05, 10, 30, base))
        tracker.mark_attempt()
        inside = [tracker.observe(offset(base, 0.06), quiet=False, settled=True) for _ in range(4)]
        self.assertFalse(any(r.scene_changed for r in inside), "0.06 is within 2 x the 0.05 envelope")
        tracker.mark_attempt()
        outside = [tracker.observe(offset(base, 0.2), quiet=False, settled=True) for _ in range(4)]
        self.assertTrue(outside[-1].scene_changed)
        self.assertGreaterEqual(ENV_K, 1.5)

    def test_failed_attempt_samples_that_looked_like_no_change_extend_the_envelope(self):
        tracker = SceneTracker()
        base = flat(100)
        self.feed_idle(tracker, [noisy(base, 0.002, random.Random(i)) for i in range(12)])
        before = tracker.envelope[0]
        tracker.mark_attempt()
        for level in (0.004, 0.006, 0.005):
            tracker.observe(offset(base, level), quiet=False, settled=True)
        tracker.accept_epoch(proven_menu=False)
        self.assertGreater(tracker.envelope[0], before)

    def test_samples_that_looked_like_a_change_are_kept_out_unless_proven_menu(self):
        tracker = SceneTracker()
        base = flat(100)
        self.feed_idle(tracker, [noisy(base, 0.002, random.Random(i)) for i in range(12)])
        tracker.mark_attempt()
        for _ in range(4):
            tracker.observe(offset(base, 0.2), quiet=False, settled=True)
        before = tracker.envelope[0]
        tracker.accept_epoch(proven_menu=False)
        self.assertEqual(tracker.envelope[0], before)
        for _ in range(4):
            tracker.observe(offset(base, 0.2), quiet=False, settled=True)
        tracker.accept_epoch(proven_menu=True)
        self.assertGreater(tracker.envelope[0], 0.15)

    def test_adopt_page_forgets_the_envelope_and_rebase_keeps_it(self):
        tracker = SceneTracker()
        self.feed_idle(tracker, self.pulse_frames(0.05, 10, 30))
        envelope = tracker.envelope
        tracker.rebase()
        self.assertEqual(tracker.envelope, envelope)
        self.assertIsNotNone(tracker.reference)
        self.assertTrue(tracker.model_valid)
        tracker.adopt_page()
        self.assertEqual(tracker.envelope, (0.0, 0.0))

    def test_explained_marks_differences_the_menu_makes_by_itself(self):
        tracker = SceneTracker()
        frames = self.pulse_frames(0.08, 4, 30)
        readings = [tracker.observe(f, quiet=True, learn=True, settled=True, idle=True) for f in frames]
        self.assertTrue(readings[-1].explained)
        cut = tracker.observe(offset(frames[-1], 0.5), quiet=False, learn=False, settled=True)
        self.assertFalse(cut.explained)


if __name__ == "__main__":
    unittest.main()
