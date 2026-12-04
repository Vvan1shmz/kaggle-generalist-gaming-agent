"""A static gameplay surface is not evidence that the launch returned to the menu.

The scenarios are synthetic and game-agnostic: a dense maze/board-like texture and a sparse game-over page. They pin the
single distinction used by the static-return fallback, not any game layout or name.
"""

import json
import math
import random
import unittest
from pathlib import Path

from agent.jpeg_thumb import decode_jpeg_thumbnail
from agent.play_loop import MAX_COHERENT_SURFACE_EXEMPTIONS, Mode
from agent.scene import (
    GRID_HEIGHT,
    GRID_WIDTH,
    SURFACE_EDGE_STEP,
    SURFACE_MIN_COHERENCE,
    SURFACE_MIN_EDGE_SHARE,
    SURFACE_MIN_STDDEV,
    is_coherent_surface,
)
from tests.synthetic import H, W, Sim, flat, living_game, noisy, pattern, rect

DATA = Path(__file__).resolve().parent / "data"
GOLDEN = json.loads((DATA / "golden_thumbnails.json").read_text())["frames"]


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


def striped_edge_page(period: int, horizontal_period: int = 9) -> list[float]:
    """Isolated bright columns plus isolated bright rows: edge share is controlled mostly by `period`."""
    return [
        float(
            100
            + (55 if x % period == 0 else 0)
            + (40 if y % horizontal_period == 0 else 0)
        )
        for y in range(GRID_HEIGHT)
        for x in range(GRID_WIDTH)
    ]


def coherent_checker_mix(checker_amplitude: float) -> list[float]:
    """Low-frequency blocks plus a fine checker term; the latter tunes spatial coherence."""
    return [
        float(
            120
            + (45 if (x // 4 + y // 3) % 2 == 0 else -45)
            + (checker_amplitude if (x + y) % 2 == 0 else -checker_amplitude)
        )
        for y in range(GRID_HEIGHT)
        for x in range(GRID_WIDTH)
    ]


def smooth_bilinear_gradient() -> list[float]:
    return [
        float(20 + 100 * x / (GRID_WIDTH - 1) + 115 * y / (GRID_HEIGHT - 1))
        for y in range(GRID_HEIGHT)
        for x in range(GRID_WIDTH)
    ]


def smooth_radial_gradient() -> list[float]:
    radius = math.hypot(GRID_WIDTH / 2, GRID_HEIGHT / 2)
    return [
        float(20 + 215 * min(1.0, math.hypot(x - GRID_WIDTH / 2, y - GRID_HEIGHT / 2) / radius))
        for y in range(GRID_HEIGHT)
        for x in range(GRID_WIDTH)
    ]


def surface_metrics(grid):
    mean = sum(grid) / len(grid)
    stddev = math.sqrt(sum((value - mean) ** 2 for value in grid) / len(grid))

    def axis(dx: int, dy: int):
        pairs = [
            (grid[y * GRID_WIDTH + x], grid[(y + dy) * GRID_WIDTH + x + dx])
            for y in range(GRID_HEIGHT - dy)
            for x in range(GRID_WIDTH - dx)
        ]
        edge_share = sum(abs(a - b) > SURFACE_EDGE_STEP for a, b in pairs) / len(pairs)
        covariance = sum((a - mean) * (b - mean) for a, b in pairs) / len(pairs)
        return edge_share, covariance / (stddev * stddev)

    edge_x, coherent_x = axis(1, 0)
    edge_y, coherent_y = axis(0, 1)
    return stddev, edge_x, edge_y, coherent_x, coherent_y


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


class RealFrameSurfaceClassificationTest(unittest.TestCase):
    def test_real_frames_keep_the_calibrated_classification_with_both_thumbnail_sources(self):
        expected = {
            "cavebots-pil-final.jpg": False,
            "cavebots-nopil-final.jpg": False,
            "blarglike-pil-final.jpg": True,
            "blarglike-nopil-final.jpg": True,
            "off_line-pil-final.jpg": True,
            "off_line-nopil-final.jpg": True,
        }
        for name, wanted in expected.items():
            with self.subTest(frame=name):
                self.assertEqual(is_coherent_surface(GOLDEN[name]["thumbnail"]), wanted)
                self.assertEqual(is_coherent_surface(decode_jpeg_thumbnail((DATA / name).read_bytes())), wanted)


class SurfaceBoundaryTest(unittest.TestCase):
    def test_edge_share_threshold_flips_the_classification_near_its_boundary(self):
        below = surface_metrics(striped_edge_page(31))
        above = surface_metrics(striped_edge_page(20))
        self.assertLess(below[1], SURFACE_MIN_EDGE_SHARE)
        self.assertGreater(above[1], SURFACE_MIN_EDGE_SHARE)
        for metrics in (below, above):
            self.assertGreaterEqual(metrics[0], SURFACE_MIN_STDDEV)
            self.assertGreaterEqual(metrics[2], SURFACE_MIN_EDGE_SHARE)
            self.assertGreaterEqual(metrics[3], SURFACE_MIN_COHERENCE)
            self.assertGreaterEqual(metrics[4], SURFACE_MIN_COHERENCE)
        self.assertFalse(is_coherent_surface(striped_edge_page(31)))
        self.assertTrue(is_coherent_surface(striped_edge_page(20)))

    def test_coherence_threshold_flips_the_classification_near_its_boundary(self):
        above = surface_metrics(coherent_checker_mix(15))
        below = surface_metrics(coherent_checker_mix(20))
        self.assertGreater(above[4], SURFACE_MIN_COHERENCE)
        self.assertLess(below[4], SURFACE_MIN_COHERENCE)
        for metrics in (above, below):
            self.assertGreaterEqual(metrics[0], SURFACE_MIN_STDDEV)
            self.assertGreaterEqual(metrics[1], SURFACE_MIN_EDGE_SHARE)
            self.assertGreaterEqual(metrics[2], SURFACE_MIN_EDGE_SHARE)
            self.assertGreaterEqual(metrics[3], SURFACE_MIN_COHERENCE)
        self.assertTrue(is_coherent_surface(coherent_checker_mix(15)))
        self.assertFalse(is_coherent_surface(coherent_checker_mix(20)))

    def test_smooth_gradients_bound_the_heuristic(self):
        bilinear = surface_metrics(smooth_bilinear_gradient())
        radial = surface_metrics(smooth_radial_gradient())
        self.assertLess(bilinear[1], SURFACE_MIN_EDGE_SHARE)
        self.assertFalse(is_coherent_surface(smooth_bilinear_gradient()))
        # A radial gradient has strong changes on both axes and therefore passes the structural test. This is documented
        # as a known limitation; the per-game exemption cap keeps the resulting STUCK episode bounded.
        self.assertGreaterEqual(radial[1], SURFACE_MIN_EDGE_SHARE)
        self.assertGreaterEqual(radial[2], SURFACE_MIN_EDGE_SHARE)
        self.assertTrue(is_coherent_surface(smooth_radial_gradient()))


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
