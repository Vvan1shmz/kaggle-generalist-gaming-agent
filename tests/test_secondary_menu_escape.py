"""Auto-advancing secondary pages must not restart the F23 audit hold forever."""

from __future__ import annotations

import random
import unittest

import agent.play_loop as play_loop
from tests.synthetic import H, W, Sim, flat, living_game, noisy

CELLS = W * H


class AuditHoldAcrossAutoAdvanceTest(unittest.TestCase):
    def audited_loop(self, game_id: str = "opaque"):
        sim = Sim(lambda i, s: flat(100))
        sim.info["game_id"] = game_id
        loop = sim.loop
        loop._begin_audit(
            play_loop._Tentative(
                {"tool": "press_key", "key": "Space"},
                0.0,
                set(),
                set(),
                False,
                [],
                "",
            )
        )
        loop._in_menu = False
        loop._tentative = None
        loop._last_thumb = [0.0] * CELLS
        loop._audit_launch_s = loop._now_s - 10.0
        loop._since_busy = 100
        return loop

    def tick(self, loop, changed=0, busy=100):
        loop._since_busy = busy
        cells = frozenset(range(changed))
        return loop._audit_observe_tick(play_loop.Perception(frame_changed=changed > 0), cells)

    def cut_cells(self):
        return int(play_loop.AUDIT_PAGE_CUT_SHARE * CELLS) + 5

    def settle(self, loop):
        for _ in range(play_loop.AUDIT_PAGE_STATIC_TICKS):
            self.tick(loop)

    def test_a_later_whole_screen_auto_advance_does_not_restart_the_hold(self):
        loop = self.audited_loop()
        self.tick(loop, self.cut_cells())
        self.settle(loop)
        self.assertFalse(loop._audit_holding(), "the first page cut settles normally")
        self.tick(loop, self.cut_cells())
        self.assertFalse(
            loop._audit_holding(),
            "a second auto-advance is part of the same slide surface, not a new blocking page",
        )
        self.assertGreaterEqual(loop._audit_settled, play_loop.AUDIT_PAGE_STATIC_TICKS)

    def test_repeated_automatic_full_page_cuts_cannot_lock_the_audit_forever(self):
        loop = self.audited_loop()
        self.tick(loop, self.cut_cells())
        self.settle(loop)
        for _ in range(3):
            self.tick(loop, self.cut_cells())
            self.settle(loop)
            self.assertFalse(loop._audit_holding(), "the audit can keep observing and start control rounds")

    def test_opaque_game_ids_do_not_change_the_hold_state(self):
        outcomes = []
        for game_id in ("opaque-a", "opaque-b"):
            loop = self.audited_loop(game_id)
            self.tick(loop, self.cut_cells())
            self.settle(loop)
            self.tick(loop, self.cut_cells())
            outcomes.append((loop._audit_holding(), loop._audit_settled))
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0], (False, play_loop.AUDIT_PAGE_STATIC_TICKS))

    def test_partial_activity_reholds_and_a_later_page_cut_settles_again(self):
        loop = self.audited_loop()
        self.tick(loop, self.cut_cells())
        self.settle(loop)
        self.assertFalse(loop._audit_holding())
        self.tick(loop, 12)
        self.assertEqual(loop._audit_settled, -1)
        self.assertTrue(loop._audit_holding(), "unattributed partial activity keeps the existing re-lock contract")
        self.tick(loop, self.cut_cells())
        self.assertEqual(loop._audit_settled, 0, "the cut after an ambient re-lock starts a fresh quiet window")
        self.settle(loop)
        self.assertFalse(loop._audit_holding())

    def test_replay_carry_starts_a_new_settle_window_for_the_first_cut(self):
        loop = self.audited_loop()
        self.tick(loop, self.cut_cells())
        self.settle(loop)
        loop._enter_menu()
        carried = loop._audit_carry
        self.assertIsNotNone(carried)
        loop._begin_audit(
            play_loop._Tentative(
                {"tool": "press_key", "key": "Space"},
                0.0,
                set(),
                set(),
                False,
                [],
                "",
            ),
            carried[1],
            replay=True,
        )
        loop._in_menu = False
        loop._tentative = None
        loop._last_thumb = [0.0] * CELLS
        loop._since_busy = 100
        self.assertEqual(loop._audit_settled, -1)
        self.tick(loop, self.cut_cells())
        self.assertEqual(loop._audit_settled, 0)
        self.settle(loop)
        self.assertFalse(loop._audit_holding())

    def test_multi_tick_cut_transitions_reach_the_settle_threshold_without_resetting(self):
        loop = self.audited_loop()
        for _ in range(10):
            self.tick(loop, self.cut_cells())
        for _ in range(8):
            self.tick(loop)
        self.assertEqual(loop._audit_settled, 8)
        for _ in range(10):
            self.tick(loop, self.cut_cells())
        self.assertEqual(loop._audit_settled, 8, "cuts in the middle of the window do not restart it")
        for _ in range(8):
            self.tick(loop)
        self.assertGreaterEqual(loop._audit_settled, play_loop.AUDIT_PAGE_STATIC_TICKS)
        self.assertFalse(loop._audit_holding())


class RealPlayStillVerifiesTest(unittest.TestCase):
    def run_game(self, game_id: str):
        rng = random.Random(41)
        menu = flat(40)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            return living_game(i, rng, base=menu, shift=0.05)

        sim = Sim(scene)
        sim.info["game_id"] = game_id
        sim.run(80)
        return sim.loop._verified_launch, sim.loop.memory.game.menu_exit_action, sim.loop.mode

    def test_active_play_still_verifies(self):
        verified, launch, mode = self.run_game("opaque")
        self.assertTrue(verified)
        self.assertEqual(launch, {"tool": "press_key", "key": "Space"})
        self.assertNotEqual(mode.value, "start_menu")

    def test_active_play_is_identical_for_opaque_game_ids(self):
        self.assertEqual(self.run_game("opaque-a"), self.run_game("opaque-b"))


if __name__ == "__main__":
    unittest.main()
