"""A static gameplay surface is not evidence that the launch returned to the menu.

The scenarios are synthetic and game-agnostic: a dense maze/board-like texture and a sparse game-over page. They pin the
single distinction used by the static-return fallback, not any game layout or name.
"""

import random
import unittest

from agent.play_loop import MAX_COHERENT_SURFACE_EXEMPTIONS, Mode
from agent.scene import is_coherent_surface
from tests.synthetic import H, W, Sim, flat, living_game, noisy, pattern, rect


def textured_surface() -> list[float]:
    levels = (40, 90, 55, 120, 75, 160, 60, 100)
    grid = []
    for y in range(H):
        for x in range(W):
            value = levels[(x // 4 + 2 * (y // 3)) % len(levels)]
            if (x % 4 == 2 and y % 3 != 0) or (y % 3 == 1 and x % 4 in (1, 3)):
                value += 45
            grid.append(float(value))
    return grid


def smooth_illustration_page() -> list[float]:
    grid = flat(45)
    grid = rect(grid, 0, 0, W // 2, H, 75)
    grid = rect(grid, W // 2, 0, W, H, 120)
    grid = rect(grid, 5, 5, 13, 12, 155)
    return rect(grid, 20, 7, 28, 14, 90)


def credits_page() -> list[float]:
    grid = flat(25)
    grid = rect(grid, 0, 3, W, 4, 95)
    grid = rect(grid, 0, 14, W, 15, 95)
    grid = rect(grid, 9, 7, 23, 10, 170)
    return rect(grid, 11, 11, 21, 12, 120)


def fine_checkerboard() -> list[float]:
    return [20.0 if (x + y) % 2 else 220.0 for y in range(H) for x in range(W)]


def static_page_scene(page, start: int):
    rng = random.Random(13)
    menu = flat(40)

    def scene(i, sim):
        first = sim.first_input()
        if first is None or i < first + 2:
            return noisy(menu, 0.002, rng)
        if i >= first + start:
            return page
        return living_game(i, rng, base=menu, shift=0.05)

    return Sim(scene)


class CoherentSurfaceTest(unittest.TestCase):
    def test_dense_texture_is_not_confused_with_sparse_or_illustrated_pages(self):
        self.assertTrue(is_coherent_surface(textured_surface()))
        for page in (smooth_illustration_page(), credits_page(), fine_checkerboard()):
            self.assertFalse(is_coherent_surface(page))
        self.assertFalse(is_coherent_surface(pattern(33)))
        self.assertFalse(is_coherent_surface(flat(40)))

    def test_a_static_surface_stays_in_the_game_within_the_exemption_window(self):
        sim = static_page_scene(textured_surface(), 45)
        sim.run(240)
        first = sim.first_input()
        self.assertIsNotNone(first)
        self.assertTrue(sim.loop._verified_launch)
        self.assertNotIn(Mode.START_MENU.value, sim.modes[first + 45 :])
        self.assertEqual(sim.loop._static_returns, 0)
        self.assertEqual(sim.loop.mode, Mode.STUCK)
        self.assertEqual(sim.loop._coherent_surface_exemptions, MAX_COHERENT_SURFACE_EXEMPTIONS)

    def test_a_coherent_surface_is_not_exempted_beyond_the_per_game_cap(self):
        sim = static_page_scene(textured_surface(), 45)
        sim.run(320)
        first = sim.first_input()
        self.assertIsNotNone(first)
        self.assertEqual(sim.loop._coherent_surface_exemptions, MAX_COHERENT_SURFACE_EXEMPTIONS)
        self.assertEqual(sim.loop._static_returns, 1)
        self.assertIn(Mode.START_MENU.value, sim.modes[first + 45 :])

    def test_a_sparse_static_far_page_still_uses_the_old_static_return(self):
        sim = static_page_scene(rect(flat(40), 8, 7, 24, 10, 220), 30)
        sim.run(220)
        first = sim.first_input()
        self.assertIsNotNone(first)
        self.assertEqual(sim.loop._coherent_surface_exemptions, 0)
        self.assertEqual(sim.loop._static_returns, 1)
        self.assertIn(Mode.START_MENU.value, sim.modes[first + 30 :])


if __name__ == "__main__":
    unittest.main()
