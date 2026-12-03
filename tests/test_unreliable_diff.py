"""No-Pillow policy: byte equality (0.0 / 1.0) is not a measurement and must never decide anything about the game.

When thumbnails cannot be decoded (no Pillow, bad bytes) the loop flags the difference unreliable (`Perception.reliable`,
`difference_source == "bytes"`). Unreliable differences never confirm a menu exit, never judge a probe, never reset the stall
timer and never count as a launch success; the menu keeps trying its candidates in order, slowly, with the cooldown rules.
Injected `difference_fn` values and decoded thumbnails are reliable.

These tests pass with and without Pillow installed: the decode path is always forced through the `decoder` hook or by
patching `perception.Image`, never by skipping.
"""

import random
import unittest
from unittest import mock

import agent.perception as perception
from agent.explore import ExplorePlan, StuckLadder, Verdict, key_probe
from agent.launch import COOLDOWN_TICKS, MAX_ATTEMPTS_PER_BURST, SETTLE_TICKS
from agent.perception import compare_frames, decode_thumbnail, frame_difference
from agent.play_loop import PlayLoop
from submission.agent import Agent
from tests.jpeg_fixtures import JPEG_BRIGHT, JPEG_DARK, PROGRESSIVE_BRIGHT, PROGRESSIVE_DARK
from tests.kit_mocks import make_observation, make_tools
from tests.synthetic import Sim, flat, living_game, noisy

SPACE = {"tool": "press_key", "key": "Space"}
ENTER = {"tool": "press_key", "key": "Enter"}


def obs(elapsed, image, last_action=None):
    return {
        "image": image,
        "elapsed_s": elapsed,
        "program_left_s": 0.0,
        "last_action": last_action or {},
        "info": {"controls": "Press Space to start", "description": "x", "width": 1600, "height": 900},
    }


def bytes_sim(controls="Press Space to start", loop=None):
    """A Sim whose frames are fresh byte strings that no decoder understands (every tick 'changed')."""
    loop = loop if loop is not None else PlayLoop(decoder=lambda data: None)
    sim = Sim(lambda i, s: [0.0], controls=controls, loop=loop)
    sim.bank.add = lambda grid: b"frame-%d" % len(sim.actions)
    return sim


class ReliabilityFlagTest(unittest.TestCase):
    def test_undecodable_frames_are_flagged_unreliable_bytes(self):
        loop = PlayLoop(decoder=lambda data: None)
        loop.perceive(obs(0.0, b"menu"))
        p = loop.perceive(obs(0.2, b"game"))
        self.assertFalse(p.reliable)
        self.assertEqual(p.difference_source, "bytes")
        self.assertEqual(p.difference, 1.0)
        same = loop.perceive(obs(0.4, b"game"))
        self.assertEqual((same.difference, same.reliable), (0.0, False))

    def test_no_pillow_flags_unreliable_for_undecodable_jpeg_bytes(self):
        with mock.patch.object(perception, "Image", None):
            self.assertIsNone(decode_thumbnail(PROGRESSIVE_DARK))
            loop = PlayLoop()
            loop.perceive(obs(0.0, PROGRESSIVE_DARK))
            p = loop.perceive(obs(0.2, PROGRESSIVE_BRIGHT))
            self.assertFalse(p.reliable)
            self.assertEqual(p.difference_source, "bytes")
            comparison = compare_frames(PROGRESSIVE_DARK, PROGRESSIVE_BRIGHT)
            self.assertEqual((comparison.reliable, comparison.source), (False, "bytes"))

    def test_no_pillow_decodes_baseline_jpeg_bytes_with_the_pure_decoder_and_flags_them_reliable(self):
        with mock.patch.object(perception, "Image", None):
            self.assertEqual(len(decode_thumbnail(JPEG_DARK)), 576)
            loop = PlayLoop()
            loop.perceive(obs(0.0, JPEG_DARK))
            p = loop.perceive(obs(0.2, JPEG_BRIGHT))
            self.assertTrue(p.reliable)
            self.assertEqual(p.difference_source, "thumbnail")
            self.assertGreaterEqual(p.difference, perception.MENU_EXIT_DIFF)
            comparison = compare_frames(JPEG_DARK, JPEG_BRIGHT)
            self.assertEqual((comparison.reliable, comparison.source), (True, "thumbnail"))

    def test_decoded_thumbnails_and_injected_functions_are_reliable(self):
        grids = {b"a": [0] * 576, b"b": [255] * 576}
        loop = PlayLoop(decoder=grids.get)
        loop.perceive(obs(0.0, b"a"))
        p = loop.perceive(obs(0.2, b"b"))
        self.assertEqual((p.reliable, p.difference_source, p.difference), (True, "thumbnail", 1.0))
        injected = PlayLoop(difference_fn=lambda a, b: 0.5)
        injected.perceive(obs(0.0, b"a"))
        q = injected.perceive(obs(0.2, b"b"))
        self.assertEqual((q.reliable, q.difference_source), (True, "injected"))

    def test_frame_difference_keeps_its_old_byte_behaviour(self):
        self.assertEqual(frame_difference(b"x", b"y", decoder=lambda data: None), 1.0)
        self.assertEqual(frame_difference(b"x", b"x", decoder=lambda data: None), 0.0)

    def test_real_jpeg_fixtures_through_the_default_decode_hook(self):
        """With Pillow or with the pure decoder (no Pillow) the fixtures decode: reliable, large difference."""
        loop = PlayLoop()
        loop.perceive(obs(0.0, JPEG_DARK))
        p = loop.perceive(obs(0.2, JPEG_BRIGHT))
        self.assertTrue(p.reliable)
        self.assertEqual(p.difference_source, "thumbnail")
        self.assertGreaterEqual(p.difference, perception.MENU_EXIT_DIFF)
        still = loop.perceive(obs(0.4, JPEG_BRIGHT))
        self.assertEqual((still.reliable, still.difference), (True, 0.0))


class MenuNeverExitsOnBytesTest(unittest.TestCase):
    def test_changing_bytes_never_leave_the_menu(self):
        sim = bytes_sim()
        sim.run(300)
        self.assertEqual(set(sim.modes), {"start_menu"})
        self.assertIsNone(sim.loop.memory.game.menu_exit_action)
        self.assertEqual(sim.loop.memory.game.good_keys, set())
        self.assertEqual(sim.loop.memory.game.bad_keys, set())

    def test_identical_bytes_do_not_judge_either(self):
        sim = bytes_sim()
        sim.bank.add = lambda grid: b"same"
        sim.run(100)
        self.assertEqual(set(sim.modes), {"start_menu"})

    def test_default_agent_without_decoder_support_stays_in_the_menu_and_keeps_trying(self):
        with mock.patch.object(perception, "Image", None):
            agent = Agent(step_log_path="")
            tools = make_tools()
            modes, tried = [], []
            last = {}
            for i in range(120):
                action = agent.step(make_observation(round(0.2 * i, 2), image=b"frame-%d" % i, last_action=last, controls="Press Space to start"), tools)
                last = {"tool": action.tool, "ok": True}
                modes.append(action.meta["mode"])
                if action.tool != "skip":
                    tried.append((action.tool, action.params))
            self.assertEqual(set(modes), {"start_menu"})
            self.assertGreater(len(tried), 3)
            self.assertEqual(tried[0], ("press_key", {"key": "Space"}))
            self.assertNotEqual(tried[1], tried[0], "the next candidate follows, not the same one again")

    def test_candidates_advance_in_order_with_settle_windows_and_a_cooldown(self):
        sim = bytes_sim(controls="Click Play")
        sim.run(200)
        attempts = sim.attempts()
        first = [sim.actions[i] for i in attempts[:3]]
        self.assertEqual(first[0]["tool"], "click")
        self.assertEqual(first[1:], [SPACE, ENTER])
        for earlier, later in zip(attempts, attempts[1:]):
            self.assertGreaterEqual(later - earlier, SETTLE_TICKS)
        gaps = [later - earlier for earlier, later in zip(attempts, attempts[1:])]
        self.assertGreaterEqual(max(gaps), COOLDOWN_TICKS)
        burst_len = 0
        for gap in gaps:
            if gap >= COOLDOWN_TICKS:
                break
            burst_len += 1
        self.assertLessEqual(burst_len + 1, MAX_ATTEMPTS_PER_BURST)
        for i, action in enumerate(sim.actions):
            if i not in attempts:
                self.assertEqual(action, {"tool": "skip"})

    def test_unreliable_difference_never_counts_even_when_every_attempt_changes_the_bytes(self):
        loop = PlayLoop(decoder=lambda data: None)
        loop.tick(obs(0.0, b"m0"))
        for i in range(1, 40):
            loop.tick(obs(0.2 * i, b"m%d" % i, last_action={"tool": "skip", "ok": True}))
        self.assertTrue(loop._in_menu)
        self.assertIsNone(loop._confirm_action)


class NoVerdictOnUnreliableDifferencesTest(unittest.TestCase):
    def test_explore_probe_is_inconclusive_and_not_noise_when_unreliable(self):
        plan = ExplorePlan([key_probe("ArrowUp")])
        steps = []
        while plan.peek() is not None:
            step = plan.peek()
            steps.append(step.kind)
            plan.commit(step)
            result = plan.observe(1.0, reliable=False)
            if result is not None:
                self.assertEqual(result.verdict, Verdict.INCONCLUSIVE)
        self.assertEqual(plan.noise, 0.0, "a byte difference of 1.0 never becomes the idle-noise estimate")

    def test_reliable_differences_are_judged_as_before(self):
        plan = ExplorePlan([key_probe("ArrowUp")])
        verdict = None
        while plan.peek() is not None:
            step = plan.peek()
            plan.commit(step)
            result = plan.observe(0.5 if step.kind == "probe" else 0.0)
            if result is not None:
                verdict = result.verdict
        self.assertEqual(verdict, Verdict.GOOD)

    def test_stuck_ladder_attempt_never_works_on_an_unreliable_difference(self):
        ladder = StuckLadder([key_probe("ArrowUp")])
        ladder.commit(ladder.peek())
        probe, worked = ladder.observe(1.0, reliable=False)
        self.assertEqual(probe.label, "ArrowUp")
        self.assertFalse(worked)

    def test_unreliable_ticks_after_the_menu_neither_stall_nor_unstall_the_game(self):
        rng = random.Random(3)
        menu = flat(40)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + 2:
                return living_game(i, rng, base=menu, shift=0.05)
            return noisy(menu, 0.002, rng)

        sim = Sim(scene)
        sim.run(30)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, SPACE)
        good_before = set(sim.loop.memory.game.good_keys)
        bad_before = set(sim.loop.memory.game.bad_keys)
        sim.loop._decoder = lambda data: None
        sim.run(80)
        self.assertNotIn("stuck", sim.modes[30:])
        self.assertEqual(sim.loop.memory.game.bad_keys, bad_before)
        self.assertEqual(sim.loop.memory.game.good_keys, good_before)
        self.assertFalse(sim.loop._in_menu)


if __name__ == "__main__":
    unittest.main()
