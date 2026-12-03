"""Menus that cut, fade or load: transitions inside the idle phase (F1) and slideshow-like menus (F2).

Black/loading frames and fade-ins right after the menu appears must not poison the idle model (the first real launch
must still be recognised); a menu that keeps cutting to other full-screen images must never be committed as a launch.
"""

from __future__ import annotations

import collections
import random
import unittest

from agent.scene import SceneTracker
from agent.play_loop import Mode
from tests.synthetic import CELLS, W, Sim, flat, noisy, offset, pattern, rect
from tests.test_animated_menu import textured

SHIFTS = (0.03, 0.06, 0.12, 0.2)


def run_tracking(sim, ticks):
    """Run the sim and report whether the loop ever held a verified launch or recorded a menu exit."""
    ever_verified = False
    ever_recorded = False
    for _ in range(ticks):
        sim.step()
        ever_verified = ever_verified or sim.loop._verified_launch
        ever_recorded = ever_recorded or sim.loop.memory.game.menu_exit_action is not None
    return ever_verified, ever_recorded


def intro_then_launch(seed, kind, length, shift, latency=2, noise=0.002):
    """A static menu that starts with `length` ticks of black frames / a fade-in, then a real launch into a game."""
    rng = random.Random(seed)
    base = textured(seed)
    state = {"t0": None}

    def scene(i, sim):
        attempts = sim.attempts()
        if state["t0"] is None and attempts:
            state["t0"] = attempts[0] + latency
        if state["t0"] is not None and i >= state["t0"]:
            frame = noisy(offset(base, shift), noise, rng)
            x = (i * 2) % (W - 4)
            return rect(frame, x, 5, x + 3, 9, 250)
        if kind == "black" and i < length:
            return noisy(flat(0), 0.001, rng)
        if kind == "fade" and i < length:
            return noisy([c * (i + 1) / length for c in base], noise, rng)
        return noisy(base, noise, rng)

    return Sim(scene)


class TransitionInsideTheIdlePhaseTest(unittest.TestCase):
    def assert_first_launch_is_recognised(self, kind, length, shift, seed):
        sim = intro_then_launch(seed, kind, length, shift)
        sim.run(120)
        attempts = sim.attempts()
        self.assertTrue(attempts, "the loop must try to leave the menu")
        left = sim.first_mode_tick(Mode.EXPLORE.value)
        self.assertIsNotNone(left, "the launch at the first attempt was missed (%s %d shift %s)" % (kind, length, shift))
        self.assertLessEqual(left - attempts[0], 8)
        self.assertTrue(sim.loop._verified_launch)
        self.assertIsNotNone(sim.loop.memory.game.menu_exit_action)

    def test_black_or_loading_frames_inside_the_idle_phase_do_not_hide_the_first_launch(self):
        for length in (3, 6, 9):
            for shift in SHIFTS:
                for seed in (1, 2):
                    with self.subTest(kind="black", length=length, shift=shift, seed=seed):
                        self.assert_first_launch_is_recognised("black", length, shift, seed)

    def test_a_menu_fading_in_during_the_idle_phase_does_not_hide_the_first_launch(self):
        for length in (4, 8, 12):
            for shift in SHIFTS:
                for seed in (1, 2):
                    with self.subTest(kind="fade", length=length, shift=shift, seed=seed):
                        self.assert_first_launch_is_recognised("fade", length, shift, seed)

    def test_the_idle_phase_waits_for_the_transition_to_settle_but_is_bounded(self):
        sim = intro_then_launch(1, "black", 9, 0.1)
        sim.run(6)
        self.assertEqual(sim.attempts(), [])
        sim = Sim(lambda i, s: pattern(i % 2 + 1))
        sim.run(120)
        first = sim.first_input()
        self.assertIsNotNone(first)
        self.assertLessEqual(first, 45)

    def test_a_lone_cut_long_after_the_idle_phase_is_remembered_but_does_not_stop_a_real_launch(self):
        rng = random.Random(3)
        base = textured(3)
        other = pattern(9)
        state = {"t0": None}

        def scene(i, sim):
            attempts = sim.attempts()
            if state["t0"] is None and attempts and i >= attempts[0] + 2:
                state["t0"] = attempts[0] + 2
            if state["t0"] is not None and i >= state["t0"]:
                x = (i * 2) % (W - 4)
                return rect(noisy(offset(base, 0.1), 0.002, rng), x, 5, x + 3, 9, 250)
            return noisy(other if 13 <= i < 16 else base, 0.002, rng)

        sim = Sim(scene)
        sim.run(120)
        self.assertTrue(sim.loop._verified_launch)


class TrackerTransitionTest(unittest.TestCase):
    def feed(self, tracker, frames, **kw):
        kw.setdefault("quiet", True)
        kw.setdefault("learn", True)
        kw.setdefault("settled", True)
        kw.setdefault("idle", True)
        return [tracker.observe(f, **kw) for f in frames]

    def test_a_single_transition_marks_cut_and_is_not_ready_until_quiet(self):
        tracker = SceneTracker()
        rng = random.Random(1)
        base = textured(1)
        self.feed(tracker, [noisy(base, 0.002, rng) for _ in range(6)])
        self.assertTrue(tracker.idle_ready())
        readings = self.feed(tracker, [noisy(flat(0), 0.001, rng) for _ in range(3)] + [noisy(base, 0.002, rng)])
        self.assertTrue(readings[0].cut and readings[0].cut_start)
        self.assertFalse(readings[1].cut_start)
        self.assertFalse(tracker.idle_ready())
        self.feed(tracker, [noisy(base, 0.002, rng) for _ in range(14)])
        self.assertTrue(tracker.idle_ready())

    def test_the_envelope_is_forgotten_once_an_isolated_transition_has_settled(self):
        tracker = SceneTracker()
        rng = random.Random(2)
        base = textured(2)
        self.feed(tracker, [noisy(base, 0.002, rng) for _ in range(6)])
        self.feed(tracker, [noisy(flat(0), 0.001, rng) for _ in range(3)] + [noisy(base, 0.002, rng) for _ in range(30)])
        self.assertLess(tracker.envelope[0], 0.05)

    def test_repeated_cuts_make_the_scene_a_cutting_menu_with_a_period(self):
        tracker = SceneTracker()
        rng = random.Random(3)
        images = [pattern(k) for k in range(8)]
        frames = [noisy(images[(i // 6) % len(images)], 0.002, rng) for i in range(42)]
        self.feed(tracker, frames)
        self.assertTrue(tracker.cutting)
        self.assertFalse(tracker.idle_ready())
        self.assertAlmostEqual(tracker.cut_period, 6, delta=1.5)
        self.assertIsNone(tracker.prior_gap(), "no attempt, so no cut to be compared with the earlier cadence")
        tracker.mark_attempt()
        tracker.observe(noisy(pattern(99), 0.002, rng), quiet=False, settled=True)
        self.assertAlmostEqual(tracker.prior_gap(), 6, delta=1.5)

    def test_a_pulse_is_busy_but_never_a_cut(self):
        tracker = SceneTracker()
        rng = random.Random(4)
        base = flat(100)
        import math

        frames = [noisy(offset(base, 0.06 * math.sin(2 * math.pi * i / 10)), 0.002, rng) for i in range(60)]
        readings = self.feed(tracker, frames)
        self.assertFalse(any(r.cut for r in readings[10:]))
        self.assertFalse(tracker.cutting)

    def test_a_cut_that_persists_is_a_scene_change_even_with_a_stale_large_envelope(self):
        tracker = SceneTracker()
        rng = random.Random(5)
        base = flat(100)
        import math

        self.feed(tracker, [noisy(offset(base, 0.08 * math.sin(2 * math.pi * i / 12)), 0.002, rng) for i in range(40)])
        tracker.mark_attempt()
        readings = [tracker.observe(noisy(offset(base, 0.25), 0.002, rng), quiet=False, settled=True) for _ in range(6)]
        self.assertTrue(readings[-1].scene_changed)

    def test_active_honours_the_envelope(self):
        tracker = SceneTracker()
        rng = random.Random(6)
        base = flat(100)
        import math

        self.feed(tracker, [noisy(offset(base, 0.08 * math.sin(2 * math.pi * i / 6)), 0.002, rng) for i in range(40)])
        probe = tracker.observe(noisy(offset(base, 0.03), 0.002, rng), quiet=False, settled=True)
        self.assertFalse(probe.active)


def slideshow(seed, period=None, bounds=None, noise=0.002):
    rng = random.Random(seed)
    base = textured(seed)
    segments = []
    t = 0
    k = 0
    while t < 480:
        length = rng.randint(*bounds) if bounds else period
        segments.append((t, t + length, pattern(seed * 31 + k)))
        t += length
        k += 1

    def scene(i, sim):
        for a, b, image in segments:
            if a <= i < b:
                return noisy(image, noise, rng)
        return noisy(base, noise, rng)

    return Sim(scene)


class CuttingMenuTest(unittest.TestCase):
    TICKS = 400

    def assert_never_launched(self, sim, label, ends_in_menu=True):
        verified, recorded = run_tracking(sim, self.TICKS)
        self.assertFalse(verified, "%s: a slideshow menu was verified as a launch" % label)
        self.assertFalse(recorded, "%s: a slideshow cut was recorded as the menu exit" % label)
        if ends_in_menu:
            self.assertEqual(sim.loop.mode, Mode.START_MENU, "%s: ended in %s" % (label, sim.loop.mode))
        self.assertLessEqual(len(sim.input_ticks()), 90, "%s: input rate not bounded" % label)

    def test_periodic_full_screen_cuts_are_never_verified_as_a_launch(self):
        for period in (4, 5, 6, 8, 10, 12, 16, 20):
            for seed in (1, 2, 3):
                with self.subTest(period=period, seed=seed):
                    self.assert_never_launched(slideshow(seed, period=period), "P=%d" % period)

    def test_random_cuts_between_4_and_12_ticks_are_never_verified_as_a_launch(self):
        for seed in range(1, 6):
            with self.subTest(seed=seed):
                self.assert_never_launched(slideshow(seed, bounds=(4, 12)), "random 4-12")

    def test_random_cuts_between_13_and_30_ticks_are_never_verified_as_a_launch(self):
        for seed in range(1, 6):
            with self.subTest(seed=seed):
                self.assert_never_launched(slideshow(seed, bounds=(13, 30)), "random 13-30", ends_in_menu=False)

    def test_fast_slideshows_do_not_leave_the_menu_at_all(self):
        for period in (4, 5, 6, 8, 10):
            with self.subTest(period=period):
                sim = slideshow(1, period=period)
                sim.run(self.TICKS)
                histogram = collections.Counter(sim.modes)
                self.assertEqual(histogram[Mode.START_MENU.value], self.TICKS)

    def test_a_menu_that_stopped_cutting_still_lets_a_real_launch_verify(self):
        rng = random.Random(8)
        base = textured(8)
        images = [pattern(k) for k in range(4)]
        state = {"t0": None}

        def scene(i, sim):
            attempts = sim.attempts()
            if state["t0"] is None and attempts:
                state["t0"] = attempts[0] + 2
            if state["t0"] is not None and i >= state["t0"]:
                x = (i * 2) % (W - 4)
                return rect(noisy(offset(base, 0.1), 0.002, rng), x, 5, x + 3, 9, 250)
            if i < 18:
                return noisy(images[(i // 6) % 4], 0.002, rng)
            return noisy(base, 0.002, rng)

        sim = Sim(scene)
        sim.run(160)
        self.assertTrue(sim.loop._verified_launch)


class ControlKeysTest(unittest.TestCase):
    def test_space_is_never_good_and_bad_at_the_same_time(self):
        for seed in (1, 2):
            rng = random.Random(seed)
            base = textured(seed)
            state = {"t0": None}

            def scene(i, sim):
                attempts = sim.attempts()
                if state["t0"] is None and attempts:
                    state["t0"] = attempts[0] + 2
                if state["t0"] is not None and i >= state["t0"]:
                    x = (i * 2) % (W - 4)
                    return rect(noisy(offset(base, 0.1), 0.002, rng), x, 5, x + 3, 9, 250)
                return noisy(base, 0.002, rng)

            sim = Sim(scene)
            sim.run(150)
            game = sim.loop.memory.game
            both = set(game.good_keys) & set(game.bad_keys)
            self.assertFalse(both, "keys in good_keys and bad_keys: %s" % sorted(both))
            self.assertTrue(sim.loop._verified_launch)

    def test_committing_a_launch_clears_its_key_and_label_from_bad_keys(self):
        sim = Sim(lambda i, s: noisy(textured(1), 0.002, random.Random(i)))
        sim.run(3)
        game = sim.loop.memory.game
        game.bad_keys.update({"Space", "click@0.50,0.50"})
        sim.loop._commit_launch({"tool": "press_key", "key": "Space"})
        self.assertIn("Space", game.good_keys)
        self.assertNotIn("Space", game.bad_keys)
        self.assertEqual(game.bad_keys, {"click@0.50,0.50"})


if __name__ == "__main__":
    unittest.main()
