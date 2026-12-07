"""Click-opened Settings/Credits/help pages need more than one UI response before they count as a game launch."""

from __future__ import annotations

import random
import unittest

from agent.play_loop import Mode
from tests.synthetic import Sim, flat, living_game, noisy, offset, pattern


def click_launch_scene(after, seed: int = 21):
    rng = random.Random(seed)
    menu = flat(40)

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 2:
            return noisy(menu, 0.002, rng)
        return after(i, sim, first, menu, rng)

    return Sim(scene, controls="Arrow keys to move. Click Play to start.")


class ClickLaunchVerificationTest(unittest.TestCase):
    def test_a_real_click_launched_play_surface_still_verifies_through_life(self):
        sim = click_launch_scene(
            lambda i, s, first, menu, rng: living_game(i, rng, base=menu, shift=0.05),
            seed=22,
        )
        committed = []
        original = sim.loop._commit_launch
        sim.loop._commit_launch = lambda action: (committed.append(dict(action)), original(action))[1]
        sim.run(80)
        first = sim.actions[sim.first_input()]
        self.assertEqual(first["tool"], "click")
        self.assertTrue(committed)
        self.assertTrue(sim.loop._verified_launch)
        self.assertEqual(sim.loop.memory.game.menu_exit_action, first)
        self.assertNotIn(Mode.START_MENU.value, sim.modes[20:])

    def secondary_page_scene(self, page, game_id: str, seed: int = 21):
        menu = flat(40)
        settings = offset(menu, 0.05)

        def scene(i, sim, first, unused_menu, rng):
            arrows = [
                j
                for j in range(first + 1, i)
                if sim.actions[j]["tool"] == "press_key"
                and str(sim.actions[j].get("key", "")).startswith("Arrow")
            ]
            return noisy(page if arrows else settings, 0.0, rng)

        sim = click_launch_scene(scene, seed=seed)
        sim.info["game_id"] = game_id
        return sim

    def test_settings_and_credits_like_pages_do_not_commit_a_single_ui_response(self):
        menu = flat(40)
        pages = {
            "settings-like": offset(menu, 0.12),
            "credits-like": pattern(31),
        }
        for label, page in pages.items():
            with self.subTest(page=label):
                sim = self.secondary_page_scene(page, game_id=f"opaque-{label}")
                committed = []
                original = sim.loop._commit_launch
                sim.loop._commit_launch = lambda action: (committed.append(dict(action)), original(action))[1]
                sim.run(180)
                first = sim.actions[sim.first_input()]
                self.assertEqual(first["tool"], "click")
                self.assertEqual(committed, [], "one navigation response must not verify the page")
                self.assertFalse(sim.loop._verified_launch)
                self.assertIsNone(sim.loop.memory.game.menu_exit_action)
                self.assertIn("click@0.50,0.50", sim.loop.memory.game.bad_keys)
                self.assertIn(Mode.START_MENU.value, sim.modes[40:])
                later = [sim.actions[i] for i in sim.attempts() if i > sim.modes.index(Mode.START_MENU.value, 40)]
                self.assertTrue(later)
                self.assertNotEqual(later[0].get("tool"), "click")

    def test_opaque_game_ids_do_not_change_the_secondary_page_verdict(self):
        menu = flat(40)
        outcomes = []
        for game_id in ("opaque-a", "opaque-b"):
            sim = self.secondary_page_scene(offset(menu, 0.12), game_id=game_id)
            committed = []
            original = sim.loop._commit_launch
            sim.loop._commit_launch = lambda action: (committed.append(dict(action)), original(action))[1]
            sim.run(140)
            first = sim.actions[sim.first_input()]
            outcomes.append((committed, sim.loop._verified_launch, sim.loop.memory.game.menu_exit_action, first["tool"]))
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0][0], [])
        self.assertFalse(outcomes[0][1])

    def test_an_animated_secondary_page_is_not_verified_by_isolated_ui_updates(self):
        menu = flat(40)

        def scene(i, sim, first, unused_menu, rng):
            return noisy(pattern(90 + max(0, i - first) // 20), 0.0, rng)

        sim = click_launch_scene(scene, seed=31)
        committed = []
        original = sim.loop._commit_launch
        sim.loop._commit_launch = lambda action: (committed.append(dict(action)), original(action))[1]
        sim.run(180)
        self.assertEqual(committed, [])
        self.assertFalse(sim.loop._verified_launch)
        self.assertIsNone(sim.loop.memory.game.menu_exit_action)
        self.assertIn(Mode.START_MENU.value, sim.modes[40:])


if __name__ == "__main__":
    unittest.main()
