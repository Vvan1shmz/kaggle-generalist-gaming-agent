"""Post-leave secondary surfaces use Escape instead of replaying the first-boot launch cycle."""

from __future__ import annotations

import random
import unittest

from agent.explore import EDGE_CLICK_RATIOS
from agent.play_loop import ESCAPE_STUCK_AFTER, Mode
from tests.synthetic import Sim, flat, living_game, noisy, offset

ESCAPE = {"tool": "press_key", "key": "Escape"}


def is_escape_or_edge_click(action):
    """F32: the post-leave menu may emit Escape or the generic edge/button clicks — never the launch candidates."""
    if action == ESCAPE:
        return True
    if action.get("tool") != "click":
        return False
    rx = round(action.get("x", 0) / 1599, 2)
    ry = round(action.get("y", 0) / 899, 2)
    return (rx, ry) in EDGE_CLICK_RATIOS and (rx, ry) != (0.5, 0.5)


def weak_reentry_scene(seed=5):
    rng = random.Random(seed)
    menu = flat(40)

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 2:
            return noisy(menu, 0.002, rng)
        age = i - (first + 2)
        if 30 <= age < 44:
            return noisy(offset(menu, 0.0035), 0.0, rng)
        return living_game(i, rng, base=menu, shift=0.05)

    return Sim(scene)


def false_menu_scene(seed=11):
    """A false menu exit: the first attempt opens a page for a moment, then the frame snaps back to the menu."""
    rng = random.Random(seed)
    menu = flat(40)

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 4:
            return noisy(menu, 0.002, rng)
        if first + 4 <= i <= first + 5:
            return noisy(offset(menu, 0.06), 0.0, rng)  # a page opens after the attempt's settle window
        return noisy(menu, 0.002, rng)  # ...then it snaps back: the false page closed

    return Sim(scene)


def static_page_scene(seed=12):
    """A false menu exit: the first attempt opens a static page that never shows life or control."""
    rng = random.Random(seed)
    menu = flat(40)
    page = offset(menu, 0.06)

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 2:
            return noisy(menu, 0.002, rng)
        return noisy(page, 0.0, rng)

    return Sim(scene)


class PostLeaveEscapePolicyTest(unittest.TestCase):
    def start_actions(self, sim, after=20):
        return [
            sim.actions[i]
            for i in range(after, len(sim.actions))
            if sim.modes[i] == Mode.START_MENU.value and sim.actions[i]["tool"] != "skip"
        ]

    def test_first_boot_launch_is_unchanged(self):
        sim = weak_reentry_scene()
        sim.run(20)
        self.assertEqual(sim.actions[sim.first_input()], {"tool": "press_key", "key": "Space"})
        self.assertTrue(sim.loop._verified_launch)
        self.assertTrue(sim.loop._has_left_start_menu)

    def test_weak_post_leave_return_emits_escape_not_the_launch_cycle(self):
        sim = weak_reentry_scene()
        sim.run(90)
        actions = self.start_actions(sim)
        self.assertTrue(actions)
        self.assertTrue(all(action.get("key") == "Escape" and action.get("tool") == "press_key" for action in actions))
        self.assertTrue(any(action.get("key") == "Escape" for action in actions))
        self.assertFalse(any(action.get("key") in ("Space", "Enter") for action in actions))
        self.assertFalse(any(action.get("tool") == "click" for action in actions))
        self.assertNotEqual(sim.loop.mode, Mode.START_MENU)

    def test_a_non_gated_enter_menu_path_also_uses_escape(self):
        sim = weak_reentry_scene()
        sim.run(45)
        self.assertTrue(sim.loop._has_left_start_menu)
        sim.loop._enter_menu(adopt_page=True)
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertTrue(sim.loop._post_leave_escape_only)
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})

    def test_audit_presence_alone_is_not_a_strong_reentry(self):
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertTrue(sim.loop._has_left_start_menu)
        sim.loop._audit = object()
        sim.loop._enter_menu(continuous=True)
        self.assertTrue(sim.loop._post_leave_escape_only)
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})

    def test_audit_proven_unresponsive_page_uses_escape(self):
        sim = weak_reentry_scene()
        sim.run(30)
        remembered = dict(sim.loop.memory.game.menu_exit_action)
        self.assertEqual(remembered, {"tool": "press_key", "key": "Space"})
        sim.loop._unresponsive_page = True
        sim.loop._enter_menu(adopt_page=True)
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertTrue(sim.loop._post_leave_escape_only)
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})

    def test_a_proven_false_launch_withdrawal_uses_escape(self):
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertIsNotNone(sim.loop._audit)
        sim.loop._withdraw_launch()
        self.assertTrue(sim.loop._unresponsive_page)
        self.assertTrue(sim.loop._has_left_start_menu)
        self.assertTrue(sim.loop._post_leave_escape_only)
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})

    def test_soft_page_left_reload_uses_escape(self):
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertTrue(sim.loop._has_left_start_menu)
        sim.last = {"tool": "skip", "dropped": "reload"}
        sim.step()
        self.assertTrue(sim.loop._has_left_start_menu)
        self.assertTrue(sim.loop._post_leave_escape_only, "a page-left reload is not strong re-entry evidence")
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})

    def test_soft_page_left_reload_never_emits_launch_candidates(self):
        sim = weak_reentry_scene()
        sim.run(30)
        remembered = dict(sim.loop.memory.game.menu_exit_action)
        sim.last = {"tool": "skip", "ok": True, "dropped": [{"tool": None, "code": "reload", "reason": "page left"}]}
        sim.run(40)
        actions = self.start_actions(sim, after=30)
        self.assertTrue(actions)
        self.assertTrue(all(action == {"tool": "press_key", "key": "Escape"} for action in actions))
        self.assertNotIn(remembered, actions, "the remembered launch is not replayed after a page-left reload")
        self.assertFalse(any(action.get("key") in ("Space", "Enter") for action in actions))
        self.assertFalse(any(action.get("tool") == "click" for action in actions))

    def test_repeated_soft_reload_keeps_escape_restore_and_can_resume(self):
        """A second soft reload while already Escape-only must not clobber restore_verified (Bugbot High)."""
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertTrue(sim.loop._verified_launch)
        sim.last = {"tool": "skip", "dropped": "reload"}
        sim.step()
        self.assertTrue(sim.loop._in_menu)
        self.assertTrue(sim.loop._post_leave_escape_only)
        self.assertTrue(sim.loop._post_leave_escape_restore_verified)
        sim.last = {"tool": "skip", "ok": True, "dropped": [{"tool": None, "code": "reload", "reason": "page left"}]}
        sim.step()
        self.assertTrue(sim.loop._in_menu)
        self.assertTrue(sim.loop._post_leave_escape_only)
        self.assertTrue(
            sim.loop._post_leave_escape_restore_verified,
            "repeated soft reload while already in menu must not clear restore_verified",
        )
        sim.loop._resume_from_escape()
        self.assertFalse(sim.loop._in_menu, "Escape surface change must still be able to resume play")
        self.assertTrue(sim.loop._verified_launch)
        self.assertFalse(sim.loop._post_leave_escape_only)

    def test_frozen_clock_after_a_verified_leave_keeps_the_escape_policy(self):
        """The cavebots death shape with dropped=0: the reload's first observation freezes the clock and carries no
        action echo. That is not a new game — the gate, the remembered launch and the Escape policy must survive."""
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertTrue(sim.loop._has_left_start_menu)
        games = sim.loop.game_count
        remembered = dict(sim.loop.memory.game.menu_exit_action)
        sim.loop._enter_menu(adopt_page=True)  # the death/reload page already brought the loop back to START_MENU
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertTrue(sim.loop._post_leave_escape_only)
        sim.last = {}  # the post-reload observation carries no action echo
        frozen = sim.step(elapsed=sim.loop._last_elapsed)  # and the clock did not move
        self.assertEqual(frozen, {"tool": "press_key", "key": "Escape"})
        self.assertEqual(sim.loop.game_count, games, "a frozen clock is not a new game")
        self.assertTrue(sim.loop._has_left_start_menu)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, remembered)
        self.assertTrue(sim.loop._post_leave_escape_only)
        sim.run(40)
        actions = self.start_actions(sim, after=30)
        self.assertTrue(actions)
        self.assertTrue(all(action == {"tool": "press_key", "key": "Escape"} for action in actions))
        self.assertNotIn(remembered, actions, "the remembered launch is not replayed after a frozen-clock obs")
        self.assertFalse(any(action.get("key") in ("Space", "Enter") for action in actions))
        self.assertFalse(any(action.get("tool") == "click" for action in actions))

    def test_the_post_leave_ban_is_structural_in_launch_action(self):
        """The ban is a live condition on the verified-leave gate, not a per-entry flag write: no state a menu-entry
        path can lose re-opens the launch plan. Only the hard-relaunch arm (`_strong_reentry`) does."""
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertTrue(sim.loop._has_left_start_menu)
        sim.loop._enter_menu(adopt_page=True)
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertTrue(sim.loop._post_leave_escape_only)
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})
        self.assertFalse(sim.loop._strong_reentry)
        sim.loop._strong_reentry = False  # even with bookkeeping lost, the live gate still bans the plan
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})
        sim.loop._strong_reentry = True  # only the hard-relaunch arm re-opens the remembered launch
        self.assertFalse(sim.loop._post_leave_escape_only)
        self.assertEqual(sim.loop._launch_action(), dict(sim.loop.memory.game.menu_exit_action))

    def test_hard_relaunch_arm_is_consumed_by_leaving_the_menu(self):
        """A hard relaunch allows one re-entry; once the menu is left again, ordinary returns are Escape-only."""
        sim = weak_reentry_scene()
        sim.run(30)
        remembered = dict(sim.loop.memory.game.menu_exit_action)
        sim.last = {"tool": "skip", "dropped": "relaunch"}
        sim.step()
        self.assertFalse(sim.loop._post_leave_escape_only, "the hard relaunch armed the entry")
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertEqual(sim.loop._launch_action(), remembered)
        sim.loop._leave_menu()
        self.assertFalse(sim.loop._in_menu)
        sim.loop._enter_menu(continuous=True)  # an ordinary return afterwards
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertTrue(sim.loop._post_leave_escape_only, "the arm must not stick past the exit")
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})

    def test_the_ban_arms_on_the_first_leave_even_before_verification(self):
        """The ban arms on the first `_leave_menu` — tentative or verified — not only on `_commit_launch`."""
        sim = weak_reentry_scene()
        sim.run(12)  # the first attempt went out, nothing verified yet
        self.assertFalse(sim.loop._has_left_start_menu)
        sim.loop._confirm_action = {"tool": "press_key", "key": "Space"}
        sim.loop._leave_menu()
        self.assertTrue(sim.loop._has_left_start_menu, "the first leave arms the ban, tentative or not")
        sim.loop._enter_menu(continuous=True)
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertTrue(sim.loop._post_leave_escape_only)
        self.assertEqual(sim.loop._launch_action(), {"tool": "press_key", "key": "Escape"})

    def test_a_tentative_leave_that_reverts_is_escape_only_afterwards(self):
        """The pre-commit false-menu window: a page opens and snaps back. The re-entry must not walk the plan again."""
        sim = false_menu_scene()
        sim.run(60)
        self.assertTrue(sim.loop._has_left_start_menu, "the first leave arms the ban even though it reverted")
        self.assertIsNone(sim.loop.memory.game.menu_exit_action, "the false exit never verified")
        actions = self.start_actions(sim, after=sim.attempts()[0] + 1)
        self.assertTrue(actions)
        self.assertTrue(all(is_escape_or_edge_click(action) for action in actions))
        self.assertTrue(all(action == ESCAPE for action in actions[:ESCAPE_STUCK_AFTER]), actions[:6])
        self.assertFalse(any(action.get("key") in ("Space", "Enter") for action in actions))

    def test_an_unverified_launch_is_escape_only_afterwards(self):
        """A launch that left for a static page and never verified re-enters Escape-only, not the plan walk."""
        sim = static_page_scene()
        sim.run(160)
        self.assertTrue(sim.loop._has_left_start_menu, "the unverified leave still arms the ban")
        self.assertIsNone(sim.loop.memory.game.menu_exit_action, "the static page never verified")
        actions = self.start_actions(sim, after=sim.attempts()[0] + 1)
        self.assertTrue(actions)
        self.assertTrue(all(is_escape_or_edge_click(action) for action in actions))
        self.assertTrue(all(action == ESCAPE for action in actions[:ESCAPE_STUCK_AFTER]), actions[:6])
        self.assertFalse(any(action.get("key") in ("Space", "Enter") for action in actions))

    def test_sticky_escape_escalates_to_generic_back_clicks_and_returns_to_escape(self):
        """F32: after ESCAPE_STUCK_AFTER failed Escapes the loop rotates the generic edge/button clicks, bounded by the
        burst cap, and gives Escape another turn after a full rotation. Never the launch candidates."""
        sim = weak_reentry_scene()
        sim.run(30)
        loop = sim.loop
        loop._enter_menu(adopt_page=True)
        loop._idle_left = 0
        loop._cooldown_left = 0
        loop._post_leave_escape_failures = ESCAPE_STUCK_AFTER
        clicks = [loop._launch_action() for _ in range(4)]
        self.assertEqual([c["tool"] for c in clicks], ["click"] * 4)
        for c in clicks:
            rx, ry = round(c["x"] / 1599, 2), round(c["y"] / 899, 2)
            self.assertIn((rx, ry), EDGE_CLICK_RATIOS)
            self.assertNotEqual((rx, ry), (0.5, 0.5), "never the centre click")
        self.assertEqual(loop._post_leave_escape_failures, 0, "a full rotation gives Escape another turn")
        self.assertEqual(loop._launch_action(), ESCAPE)

    def test_escalation_click_recovers_play_from_a_sticky_game_over_page(self):
        """The cavebots v16 shape: a false leave to a game-over page that ignores Escape; the bottom-centre button
        (first generic back click) restarts the game and play resumes — without Space/Enter/centre clicks."""
        rng = random.Random(13)
        menu = flat(40)
        page = offset(menu, 0.06)

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            button = next(
                (
                    t
                    for t, a in enumerate(sim.actions)
                    if a.get("tool") == "click" and round(a.get("y", 0) / 899, 2) == 0.9 and sim.modes[t] == "start_menu"
                ),
                None,
            )
            if button is not None and i >= button + 2:
                return living_game(i, rng, base=menu, shift=0.05)
            return noisy(page, 0.0, rng)

        sim = Sim(scene)
        sim.run(240)
        loop = sim.loop
        self.assertIsNotNone(loop.memory.game.menu_exit_action, "the escalation click recovered play")
        self.assertEqual(loop.memory.game.menu_exit_action["tool"], "click")
        rx, ry = round(loop.memory.game.menu_exit_action["x"] / 1599, 2), round(loop.memory.game.menu_exit_action["y"] / 899, 2)
        self.assertIn((rx, ry), EDGE_CLICK_RATIOS)
        menu_actions = self.start_actions(sim)
        self.assertTrue(all(is_escape_or_edge_click(action) for action in menu_actions))
        self.assertTrue(all(action == ESCAPE for action in menu_actions[:ESCAPE_STUCK_AFTER]), menu_actions[:6])
        self.assertFalse(any(action.get("key") in ("Space", "Enter") for action in menu_actions))
        self.assertFalse(sim.loop._in_menu, "play resumed")
        self.assertNotEqual(sim.modes[-1], "start_menu")

    def test_escape_attributed_rescue_after_reverted_leave_still_leaves_start_menu(self):
        """F31 Bugbot High: arming on a tentative leave snapshots restore_verified=False on re-entry.

        Escape surface-change still stays in START_MENU (same as withdrawal secondary-page policy; cutting menus
        must not flood inputs). But when rescue sees far+alive gameplay under a look-alike and would attribute
        BACK_KEY, it must leave without re-entering the `_resume_from_escape` stay — otherwise the episode traps.
        """
        sim = false_menu_scene()
        sim.run(60)
        loop = sim.loop
        self.assertTrue(loop._has_left_start_menu)
        self.assertTrue(loop._post_leave_escape_only)
        self.assertFalse(loop._post_leave_escape_restore_verified)
        self.assertFalse(loop._unresponsive_page)
        # Escape surface-change path still stays (not a permanent trap by itself — rescue is the exit).
        loop._confirm_action = {"tool": "press_key", "key": "Escape"}
        loop._leave_menu()
        self.assertTrue(loop._in_menu, "Escape surface-change without restore_verified stays in START_MENU")

        sim = false_menu_scene()
        sim.run(60)
        loop = sim.loop
        loop._last_attempt = {"tool": "press_key", "key": "Escape"}
        loop._rescue_launch()
        self.assertFalse(loop._in_menu, "Escape-attributed rescue must leave when restore_verified is False")
        self.assertIsNotNone(loop._tentative)

    def test_withdrawal_escape_still_stays_in_start_menu(self):
        """A proven withdrawal keeps the stay-in-menu Escape resume: secondary pages are not play."""
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertIsNotNone(sim.loop._audit)
        sim.loop._withdraw_launch()
        self.assertTrue(sim.loop._unresponsive_page)
        self.assertTrue(sim.loop._post_leave_escape_only)
        self.assertFalse(sim.loop._post_leave_escape_restore_verified)
        sim.loop._confirm_action = {"tool": "press_key", "key": "Escape"}
        sim.loop._leave_menu()
        self.assertTrue(sim.loop._in_menu, "withdrawal Escape advancing a secondary page stays in START_MENU")
        self.assertEqual(sim.loop.mode, Mode.START_MENU)
        # Withdrawal blocks rescue; even a forced call must not open LaunchPlan via Escape attribution.
        self.assertTrue(sim.loop._rescue_blocked)

    def test_hard_relaunch_keeps_remembered_relaunch(self):
        sim = weak_reentry_scene()
        sim.run(30)
        remembered = dict(sim.loop.memory.game.menu_exit_action)
        self.assertEqual(remembered, {"tool": "press_key", "key": "Space"})
        sim.last = {"tool": "skip", "dropped": "relaunch"}
        sim.step()
        self.assertTrue(sim.loop._has_left_start_menu)
        self.assertFalse(sim.loop._post_leave_escape_only, "a hard relaunch is strong re-entry evidence")
        sim.loop._idle_left = 0
        sim.loop._cooldown_left = 0
        self.assertEqual(sim.loop._launch_action(), remembered)

    def test_new_game_resets_the_gate_and_escape_policy(self):
        sim = weak_reentry_scene()
        sim.run(30)
        self.assertTrue(sim.loop._has_left_start_menu)
        sim.loop._last_elapsed = 100.0
        sim.step()
        self.assertFalse(sim.loop._has_left_start_menu)
        self.assertFalse(sim.loop._post_leave_escape_only)
        self.assertEqual(sim.loop.mode, Mode.START_MENU)

    def test_opaque_game_ids_have_identical_escape_trajectory(self):
        outcomes = []
        for game_id in ("opaque-a", "opaque-b"):
            sim = weak_reentry_scene()
            sim.info["game_id"] = game_id
            sim.run(90)
            outcomes.append((self.start_actions(sim), sim.loop.mode.value, sim.loop._has_left_start_menu))
        self.assertEqual(outcomes[0], outcomes[1])


if __name__ == "__main__":
    unittest.main()
