"""After first leaving START_MENU, slightly different secondary pages do not restart launch cycling."""

from __future__ import annotations

import random
import unittest

from agent.play_loop import POST_LEAVE_MENU_DISTANCE, RETURN_CONFIRM_TICKS, Mode
from tests.synthetic import Sim, flat, living_game, noisy, offset


def post_leave_scene(seed=5, weak_from=30, weak_ticks=14):
    rng = random.Random(seed)
    menu = flat(40)

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 2:
            return noisy(menu, 0.002, rng)
        age = i - (first + 2)
        if weak_from <= age < weak_from + weak_ticks:
            return noisy(offset(menu, 0.0045), 0.0, rng)
        return living_game(i, rng, base=menu, shift=0.05)

    return Sim(scene)


class PostLeaveReentryGateTest(unittest.TestCase):
    def test_first_launch_still_works_and_sets_the_sticky_gate(self):
        sim = post_leave_scene()
        sim.run(30)
        first = sim.actions[sim.first_input()]
        self.assertEqual(first, {"tool": "press_key", "key": "Space"})
        self.assertTrue(sim.loop._has_left_start_menu)
        self.assertTrue(sim.loop._verified_launch)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, first)
        self.assertNotIn(Mode.START_MENU.value, sim.modes[20:])

    def test_a_weak_post_leave_menu_look_alike_does_not_start_launch_cycle(self):
        sim = post_leave_scene()
        readings = []
        for _ in range(55):
            sim.step()
            reading = sim.loop._reading
            if reading is not None:
                readings.append((reading.distance, reading.near_streak))
        first_leave = sim.first_mode_tick(Mode.EXPLORE.value)
        self.assertIsNotNone(first_leave)
        self.assertGreaterEqual(max(streak for _, streak in readings), RETURN_CONFIRM_TICKS)
        self.assertTrue(any(0 < distance <= POST_LEAVE_MENU_DISTANCE * 1.2 for distance, _ in readings))
        self.assertNotIn(Mode.START_MENU.value, sim.modes[first_leave:])
        self.assertEqual(len(sim.attempts()), 1, "the weak page did not replay Space/Enter/click launch candidates")
        self.assertTrue(sim.loop._has_left_start_menu)

    def test_reload_keeps_the_gate_and_uses_escape(self):
        sim = post_leave_scene()
        sim.run(35)
        self.assertTrue(sim.loop._has_left_start_menu)
        sim.last = {"tool": "skip", "dropped": "reload"}
        sim.step()
        self.assertEqual(sim.loop.mode, Mode.START_MENU)
        self.assertTrue(sim.loop._has_left_start_menu, "a mid-episode reload must not forget the gate")
        self.assertTrue(sim.loop._post_leave_escape_only, "a page-left reload is not a strong re-entry")

    def test_a_new_game_resets_the_gate_for_first_boot_launch(self):
        sim = post_leave_scene()
        sim.run(30)
        self.assertTrue(sim.loop._has_left_start_menu)
        sim.loop._last_elapsed = 100.0
        sim.step()
        self.assertFalse(sim.loop._has_left_start_menu)
        self.assertEqual(sim.loop.mode, Mode.START_MENU)

    def test_opaque_game_ids_do_not_change_the_gated_trajectory(self):
        outcomes = []
        for game_id in ("opaque-a", "opaque-b"):
            sim = post_leave_scene()
            sim.info["game_id"] = game_id
            sim.run(55)
            first_leave = sim.first_mode_tick(Mode.EXPLORE.value)
            outcomes.append(
                (
                    first_leave,
                    sim.loop._has_left_start_menu,
                    sim.loop._verified_launch,
                    sim.modes[first_leave:],
                    len(sim.attempts()),
                )
            )
        self.assertEqual(outcomes[0], outcomes[1])


if __name__ == "__main__":
    unittest.main()
