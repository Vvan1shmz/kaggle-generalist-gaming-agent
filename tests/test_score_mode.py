"""SCORE mode, minimal and generic: short sequences from the verified good keys, an explore/exploit rhythm, kit limits."""

import random
import unittest

from agent.explore import Verdict, key_probe
from agent.protocol_adapter import normalize_tools, to_wire
from agent.score import (
    FALLBACK_PERIOD_TICKS,
    PROBE_EVERY,
    PROBE_JUDGE_TICKS,
    ScorePolicy,
)
from tests.kit_mocks import make_tools
from tests.synthetic import Sim, flat, living_game, noisy

W, H = 1600, 900
TOOLS = normalize_tools(make_tools(W, H))
ARROWS = ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Space"]


def probes(labels=ARROWS):
    return [key_probe(label) for label in labels]


def program_seconds(action):
    total = 0.0
    for step in action["steps"]:
        total += step.get("duration_ms", 0) / 1000.0
    return total


def emit_exploits(policy, count, good=frozenset({"Space"})):
    """`count` committed exploit programs, so that the next one is the (count+1)-th."""
    for _ in range(count):
        action, probe = policy.next_action(set(good), set())
        assert probe is None
        policy.commit(None)


def held(step):
    return list(step.get("keys", []))


class ProgramShapeTest(unittest.TestCase):
    def policy(self, labels=ARROWS):
        return ScorePolicy(probes(labels), W, H)

    def test_two_good_keys_make_a_hold_hold_release_program(self):
        policy = self.policy()
        action, probe = policy.next_action({"ArrowRight", "Space"}, set())
        self.assertIsNone(probe)
        self.assertEqual(action["tool"], "sequence")
        first, second, release = action["steps"]
        self.assertEqual(len(held(first)), 1)
        self.assertEqual(len(held(second)), 1)
        self.assertNotEqual(held(first), held(second), "hold one good key, then a different one")
        self.assertEqual(release, {"keys": [], "duration_ms": release["duration_ms"]})
        self.assertGreater(release["duration_ms"], 0)

    def test_total_duration_is_short_and_inside_the_kit_limits(self):
        policy = self.policy()
        for good in ({"Space"}, {"Space", "ArrowUp"}, set(ARROWS)):
            for _ in range(12):
                action, probe = policy.next_action(good, set())
                if action is None:
                    continue
                total = program_seconds(action)
                self.assertGreaterEqual(total, 0.4, action)
                self.assertLessEqual(total, 1.0, action)
                self.assertLessEqual(len(action["steps"]), 200)
                for step in action["steps"]:
                    self.assertLessEqual(len(step.get("keys", [])), 8)
                    self.assertEqual(sum(k in step for k in ("duration_ms", "duration_frames")), 1)

    def test_one_good_key_is_held_alone_then_released(self):
        action, _ = self.policy().next_action({"Space"}, set())
        self.assertEqual([held(s) for s in action["steps"]], [["Space"], []])
        self.assertGreaterEqual(program_seconds(action), 0.4)

    def test_good_keys_rotate_so_each_is_used(self):
        policy = self.policy()
        used = set()
        for _ in range(4):
            action, probe = policy.next_action({"ArrowLeft", "ArrowRight", "Space"}, set())
            if probe is None:
                for step in action["steps"]:
                    used.update(held(step))
        self.assertEqual(used, {"ArrowLeft", "ArrowRight", "Space"})

    def test_a_good_click_label_becomes_a_press_and_release_at_its_ratio(self):
        policy = ScorePolicy([], W, H)
        action, _ = policy.next_action({"click@0.25,0.50"}, set())
        first = action["steps"][0]
        self.assertEqual(first["buttons"], ["left"])
        self.assertEqual((first["x"], first["y"]), (round(0.25 * (W - 1)), round(0.5 * (H - 1))))
        self.assertEqual(action["steps"][-1], {"keys": [], "duration_ms": action["steps"][-1]["duration_ms"]})
        tool, params, legal = to_wire(action, TOOLS, W, H)
        self.assertTrue(legal)

    def test_every_program_is_a_legal_wire_action(self):
        policy = self.policy()
        for good in ({"Space"}, {"Space", "ArrowUp"}, set()):
            for _ in range(30):
                action, probe = policy.next_action(good, set())
                if action is not None:
                    policy.commit(probe)
                for _ in range(FALLBACK_PERIOD_TICKS):
                    policy.observe(0.0)
                if action is not None:
                    tool, params, legal = to_wire(action, TOOLS, W, H)
                    self.assertTrue(legal, action)
                    self.assertEqual(tool, "sequence")

    def test_escape_and_bad_keys_are_never_used(self):
        policy = self.policy(ARROWS + ["Escape", "KeyZ"])
        good, bad = {"Space", "Escape"}, {"ArrowUp", "KeyZ"}
        for _ in range(40):
            action, probe = policy.next_action(good, bad)
            if probe is not None:
                self.assertNotIn(probe.label, bad | {"Escape"})
                policy.commit(probe)
            elif action is not None:
                policy.commit(None)
                for step in action["steps"]:
                    for key in held(step):
                        self.assertNotIn(key, bad | {"Escape"})
            policy.observe(0.0)


class RhythmTest(unittest.TestCase):
    def test_every_nth_program_probes_an_untried_control(self):
        policy = ScorePolicy(probes(), W, H)
        good = {"Space"}
        kinds, labels = [], []
        for _ in range(3 * PROBE_EVERY):
            action, probe = policy.next_action(good, set())
            kinds.append(probe is not None)
            if probe is not None:
                labels.append(probe.label)
            policy.commit(probe)
            for _ in range(PROBE_JUDGE_TICKS + 1):
                policy.observe(0.0)
        self.assertEqual([i for i, k in enumerate(kinds) if k], [PROBE_EVERY - 1, 2 * PROBE_EVERY - 1, 3 * PROBE_EVERY - 1])
        self.assertEqual(labels, ["ArrowUp", "ArrowDown", "ArrowLeft"], "untried controls first, in parse order")
        self.assertGreaterEqual(PROBE_EVERY, 4)
        self.assertLessEqual(PROBE_EVERY, 6)

    def test_probe_is_a_short_tap_with_a_release(self):
        policy = ScorePolicy(probes(), W, H)
        emit_exploits(policy, PROBE_EVERY - 1)
        action, probe = policy.next_action({"Space"}, set())
        self.assertIsNotNone(probe)
        self.assertEqual(action["steps"][0]["keys"], [probe.label])
        self.assertEqual(action["steps"][-1]["keys"], [])
        self.assertLessEqual(program_seconds(action), 0.5)

    def test_neutral_controls_rotate_once_everything_was_tried(self):
        policy = ScorePolicy(probes(["ArrowUp", "ArrowDown", "Space"]), W, H)
        seen = []
        for _ in range(8 * PROBE_EVERY):
            action, probe = policy.next_action({"Space"}, set())
            policy.commit(probe)
            if probe is not None:
                seen.append(probe.label)
            for _ in range(PROBE_JUDGE_TICKS + 1):
                policy.observe(0.0)
        self.assertEqual(set(seen), {"ArrowUp", "ArrowDown"})
        self.assertGreater(len(seen), 2, "the rhythm goes on with neutral probes")

    def test_a_probe_with_an_effect_is_judged_good_after_the_window(self):
        policy = ScorePolicy(probes(), W, H)
        for _ in range(8):
            policy.observe(0.002)
        emit_exploits(policy, PROBE_EVERY - 1)
        action, probe = policy.next_action({"Space"}, set())
        policy.commit(probe)
        result = None
        for difference in (0.0, 0.08, 0.05)[:PROBE_JUDGE_TICKS]:
            result = policy.observe(difference) or result
        self.assertIsNotNone(result)
        self.assertEqual((result.probe.label, result.verdict), (probe.label, Verdict.GOOD))

    def test_a_probe_without_effect_is_bad_and_an_unreliable_one_is_inconclusive(self):
        for reliable, expected in ((True, Verdict.BAD), (False, Verdict.INCONCLUSIVE)):
            policy = ScorePolicy(probes(), W, H)
            for _ in range(8):
                policy.observe(0.0, True)
            emit_exploits(policy, PROBE_EVERY - 1)
            _, probe = policy.next_action({"Space"}, set())
            policy.commit(probe)
            result = None
            for _ in range(PROBE_JUDGE_TICKS):
                result = policy.observe(1.0 if not reliable else 0.0, reliable) or result
            self.assertEqual(result.verdict, expected, reliable)


class FallbackTest(unittest.TestCase):
    def test_without_good_keys_parsed_probes_are_tapped_slowly_in_rotation(self):
        policy = ScorePolicy(probes(["ArrowLeft", "ArrowRight", "Space"]), W, H)
        emitted = []
        for tick in range(6 * FALLBACK_PERIOD_TICKS):
            action, probe = policy.next_action(set(), set())
            if action is not None:
                policy.commit(probe)
                emitted.append((tick, probe.label, action))
            policy.observe(0.0)
        self.assertEqual(emitted[0][0], 0)
        ticks = [t for t, _, _ in emitted]
        self.assertTrue(all(b - a >= FALLBACK_PERIOD_TICKS for a, b in zip(ticks, ticks[1:])))
        self.assertEqual([label for _, label, _ in emitted[:3]], ["ArrowLeft", "ArrowRight", "Space"])
        for _, _, action in emitted:
            self.assertLessEqual(program_seconds(action), 0.5, "short taps")
            self.assertEqual(action["steps"][-1]["keys"], [])

    def test_when_every_control_was_judged_bad_the_rotation_still_sends_input(self):
        policy = ScorePolicy(probes(["ArrowLeft", "Space"]), W, H)
        bad = {"ArrowLeft", "Space"}
        emitted = []
        for _ in range(8 * FALLBACK_PERIOD_TICKS):
            action, probe = policy.next_action(set(), bad)
            if action is not None:
                policy.commit(probe)
                emitted.append(probe.label)
            policy.observe(0.0)
        self.assertEqual(emitted[:4], ["ArrowLeft", "Space", "ArrowLeft", "Space"])
        policy = ScorePolicy(probes(["ArrowLeft", "Escape"]), W, H)
        emitted = []
        for _ in range(4 * FALLBACK_PERIOD_TICKS):
            action, probe = policy.next_action(set(), {"ArrowLeft"})
            if action is not None:
                policy.commit(probe)
                emitted.append(probe.label)
            policy.observe(0.0)
        self.assertEqual(set(emitted), {"ArrowLeft"}, "Escape is never sent, a bad-only list still rotates")
        policy = ScorePolicy(probes(["ArrowLeft", "Space"]), W, H)
        for _ in range(8 * FALLBACK_PERIOD_TICKS):
            self.assertEqual(policy.next_action(set(), bad, blind_ok=False), (None, None), "an unverified launch gets no blind input")
            policy.observe(0.0)

    def test_no_probes_means_wait(self):
        self.assertEqual(ScorePolicy([], W, H).next_action(set(), set()), (None, None))


class LoopLevelScoreTest(unittest.TestCase):
    """The policy inside PlayLoop: skip rule, wire legality and the release step, on a scene that lets the launch verify."""

    def run_game(self, ticks=160, controls="Arrow keys move. Space jumps."):
        rng = random.Random(21)
        menu = flat(40)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            return living_game(i, rng, base=menu, shift=0.05)

        sim = Sim(scene, controls=controls, width=W, height=H)
        program_left = 0.0
        skips = score_ticks = 0
        score_actions = []
        for _ in range(ticks):
            left_in = program_left
            action = sim.step(left_in)
            program_left = max(0.0, program_left - 0.2)
            if sim.modes[-1] == "score":
                score_ticks += 1
                if action["tool"] == "skip":
                    skips += 1
                else:
                    score_actions.append((action, left_in))
            if action["tool"] == "sequence":
                program_left = program_seconds(action)
        return sim, score_actions, skips, score_ticks

    def test_score_runs_sequences_that_end_with_a_release_and_are_legal(self):
        sim, actions, skips, ticks = self.run_game()
        self.assertGreater(ticks, 40)
        self.assertGreaterEqual(len(actions), 5)
        for action, _ in actions:
            self.assertEqual(action["tool"], "sequence")
            self.assertEqual(action["steps"][-1]["keys"], [])
            self.assertTrue(to_wire(action, TOOLS, W, H)[2], action)
            self.assertLessEqual(program_seconds(action), 1.0)

    def test_it_obeys_the_skip_rule_while_a_program_is_still_running(self):
        sim, actions, skips, ticks = self.run_game()
        self.assertTrue(actions)
        for action, left in actions:
            self.assertLessEqual(left, 0.25, "no new program while more than 0.25 s of the old one is left")
        sim = Sim(lambda i, s: flat(40))
        for _ in range(3):
            sim.step()
        busy = [sim.step(program_left=1.0) for _ in range(20)]
        self.assertTrue(all(a["tool"] == "skip" for a in busy))

    def test_most_score_ticks_are_skips_while_programs_run(self):
        sim, actions, skips, ticks = self.run_game(ticks=200)
        self.assertGreater(skips / ticks, 0.4)
        self.assertLess(len(actions) / ticks, 0.5)

    def test_the_rhythm_includes_untried_probes_inside_the_loop(self):
        sim, actions, skips, ticks = self.run_game(ticks=300)
        keys_pressed = []
        for action, _ in actions:
            keys = [k for s in action["steps"] for k in s.get("keys", [])]
            keys_pressed.append(tuple(keys))
        distinct = set(k for ks in keys_pressed for k in ks)
        self.assertIn("Space", distinct)
        self.assertGreaterEqual(len(distinct), 2, "something besides the launch key is tried")


if __name__ == "__main__":
    unittest.main()
