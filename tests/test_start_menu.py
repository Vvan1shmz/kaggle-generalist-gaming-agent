import unittest

from agent.modes import Mode
from agent.play_loop import Perception, PlayLoop

SPACE = {"tool": "press_key", "key": "Space"}
ENTER = {"tool": "press_key", "key": "Enter"}
SKIP = {"tool": "skip"}


def byte_difference(prev, cur):
    """The numeric difference the old byte comparison gave (0.0 identical, 1.0 different), now injected explicitly:
    byte equality is flagged unreliable by the default perception and no longer decides a menu exit."""
    return 0.0 if prev == cur else 1.0


def obs(elapsed, image, controls="Press Space to start", last_action=None, program_left=0.0, **info):
    return {
        "image": image,
        "elapsed_s": elapsed,
        "program_left_s": program_left,
        "last_action": last_action,
        "info": {"controls": controls, "description": "Avoid the rocks.", "width": 1600, "height": 900, **info},
    }


class NewGameDetectionTest(unittest.TestCase):
    """A new game is only the episode clock going backwards (or the very first observation).

    A frozen clock with no action echo — the shape of a mid-episode page reload whose observation stalls the harness
    (F29, cavebots deaths with dropped=0) — must never read as a new game: that reset would clear the verified-leave
    gate and restart the first-boot Space/Enter/click launch cycle.
    """

    def loop(self):
        loop = PlayLoop()
        loop._last_elapsed = 5.0
        return loop

    def test_first_observation_is_a_new_game_even_without_elapsed(self):
        loop = PlayLoop()
        self.assertIsNone(loop._last_elapsed)
        self.assertTrue(loop.is_new_game({}))
        self.assertTrue(loop.is_new_game({"elapsed_s": 0.0}))

    def test_elapsed_going_backwards_is_a_new_game(self):
        loop = self.loop()
        self.assertTrue(loop.is_new_game({"elapsed_s": 4.9}))
        self.assertTrue(loop.is_new_game({"elapsed_s": 4.9, "last_action": {"tool": "skip"}}))

    def test_frozen_clock_without_an_action_echo_is_not_a_new_game(self):
        loop = self.loop()
        self.assertFalse(loop.is_new_game({"elapsed_s": 5.0, "last_action": None}))
        self.assertFalse(loop.is_new_game({"elapsed_s": 5.0}))

    def test_frozen_clock_with_an_action_echo_is_not_a_new_game(self):
        loop = self.loop()
        self.assertFalse(loop.is_new_game({"elapsed_s": 5.0, "last_action": {"tool": "skip"}}))

    def test_forward_clock_is_not_a_new_game(self):
        loop = self.loop()
        self.assertFalse(loop.is_new_game({"elapsed_s": 5.2, "last_action": None}))

    def test_unusable_elapsed_mid_episode_is_not_a_new_game(self):
        loop = self.loop()
        for value in (None, True, False, "bad", float("nan")):
            with self.subTest(value=value):
                self.assertFalse(loop.is_new_game({"elapsed_s": value}))

    def test_unusable_elapsed_does_not_poison_last_elapsed_for_later_restart(self):
        """tick must not store 0.0 from an unusable elapsed_s: that hid a later restart at 0 and could jump stall
        timers by the previous clock (F29 Bugbot High)."""
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"m0"))
        loop.tick(obs(5.0, b"play", last_action=SPACE))
        self.assertEqual(loop._last_elapsed, 5.0)
        games = loop.game_count
        stalled_before = loop._stalled_s
        for value in (None, False, "bad", float("nan")):
            with self.subTest(value=value):
                bad = {
                    "image": b"bad",
                    "elapsed_s": value,
                    "last_action": {},
                    "info": {"controls": "Press Space to start", "width": 1600, "height": 900},
                }
                if value is None:
                    bad.pop("elapsed_s")  # absent key is also unusable
                loop.tick(bad)
                self.assertEqual(loop.game_count, games, "unusable elapsed is not a new game")
                self.assertEqual(loop._last_elapsed, 5.0, "unusable elapsed must not rewrite the episode clock to 0")
                self.assertLessEqual(loop._stalled_s - stalled_before, 0.01, "stall timers must not jump by the old clock")
        loop.tick(obs(0.0, b"restart"))
        self.assertEqual(loop.game_count, games + 1, "a real restart at 0 is still backwards vs the preserved clock")


class MenuToExploreTest(unittest.TestCase):
    def test_first_tick_emits_launch_action_in_start_menu(self):
        loop = PlayLoop(difference_fn=byte_difference)
        self.assertEqual(loop.tick(obs(0.0, b"m0")), SPACE)
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_unchanged_menu_stays_in_start_menu_and_tries_next_candidate(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"m"))
        self.assertEqual(loop.tick(obs(0.2, b"m", last_action=SPACE)), ENTER)
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertIsNone(loop.memory.game.menu_exit_action)

    def test_first_frame_never_counts_as_a_menu_change(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"m0"))
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertIsNone(loop.memory.game.menu_exit_action)

    def test_frame_change_after_launch_moves_to_explore_and_records_action(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"menu"))
        loop.tick(obs(0.2, b"game", last_action=SPACE))
        action = loop.tick(obs(0.4, b"game2", last_action=SKIP))
        self.assertEqual(loop.mode, Mode.EXPLORE)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)
        self.assertIn("Space", loop.memory.game.good_keys)
        self.assertEqual(action, SKIP)

    def test_recorded_action_is_the_one_that_worked_not_the_first_guess(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"menu"))
        loop.tick(obs(0.2, b"menu", last_action=SPACE))
        loop.tick(obs(0.4, b"game", last_action=ENTER))
        loop.tick(obs(0.6, b"game2", last_action=SKIP))
        self.assertEqual(loop.memory.game.menu_exit_action, ENTER)
        self.assertEqual(loop.mode, Mode.EXPLORE)

    def test_click_menu_records_viewport_scaled_click(self):
        loop = PlayLoop(difference_fn=byte_difference)
        first = loop.tick(obs(0.0, b"menu", controls="Click Play", width=800, height=450))
        loop.tick(obs(0.2, b"game", controls="Click Play", width=800, height=450, last_action=first))
        loop.tick(obs(0.4, b"game2", controls="Click Play", width=800, height=450, last_action=SKIP))
        self.assertEqual(loop.memory.game.menu_exit_action, first)
        self.assertEqual((first["x"], first["y"]), (round(0.5 * 799), round(0.5 * 449)))

    def test_no_launch_actions_after_leaving_menu(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"menu"))
        loop.tick(obs(0.2, b"g1", last_action=SPACE))
        loop.tick(obs(0.4, b"g2", last_action=SKIP))
        self.assertEqual(loop.tick(obs(0.6, b"g3", last_action=SKIP)), SKIP)
        self.assertNotEqual(loop.mode, Mode.START_MENU)

    def test_skip_rule_still_wins_while_a_sequence_runs(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"menu"))
        self.assertEqual(loop.tick(obs(0.2, b"menu", last_action=SPACE, program_left=0.8)), SKIP)
        self.assertEqual(loop.tick(obs(0.4, b"menu", last_action=SKIP)), ENTER)

    def test_score_still_requires_leaving_menu(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"menu"))
        for i in range(1, 6):
            loop.tick(obs(0.2 * i, b"menu", last_action=SPACE))
        self.assertNotEqual(loop.mode, Mode.SCORE)

    def test_missing_image_is_skip(self):
        loop = PlayLoop(difference_fn=byte_difference)
        self.assertEqual(loop.tick({"elapsed_s": 0.0, "info": {}}), SKIP)


class ReplayTest(unittest.TestCase):
    def _in_game_loop(self):
        loop = PlayLoop(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"menu"))
        loop.tick(obs(0.2, b"game", last_action=SPACE))
        loop.tick(obs(0.4, b"game2", last_action=SKIP))
        return loop

    def test_page_left_reload_uses_escape_after_a_verified_leave(self):
        loop = self._in_game_loop()
        action = loop.tick(obs(10.0, b"title", last_action={"tool": "skip", "dropped": "reload"}))
        self.assertEqual(action, {"tool": "press_key", "key": "Escape"})
        self.assertEqual(loop.mode, Mode.START_MENU)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)

    def test_relaunch_replays_and_returns_to_explore_on_change(self):
        loop = self._in_game_loop()
        loop.tick(obs(10.0, b"title", last_action={"tool": "skip", "dropped": "relaunch"}))
        loop.tick(obs(10.2, b"game2", last_action=SPACE))
        loop.tick(obs(10.4, b"game3", last_action=SKIP))
        self.assertEqual(loop.mode, Mode.EXPLORE)

    def test_reload_title_frame_is_not_mistaken_for_menu_exit(self):
        loop = self._in_game_loop()
        loop.tick(obs(10.0, b"title", last_action={"tool": "skip", "dropped": "reload"}))
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_reload_keeps_game_rules_and_clears_step_memory(self):
        loop = self._in_game_loop()
        loop.tick(obs(10.0, b"title", last_action={"tool": "skip", "dropped": "reload"}))
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)

    def test_death_back_to_menu_uses_escape(self):
        class Dying(PlayLoop):
            die = False

            def perceive(self, o):
                p = super().perceive(o)
                p.returned_to_menu = self.die
                return p

        loop = Dying(difference_fn=byte_difference)
        loop.tick(obs(0.0, b"menu"))
        loop.tick(obs(0.2, b"game", last_action=SPACE))
        loop.tick(obs(0.4, b"game2", last_action=SKIP))
        loop.die = True
        action = loop.tick(obs(5.0, b"gameover", last_action=SKIP))
        self.assertEqual(action, {"tool": "press_key", "key": "Escape"})
        self.assertEqual(loop.mode, Mode.START_MENU)

    def test_failed_hard_relaunch_replays_fall_back_to_parsed_candidates(self):
        loop = self._in_game_loop()
        loop.tick(obs(10.0, b"title", last_action={"tool": "skip", "dropped": "relaunch"}))
        seen = [loop.tick(obs(10.2 + 0.2 * i, b"title", last_action=SPACE)) for i in range(4)]
        self.assertEqual(seen[0], SPACE)
        self.assertEqual(seen[1], ENTER)
        self.assertNotIn(SPACE, seen[1:])
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)

    def test_new_game_forgets_menu_exit_action_and_reparses(self):
        loop = self._in_game_loop()
        action = loop.tick(obs(0.0, b"menu2", controls="Click to play", last_action=None))
        self.assertIsNone(loop.memory.game.menu_exit_action)
        self.assertEqual(action["tool"], "click")
        self.assertEqual(loop.mode, Mode.START_MENU)


if __name__ == "__main__":
    unittest.main()
