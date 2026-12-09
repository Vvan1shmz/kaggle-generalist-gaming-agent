"""Slower, verified launch attempts: settle windows, tentative scene changes, unverified launches, return-to-menu replay.

All scenarios are generic and use decoded synthetic thumbnails (tests/synthetic.py) through PlayLoop's decoder hook.
"""

import random
import unittest

from agent import launch
from agent.launch import (
    COOLDOWN_TICKS,
    MAX_ATTEMPTS_PER_BURST,
    MAX_CLICKS_PER_BURST,
    SETTLE_TICKS,
    LaunchPolicy,
    launch_label,
    ordered_launch_candidates,
    parse_launch_candidates,
)
from agent.play_loop import TENTATIVE_MAX_S
from agent.protocol_adapter import to_wire
from tests.kit_mocks import make_tools
from tests.synthetic import Sim, flat, living_game, noisy, offset, pattern

SPACE = {"tool": "press_key", "key": "Space"}
ENTER = {"tool": "press_key", "key": "Enter"}
ESCAPE = {"tool": "press_key", "key": "Escape"}


def info(controls="", description="", width=1600, height=900):
    return {"controls": controls, "description": description, "width": width, "height": height}


class CandidateOrderTest(unittest.TestCase):
    def test_text_cue_first_then_generic_keys_then_clicks_then_back(self):
        out = ordered_launch_candidates(info(controls="Click Play"))
        self.assertEqual(out[0]["tool"], "click")
        self.assertEqual(out[1:3], [SPACE, ENTER])
        self.assertTrue(all(c["tool"] == "click" for c in out[3:-1]))
        self.assertEqual(out[-1], ESCAPE)

    def test_key_cue_keeps_its_key_first(self):
        out = ordered_launch_candidates(info(controls="Press Enter to begin"))
        self.assertEqual(out[0], ENTER)
        self.assertEqual(out[1], SPACE)

    def test_same_candidates_as_the_parse_plus_the_back_key(self):
        for controls in ("", "Space", "click", "Mouse to aim, Enter"):
            parsed = parse_launch_candidates(info(controls=controls))
            ordered = ordered_launch_candidates(info(controls=controls))
            self.assertEqual(len(ordered), len(parsed) + 1)
            for candidate in parsed:
                self.assertIn(candidate, ordered)

    def test_labels_match_the_explore_naming(self):
        self.assertEqual(launch_label(SPACE, 1600, 900), "Space")
        click = ordered_launch_candidates(info(controls="Click Play", width=800, height=450))[0]
        self.assertEqual(launch_label(click, 800, 450), "click@0.50,0.50")

    def test_the_documented_pacing_constants_are_sane(self):
        self.assertGreaterEqual(SETTLE_TICKS, 3)
        self.assertLessEqual(SETTLE_TICKS, 5)
        self.assertLess(MAX_CLICKS_PER_BURST, MAX_ATTEMPTS_PER_BURST)
        self.assertGreaterEqual(COOLDOWN_TICKS * 0.2, 5.0)
        oracle = LaunchPolicy.oracle()
        self.assertEqual(oracle.settle_ticks, 1)
        self.assertFalse(oracle.verify)


class SettleWindowTest(unittest.TestCase):
    def test_exactly_one_input_per_window_and_skip_in_between(self):
        sim = Sim(lambda i, s: flat(40))
        sim.run(60)
        attempts = sim.attempts()
        self.assertGreaterEqual(len(attempts), 3)
        for earlier, later in zip(attempts, attempts[1:]):
            self.assertGreaterEqual(later - earlier, SETTLE_TICKS)
        for i, action in enumerate(sim.actions):
            if i not in attempts:
                self.assertEqual(action, {"tool": "skip"})

    def test_never_two_clicks_back_to_back(self):
        sim = Sim(lambda i, s: flat(40), controls="Click Play")
        sim.run(200)
        clicks = [i for i in sim.attempts() if sim.actions[i]["tool"] == "click"]
        for earlier, later in zip(clicks, clicks[1:]):
            self.assertGreaterEqual(later - earlier, SETTLE_TICKS)
        ticks = sim.input_ticks()
        for earlier, later in zip(ticks, ticks[1:]):
            self.assertGreater(later - earlier, 1)

    def test_click_budget_then_cooldown_then_periodic_retry(self):
        sim = Sim(lambda i, s: flat(40), controls="Click Play")
        sim.run(400)
        attempts = sim.attempts()
        first_burst = [i for i in attempts if i < attempts[0] + MAX_ATTEMPTS_PER_BURST * SETTLE_TICKS + 1]
        clicks_in_burst = [i for i in first_burst if sim.actions[i]["tool"] == "click"]
        self.assertLessEqual(len(clicks_in_burst), MAX_CLICKS_PER_BURST)
        gaps = [later - earlier for earlier, later in zip(attempts, attempts[1:])]
        self.assertGreaterEqual(max(gaps), COOLDOWN_TICKS, "a cooldown follows every burst")
        self.assertGreater(len(attempts), MAX_ATTEMPTS_PER_BURST, "...and the retries go on")
        per_minute = len(attempts) / (400 * 0.2 / 60)
        self.assertLess(per_minute, 12 * 60 / (SETTLE_TICKS * 0.2) / 6, "bounded: nowhere near one input per window forever")

    def test_candidates_are_tried_in_order_text_cues_first(self):
        sim = Sim(lambda i, s: flat(40), controls="Click Play")
        sim.run(40)
        tried = [sim.actions[i] for i in sim.attempts()]
        self.assertEqual(tried[0]["tool"], "click")
        self.assertEqual(tried[1], SPACE)
        self.assertEqual(tried[2], ENTER)

    def test_attempt_is_not_judged_before_the_window_ends(self):
        menu = flat(40)
        rng = random.Random(1)

        def scene(i, sim):
            # a launch that only shows on the last tick of the window must still credit the first attempt
            first = sim.first_input()
            return living_game(i, rng, base=menu, shift=0.05) if first is not None and i >= first + SETTLE_TICKS - 1 else menu

        sim = Sim(scene)
        sim.run(40)
        self.assertEqual(len(sim.attempts()), 1)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, SPACE)


class VerifiedLaunchTest(unittest.TestCase):
    def launch_scene(self, after, rng, shift=0.05, menu=None):
        menu = flat(40) if menu is None else menu

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + 2:
                return after(i, rng, menu, shift)
            return noisy(menu, 0.003, rng)

        return scene

    def test_a_living_scene_verifies_the_launch_and_records_it_for_replay(self):
        rng = random.Random(2)
        sim = Sim(self.launch_scene(lambda i, r, menu, shift: living_game(i, r, base=menu, shift=shift), rng))
        sim.run(40)
        loop = sim.loop
        self.assertNotEqual(sim.modes[-1], "start_menu")
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)
        self.assertIn("Space", loop.memory.game.good_keys)
        self.assertIsNone(loop._tentative)

    def test_the_exit_is_tentative_until_life_or_control_shows(self):
        rng = random.Random(3)

        def static_page(i, r, menu, shift):
            return noisy(offset(menu, shift), 0.0, r)

        sim = Sim(self.launch_scene(static_page, rng))
        left = None
        for _ in range(60):
            sim.step()
            if left is None and sim.modes[-1] == "explore":
                left = len(sim.actions) - 1
                self.assertIsNotNone(sim.loop._tentative)
                self.assertIsNone(sim.loop.memory.game.menu_exit_action, "nothing is recorded for replay yet")
                self.assertNotIn("Space", sim.loop.memory.game.good_keys)
        self.assertIsNotNone(left)

    def test_static_settings_like_page_is_unverified_and_reentry_is_escape_only(self):
        """F31: the first leave arms the ban — an unverified settings-like page re-enters Escape-only, not the plan."""
        rng = random.Random(4)

        def static_page(i, r, menu, shift):
            return noisy(offset(menu, shift), 0.0, r)

        sim = Sim(self.launch_scene(static_page, rng))
        sim.run(160)
        loop = sim.loop
        game = loop.memory.game
        self.assertIn("explore", sim.modes)
        self.assertIn("stuck", sim.modes)
        back = [i for i, m in enumerate(sim.modes) if m == "start_menu" and i > sim.modes.index("stuck")]
        self.assertTrue(back, "re-entered START_MENU")
        self.assertIn("Space", game.bad_keys, "the unverified candidate is recorded as a failed launch")
        self.assertIsNone(game.menu_exit_action)
        self.assertTrue(loop._has_left_start_menu, "the first leave arms the ban, verified or not")
        later = [sim.actions[i] for i in sim.attempts() if i >= back[0]]
        self.assertTrue(later)
        self.assertEqual(later[0], ESCAPE, "after the first leave the re-entry is Escape-only")
        for a in later:
            self.assertFalse(a.get("key") in ("Space", "Enter"), a)
            if a.get("tool") == "click":
                self.assertNotEqual(
                    (round(a.get("x", 0) / 1599, 2), round(a.get("y", 0) / 899, 2)), (0.5, 0.5), "never the centre click"
                )
        self.assertNotIn(SPACE, later)

    def test_click_that_opens_a_static_page_is_recorded_by_its_label(self):
        rng = random.Random(5)

        def static_page(i, r, menu, shift):
            return noisy(offset(menu, shift), 0.0, r)

        sim = Sim(self.launch_scene(static_page, rng), controls="Click Play")
        sim.run(160)
        self.assertIn("click@0.50,0.50", sim.loop.memory.game.bad_keys)
        self.assertIsNone(sim.loop.memory.game.menu_exit_action)

    def test_what_exploration_concluded_on_the_unverified_page_is_forgotten(self):
        rng = random.Random(6)

        def static_page(i, r, menu, shift):
            return noisy(offset(menu, shift), 0.0, r)

        sim = Sim(self.launch_scene(static_page, rng), controls="Arrow keys move. Space jumps.")
        sim.run(160)
        loop = sim.loop
        self.assertEqual(loop.memory.game.bad_keys, {"Space"}, loop.memory.game.bad_keys)
        self.assertEqual(loop._explore_judged, set())
        self.assertFalse(loop._controllable_known)

    def test_a_responding_page_counts_as_control_and_verifies(self):
        rng = random.Random(7)
        menu = flat(40)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            moved = sum(1 for j in sim.input_ticks() if j > first and j <= i - 1)
            page = offset(menu, 0.05)
            return noisy(offset(page, 0.06) if moved % 2 else page, 0.002, rng)

        sim = Sim(scene, controls="Arrow keys move. Space jumps.")
        sim.run(45)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, SPACE)
        self.assertIsNone(sim.loop._tentative)
        self.assertNotIn("start_menu", sim.modes[sim.modes.index("explore"):])

    def test_flicker_back_after_the_exit_is_not_a_launch(self):
        menu = flat(40)

        def scene(i, sim):
            return offset(menu, 0.06) if 3 <= i <= 9 else menu

        sim = Sim(scene)
        sim.run(60)
        game = sim.loop.memory.game
        self.assertIsNone(game.menu_exit_action)
        self.assertNotIn("Space", game.good_keys)
        self.assertEqual(sim.modes[-1], "start_menu")
        self.assertNotIn("Space", game.bad_keys, "a flicker is a failed attempt, not a recorded failed launch")

    def test_unverified_candidates_are_skipped_then_everything_is_retried_after_a_cooldown(self):
        rng = random.Random(8)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and i >= first + 2:
                return noisy(offset(flat(40), 0.05), 0.0, rng)
            return flat(40)

        sim = Sim(scene)
        sim.run(900)
        self.assertGreater(len(sim.attempts()), 3)
        self.assertIn("start_menu", sim.modes[-200:])

    def test_tentative_verification_is_time_boxed(self):
        self.assertLessEqual(TENTATIVE_MAX_S, 15.0)


class ReturnToMenuTest(unittest.TestCase):
    def build(self, back_at):
        rng = random.Random(11)
        menu = flat(40)
        game = pattern(5)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            if i >= back_at:
                return noisy(menu, 0.002, rng)
            return living_game(i, rng, base=menu, shift=0.05)

        return Sim(scene)

    def test_frame_back_at_the_menu_baseline_after_a_verified_launch_uses_escape(self):
        sim = self.build(back_at=40)
        sim.run(36)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, SPACE)
        self.assertNotEqual(sim.modes[-1], "start_menu")
        sim.run(10)
        self.assertNotEqual(sim.modes[40], "start_menu", "one tick back at the baseline is not a return")
        self.assertNotEqual(sim.modes[41], "start_menu", "two ticks back at the baseline are not a return either")
        self.assertEqual(sim.modes[42], "start_menu")
        replay = [sim.actions[i] for i in sim.attempts() if i >= 42]
        self.assertEqual(replay[0], ESCAPE, "post-leave exact look-alikes use secondary escape")
        self.assertEqual(sim.loop.memory.game.menu_exit_action, SPACE, "game rules survive the return")

    def test_a_single_tick_near_the_baseline_is_not_a_return(self):
        rng = random.Random(12)
        menu = flat(40)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            if i == 40:
                return noisy(menu, 0.002, rng)
            return living_game(i, rng, base=menu, shift=0.05)

        sim = Sim(scene)
        sim.run(70)
        left = sim.first_mode_tick("explore")
        self.assertIsNotNone(left)
        self.assertNotIn("start_menu", sim.modes[left:])

    def test_a_long_static_screen_after_a_verified_launch_uses_escape(self):
        rng = random.Random(13)
        menu = flat(40)
        game_over = offset(pattern(9), 0.0)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            if i >= 30:
                return noisy(game_over, 0.0, rng)
            return living_game(i, rng, base=menu, shift=0.05)

        sim = Sim(scene)
        sim.run(140)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, SPACE)
        after = sim.modes[30:]
        self.assertIn("stuck", after)
        self.assertIn("start_menu", after[after.index("stuck"):], "stall + ladder exhaustion re-enters START_MENU")
        replays = [sim.actions[i] for i in sim.attempts() if i > 30 + 10]
        self.assertEqual(replays[0], ESCAPE)

    def test_without_a_verified_action_the_candidate_list_continues(self):
        sim = self.build(back_at=10**6)
        loop = sim.loop
        loop.memory.game.menu_exit_action = None
        sim.run(5)
        self.assertEqual(loop._launch_plan.current["key"], "Space")


class PolicyTest(unittest.TestCase):
    def test_oracle_policy_is_what_an_injected_difference_function_gets(self):
        from agent.play_loop import PlayLoop

        loop = PlayLoop(difference_fn=lambda a, b: 0.0)
        self.assertEqual(loop._policy, LaunchPolicy.oracle())
        self.assertEqual(PlayLoop(decoder=lambda b: None)._policy, LaunchPolicy())

    def test_every_emitted_action_is_a_legal_wire_action(self):
        sim = Sim(lambda i, s: flat(40), controls="Click Play, Space")
        sim.run(120)
        tools = {t.name: t.parameters for t in make_tools(1600, 900)}
        for action in sim.actions:
            self.assertTrue(to_wire(action, tools, 1600, 900)[2], action)


if __name__ == "__main__":
    unittest.main()
