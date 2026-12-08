"""Menu exit must be sustained (MENU_EXIT_CONFIRM_TICKS consecutive effective changes), not a one-tick blip."""

import unittest
from functools import partial

from agent.modes import Mode
from agent.perception import FRAME_CHANGE_THRESHOLD, MENU_EXIT_DIFF, frame_difference
from agent.play_loop import MENU_EXIT_CONFIRM_TICKS, PlayLoop

SPACE = {"tool": "press_key", "key": "Space"}
ESCAPE = {"tool": "press_key", "key": "Escape"}
ENTER = {"tool": "press_key", "key": "Enter"}
SKIP = {"tool": "skip"}
RELOAD = {"tool": "skip", "dropped": "reload"}
RELAUNCH = {"tool": "skip", "dropped": "relaunch"}

BIG = 1.0
JITTER = (FRAME_CHANGE_THRESHOLD + MENU_EXIT_DIFF) / 2  # changed, but below the menu-exit bar
QUIET = 0.0


def frame(value):
    """A fake screenshot that carries the difference it should show against the previous frame."""
    return ("frame", value)


def scripted_difference(prev, cur):
    return cur[1]


def obs(elapsed, value, last_action=None, program_left=0.0):
    return {
        "image": frame(value),
        "elapsed_s": elapsed,
        "program_left_s": program_left,
        "last_action": last_action,
        "info": {"controls": "Press Space to start", "description": "Avoid the rocks.", "width": 1600, "height": 900},
    }


def new_loop():
    return PlayLoop(difference_fn=scripted_difference)


def in_game_loop():
    loop = new_loop()
    loop.tick(obs(0.0, QUIET))
    loop.tick(obs(0.2, BIG, last_action=SPACE))
    loop.tick(obs(0.4, BIG, last_action=SKIP))
    assert loop.mode == Mode.EXPLORE
    return loop


class SustainedExitTest(unittest.TestCase):
    def test_confirm_ticks_constant_is_two(self):
        self.assertEqual(MENU_EXIT_CONFIRM_TICKS, 2)

    def test_one_tick_blip_never_leaves_the_menu(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        blip = loop.tick(obs(0.2, BIG, last_action=SPACE))
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertEqual(blip, SKIP)
        after = loop.tick(obs(0.4, QUIET, last_action=SKIP))
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertIsNone(loop.memory.game.menu_exit_action)
        self.assertEqual(after, ENTER)

    def test_cancelled_confirmation_advances_the_launch_plan(self):
        loop = new_loop()
        first = loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, BIG, last_action=first))
        second = loop.tick(obs(0.4, QUIET, last_action=SKIP))
        self.assertEqual(first, SPACE)
        self.assertEqual(second, ENTER)

    def test_no_new_launch_while_confirming(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        self.assertEqual(loop.tick(obs(0.2, BIG, last_action=SPACE)), SKIP)
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_animated_menu_with_constant_jitter_never_leaves(self):
        loop = new_loop()
        actions = [loop.tick(obs(0.0, QUIET))]
        for i in range(1, 12):
            actions.append(loop.tick(obs(0.2 * i, JITTER, last_action=actions[-1])))
            self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertIsNone(loop.memory.game.menu_exit_action)
        self.assertNotIn(SKIP, actions)

    def test_animated_menu_jitter_is_still_a_frame_change_for_step_memory(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, JITTER, last_action=SPACE))
        self.assertTrue(loop.memory.step.ticks[-1][1])
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_sustained_change_leaves_and_records_the_pending_launch_action(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, BIG, last_action=SPACE))
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertIsNone(loop.memory.game.menu_exit_action)
        action = loop.tick(obs(0.4, BIG, last_action=SKIP))
        self.assertEqual(loop.mode, Mode.EXPLORE)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)
        self.assertIn("Space", loop.memory.game.good_keys)
        self.assertEqual(action, SKIP)

    def test_recorded_action_is_the_one_pending_when_the_change_first_appeared(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, QUIET, last_action=SPACE))
        loop.tick(obs(0.4, BIG, last_action=ENTER))
        loop.tick(obs(0.6, BIG, last_action=SKIP))
        self.assertEqual(loop.mode, Mode.EXPLORE)
        self.assertEqual(loop.memory.game.menu_exit_action, ENTER)

    def test_second_tick_may_differ_in_size_as_long_as_it_is_effective(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, BIG, last_action=SPACE))
        loop.tick(obs(0.4, MENU_EXIT_DIFF, last_action=SKIP))
        self.assertEqual(loop.mode, Mode.EXPLORE)

    def test_second_tick_just_below_the_exit_bar_cancels(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, BIG, last_action=SPACE))
        loop.tick(obs(0.4, MENU_EXIT_DIFF - 0.01, last_action=SKIP))
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_first_change_just_below_the_exit_bar_is_a_failed_attempt(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        action = loop.tick(obs(0.2, MENU_EXIT_DIFF - 0.01, last_action=SPACE))
        self.assertEqual(action, ENTER)
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_skip_rule_applies_while_a_sequence_runs_during_confirmation(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, BIG, last_action=SPACE, program_left=0.8))
        loop.tick(obs(0.4, BIG, last_action=SKIP, program_left=0.8))
        self.assertEqual(loop.mode, Mode.EXPLORE)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)


class ReplaySustainedTest(unittest.TestCase):
    def test_replay_after_hard_relaunch_also_needs_sustained_change(self):
        loop = in_game_loop()
        self.assertEqual(loop.tick(obs(10.0, QUIET, last_action=RELAUNCH)), SPACE)
        self.assertEqual(loop.tick(obs(10.2, BIG, last_action=SPACE)), SKIP)
        self.assertEqual(loop.mode, Mode.START_MENU)
        loop.tick(obs(10.4, BIG, last_action=SKIP))
        self.assertEqual(loop.mode, Mode.EXPLORE)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)

    def test_replay_blip_after_hard_relaunch_stays_in_menu_and_counts_a_failure(self):
        loop = in_game_loop()
        loop.tick(obs(10.0, QUIET, last_action=RELAUNCH))
        loop.tick(obs(10.2, BIG, last_action=SPACE))
        action = loop.tick(obs(10.4, QUIET, last_action=SKIP))
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertEqual(action, SPACE)

    def test_repeated_cancelled_hard_relaunch_replays_fall_back_to_parsed_candidates(self):
        loop = in_game_loop()
        loop.tick(obs(10.0, QUIET, last_action=RELAUNCH))
        t = 10.2
        for _ in range(2):
            loop.tick(obs(t, BIG, last_action=SPACE))
            action = loop.tick(obs(t + 0.2, QUIET, last_action=SKIP))
            t += 0.4
        self.assertEqual(action, ENTER)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)

    def test_reload_title_frame_is_only_a_baseline(self):
        loop = in_game_loop()
        loop.tick(obs(10.0, BIG, last_action=RELOAD))
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_page_left_reload_uses_escape_after_a_verified_leave(self):
        loop = in_game_loop()
        self.assertEqual(loop.tick(obs(10.0, QUIET, last_action=RELOAD)), ESCAPE)
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)
        self.assertTrue(loop._post_leave_escape_only)

    def test_reload_during_confirmation_discards_it(self):
        loop = new_loop()
        loop.tick(obs(0.0, QUIET))
        loop.tick(obs(0.2, BIG, last_action=SPACE))
        loop.tick(obs(0.4, BIG, last_action=RELOAD))
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertIsNone(loop.memory.game.menu_exit_action)


class PerceiveWiringTest(unittest.TestCase):
    def test_perception_exposes_raw_difference_and_thresholded_change(self):
        loop = new_loop()
        loop.perceive(obs(0.0, QUIET))
        tiny = loop.perceive(obs(0.2, FRAME_CHANGE_THRESHOLD / 2))
        self.assertAlmostEqual(tiny.difference, FRAME_CHANGE_THRESHOLD / 2)
        self.assertFalse(tiny.frame_changed)
        big = loop.perceive(obs(0.4, 0.5))
        self.assertEqual(big.difference, 0.5)
        self.assertTrue(big.frame_changed)

    def test_baseline_frame_has_zero_difference_even_if_the_diff_function_says_otherwise(self):
        loop = new_loop()
        first = loop.perceive(obs(0.0, BIG))
        self.assertEqual(first.difference, 0.0)
        self.assertFalse(first.frame_changed)

    def test_default_perception_works_on_raw_bytes_without_pillow(self):
        loop = PlayLoop()
        plain = lambda value: {"image": value, "elapsed_s": 0.0, "info": {}}  # noqa: E731
        loop.perceive(plain(b"menu"))
        self.assertEqual(loop.perceive(plain(b"menu")).difference, 0.0)
        changed = loop.perceive(plain(b"game"))
        self.assertEqual(changed.difference, 1.0)
        self.assertTrue(changed.frame_changed)

    def test_failing_difference_function_never_raises(self):
        def boom(prev, cur):
            raise RuntimeError("decoder blew up")

        loop = PlayLoop(difference_fn=boom)
        loop.perceive(obs(0.0, QUIET))
        self.assertEqual(loop.perceive(obs(0.2, BIG)).difference, 0.0)

    def test_injected_decoder_drives_the_whole_loop(self):
        grids = {
            b"menu": [[0, 0], [0, 0]],
            b"menu_blink": [[40, 0], [0, 0]],  # mean diff ~0.039: above noise, below the exit bar
            b"game": [[255, 255], [255, 255]],
            b"game2": [[0, 255], [255, 0]],
        }
        loop = PlayLoop(difference_fn=partial(frame_difference, decoder=grids.get))

        def o(elapsed, name, last_action=None):
            return {**obs(elapsed, QUIET, last_action=last_action), "image": name}

        loop.tick(o(0.0, b"menu"))
        loop.tick(o(0.2, b"menu_blink", last_action=SPACE))
        self.assertEqual(loop.mode, Mode.START_MENU)
        loop.tick(o(0.4, b"menu", last_action=ENTER))
        self.assertEqual(loop.mode, Mode.START_MENU)
        loop.tick(o(0.6, b"game", last_action=ENTER))
        self.assertEqual(loop.mode, Mode.START_MENU)
        loop.tick(o(0.8, b"game2", last_action=SKIP))
        self.assertEqual(loop.mode, Mode.EXPLORE)


if __name__ == "__main__":
    unittest.main()
