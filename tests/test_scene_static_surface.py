"""A static gameplay surface is not evidence that the launch returned to the menu.

The scenarios are synthetic and game-agnostic: a dense maze/board-like texture and a sparse game-over page. They pin the
single distinction used by the static-return fallback, not any game layout or name.
"""

import random
import unittest

from agent.play_loop import Mode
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


class CoherentSurfaceTest(unittest.TestCase):
    def test_dense_texture_is_not_confused_with_a_sparse_text_page_or_noise(self):
        sparse = rect(flat(40), 8, 7, 24, 10, 220)
        self.assertTrue(is_coherent_surface(textured_surface()))
        self.assertFalse(is_coherent_surface(sparse))
        self.assertFalse(is_coherent_surface(pattern(33)))
        self.assertFalse(is_coherent_surface(flat(40)))

    def test_a_static_surface_far_from_the_menu_stays_in_the_game(self):
        rng = random.Random(13)
        menu = flat(40)
        surface = textured_surface()

        def scene(i, sim):
            first = sim.first_input()
            if first is None or i < first + 2:
                return noisy(menu, 0.002, rng)
            if i >= first + 45:
                return surface
            return living_game(i, rng, base=menu, shift=0.05)

        sim = Sim(scene)
        sim.run(400)
        first = sim.first_input()
        self.assertIsNotNone(first)
        self.assertTrue(sim.loop._verified_launch)
        self.assertNotIn(Mode.START_MENU.value, sim.modes[first + 45 :])
        self.assertEqual(sim.loop._static_returns, 0)
        self.assertEqual(sim.loop.mode, Mode.STUCK)


if __name__ == "__main__":
    unittest.main()
