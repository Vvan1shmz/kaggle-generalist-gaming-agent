"""After a post-leave menu return the scene tracker keeps a valid reference while the secondary Escape response is detected.

Only an explicit hard relaunch (a dropped `relaunch`) may replay the remembered launch. Ordinary returns — including a
dropped page-left `reload` — use Escape. Parameters (launch shift 0.03-0.2, latency 1-6 ticks) are generic examples.
Synthetic thumbnails through the decoder hook: no Pillow needed.
"""

import random
import unittest

from agent.launch import IDLE_TICKS, REENTRY_IDLE_TICKS, LaunchPolicy
from agent.play_loop import PlayLoop
from tests.synthetic import Sim, living_game, noisy, pattern

SPACE = {"tool": "press_key", "key": "Space"}
ESCAPE = {"tool": "press_key", "key": "Escape"}
SHIFTS = (0.03, 0.05, 0.08, 0.12, 0.2)
LATENCIES = (1, 2, 3, 4, 6)


def textured(seed):
    rng = random.Random(seed + 100)
    return [rng.uniform(80, 170) for _ in range(576)]


class Episode:
    """Two launches separated by a game: records when the loop left START_MENU each time."""

    def __init__(self, shift, latency, noise=0.002, game_ticks=40, static_over=False, seed=1, ticks=200, policy=None):
        self.rng = random.Random(seed)
        self.menu = textured(seed)
        self.over = pattern(seed + 50)
        self.shift, self.latency, self.noise = shift, latency, noise
        self.game_ticks, self.static_over, self.ticks = game_ticks, static_over, ticks
        self.phase, self.launches, self.used, self.game_start, self.returned_at = "menu", 0, -1, 0, None
        self.sim = Sim(self.scene)
        if policy is not None:
            self.sim.loop = PlayLoop(decoder=self.sim.bank.decoder, policy=policy)
        self.references_at_attempts = []
        self.sim.run(0)

    def scene(self, i, sim):
        fresh = [t for t in sim.attempts() if t > self.used]
        if self.phase == "menu" and fresh and i >= fresh[0] + self.latency and self.launches < 2:
            self.phase, self.game_start, self.used = "game", i, sim.attempts()[-1]
            self.launches += 1
        if self.phase == "game" and i - self.game_start >= self.game_ticks:
            self.phase = "menu"
            self.returned_at = self.returned_at or i
        if self.phase == "game":
            return living_game(i, self.rng, base=self.menu, shift=self.shift)
        if self.static_over and self.launches >= 1:
            return noisy(self.over, self.noise, self.rng)
        return noisy(self.menu, self.noise, self.rng)

    def run(self):
        for _ in range(self.ticks):
            action = self.sim.step()
            if action["tool"] != "skip" and self.sim.modes[-1] == "start_menu":
                self.references_at_attempts.append(self.sim.loop._tracker.reference is not None)
        return self

    def runs(self):
        out, prev = [], None
        for i, mode in enumerate(self.sim.modes):
            if mode != prev:
                out.append((i, mode))
                prev = mode
        return out

    def first_left(self):
        return next((i for i, m in self.runs() if m != "start_menu"), None)

    def reentry(self):
        return next((i for i, m in self.runs() if m == "start_menu" and self.returned_at is not None and i > self.returned_at), None)

    def second_left(self):
        again = self.reentry()
        if again is None:
            return None
        return next((i for i, m in self.runs() if m != "start_menu" and i > again), None)

    def second_attempt(self):
        again = self.reentry()
        return None if again is None else next((t for t in self.sim.attempts() if t >= again), None)


class ReplayAfterReturnTest(unittest.TestCase):
    def test_post_leave_escape_is_detected_as_fast_as_the_first_launch(self):
        for shift in SHIFTS:
            for latency in LATENCIES:
                with self.subTest(shift=shift, latency=latency):
                    episode = Episode(shift, latency).run()
                    first_attempt = episode.sim.attempts()[0]
                    self.assertIsNotNone(episode.first_left())
                    first_lag = episode.first_left() - first_attempt
                    second_attempt = episode.second_attempt()
                    self.assertIsNotNone(second_attempt, "the loop re-entered START_MENU and attempted again")
                    second_left = episode.second_left()
                    self.assertIsNotNone(second_left, "the replay launch was re-detected")
                    self.assertLessEqual(second_left - second_attempt, first_lag + 2, "small lag only")
                    learned = episode.sim.loop.memory.game.menu_exit_action
                    self.assertIsNotNone(learned)
                    self.assertEqual(episode.sim.actions[second_attempt], ESCAPE, "post-leave returns use Escape")
                    self.assertNotEqual(episode.sim.actions[second_attempt], learned, "the launch is not replayed")

    def test_return_to_the_menu_is_noticed_quickly_and_the_pause_before_escape_is_short(self):
        episode = Episode(0.05, 2).run()
        again = episode.reentry()
        self.assertLessEqual(again - episode.returned_at, 4)
        self.assertLessEqual(episode.second_attempt() - again, REENTRY_IDLE_TICKS + 1)
        self.assertLess(REENTRY_IDLE_TICKS, IDLE_TICKS)

    def test_the_game_over_page_is_a_different_static_screen(self):
        for shift in SHIFTS:
            for latency in (1, 2, 4, 6):
                with self.subTest(shift=shift, latency=latency):
                    episode = Episode(shift, latency, static_over=True, ticks=240).run()
                    second_attempt = episode.second_attempt()
                    self.assertIsNotNone(second_attempt)
                    second_left = episode.second_left()
                    self.assertIsNotNone(second_left, "re-detected after the static return too")
                    first_lag = episode.first_left() - episode.sim.attempts()[0]
                    self.assertLessEqual(second_left - second_attempt, first_lag + 2)

    def test_every_attempt_after_a_re_entry_has_a_reference_frame(self):
        for static_over in (False, True):
            with self.subTest(static_over=static_over):
                episode = Episode(0.05, 2, static_over=static_over, ticks=240).run()
                self.assertTrue(episode.references_at_attempts)
                self.assertTrue(all(episode.references_at_attempts))

    def test_the_idle_model_survives_the_return(self):
        episode = Episode(0.05, 2)
        loop = episode.sim.loop
        for _ in range(120):
            episode.sim.step()
            if episode.returned_at is not None and loop._in_menu:
                break
        self.assertTrue(loop._in_menu)
        self.assertIsNotNone(episode.returned_at)
        self.assertTrue(loop._tracker.model_valid)
        self.assertEqual(loop.memory.game.menu_exit_action, SPACE)

    def test_noisy_menus_and_long_games_still_observe_the_escape_response(self):
        for noise, game_ticks in ((0.0, 25), (0.005, 90), (0.01, 50)):
            with self.subTest(noise=noise, game_ticks=game_ticks):
                episode = Episode(0.12, 2, noise=noise, game_ticks=game_ticks, ticks=260).run()
                second_attempt = episode.second_attempt()
                self.assertIsNotNone(second_attempt)
                self.assertLessEqual(episode.second_left() - second_attempt, 6)

    def test_the_reference_is_valid_even_when_the_attempt_follows_the_re_entry_immediately(self):
        """No pause at all after the return (the situation of the original bug): the attempt goes out on the very tick
        the loop re-enters the menu, so the tracker must already hold the returned frame as its reference."""
        policy = LaunchPolicy(idle_ticks=0, reentry_idle_ticks=0)
        for shift in (0.03, 0.05, 0.08):
            for latency in (2, 4):
                with self.subTest(shift=shift, latency=latency):
                    episode = Episode(shift, latency, policy=policy).run()
                    second_attempt = episode.second_attempt()
                    self.assertIsNotNone(second_attempt)
                    self.assertLessEqual(second_attempt - episode.reentry(), 1)
                    self.assertIsNotNone(episode.second_left())
                    self.assertLessEqual(episode.second_left() - second_attempt, latency + 4)
                    self.assertTrue(all(episode.references_at_attempts))

    def test_a_flicker_that_reverts_leaves_a_valid_reference_for_the_next_attempt(self):
        rng = random.Random(4)
        menu = textured(4)

        def scene(i, sim):
            first = sim.first_input()
            if first is not None and sim.attempts() and len(sim.attempts()) == 1 and first + 2 <= i <= first + 9:
                return living_game(i, rng, base=menu, shift=0.06)
            second = sim.attempts()[1] if len(sim.attempts()) > 1 else None
            if second is not None and i >= second + 2:
                return living_game(i, rng, base=menu, shift=0.06)
            return noisy(menu, 0.002, rng)

        sim = Sim(scene)
        references = []
        for _ in range(120):
            action = sim.step()
            if action["tool"] != "skip" and sim.modes[-1] == "start_menu":
                references.append(sim.loop._tracker.reference is not None)
        self.assertTrue(all(references))
        self.assertNotEqual(sim.modes[-1], "start_menu", "the second attempt's launch was detected")

    def test_death_by_reload_code_replays_with_the_full_idle_phase(self):
        """A reload breaks continuity: the menu is observed again for the full idle phase before the replay."""
        sim = Sim(lambda i, s: noisy(textured(2), 0.002, random.Random(i)))
        sim.run(30)
        loop = sim.loop
        loop.memory.game.menu_exit_action = dict(SPACE)
        sim.last = {"tool": "skip", "ok": True, "dropped": [{"tool": None, "code": "reload", "reason": "page left"}]}
        base_tick = len(sim.actions)
        sim.run(IDLE_TICKS + 4)
        replay = [i for i in sim.attempts() if i >= base_tick]
        self.assertTrue(replay)
        self.assertGreaterEqual(replay[0] - base_tick, IDLE_TICKS - 1)
        self.assertEqual(sim.actions[replay[0]], SPACE)


if __name__ == "__main__":
    unittest.main()
