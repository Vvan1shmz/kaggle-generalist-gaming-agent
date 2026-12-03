"""agent/jpeg_thumb.py: the pure-stdlib JPEG -> 32x18 thumbnail decoder (DC levels plus AC terms where a cell cuts a block), and
its place in `decode_thumbnail`.

Both flavours (with and without Pillow) run the same assertions wherever possible:

* real kit frames (tests/data, 8 final screenshots of 4 games) are checked against golden Pillow thumbnails stored next to
  them (computed once with `Image.open(bytes).convert("L").resize((32, 18), BOX)`), so the error bounds hold without Pillow;
* images written by tests/mini_jpeg.py (a no-Pillow baseline writer with random AC coefficients, restart markers, any
  sampling, and a forward-DCT writer for hard-edged grids) have an exact expected thumbnail (the box average of the pixels);
* images written by Pillow (only when it is importable) are compared with live Pillow.

The error bounds are the measured worst cases with a margin (see the constants). The decoder is exact for the geometry (a
port of Pillow's BOX coefficients, with the AC terms of every block a cell edge cuts integrated exactly over the cell
intersections); the residual error comes from clipping of overshooting pixels (hard 1 px stripes), from the quantised
chroma and from rounding.
"""

from __future__ import annotations

import io
import itertools
import json
import random
import re
import struct
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

import agent.jpeg_thumb as jpeg_thumb
import agent.perception as perception
from agent.jpeg_thumb import MAX_DIMENSION, MAX_PIXELS, decode_jpeg_thumbnail
from agent.perception import (
    FRAME_CHANGE_THRESHOLD,
    compare_frames,
    decode_thumbnail,
    frame_changed,
    frame_difference,
    thumbnail_difference,
)
from tests.jpeg_fixtures import JPEG_BRIGHT, JPEG_DARK
from tests.mini_jpeg import encode_gray_pixels, encode_jpeg, expected_thumbnail

try:
    from PIL import Image, ImageDraw  # type: ignore
except Exception:  # the no-Pillow flavour
    Image = None
    ImageDraw = None

DATA = Path(__file__).resolve().parent / "data"
GOLDEN = json.loads((DATA / "golden_thumbnails.json").read_text())["frames"]
REAL = {name: (DATA / name).read_bytes() for name in sorted(GOLDEN)}

# Measured on the 8 real frames: max |error| 2, mean 0.11 per thumbnail (cycle 1, DC only: 10 and 0.62).
REAL_MAX_ERROR = 3
REAL_MEAN_ERROR = 0.2
# |difference(pure) - difference(Pillow)| over the 28 real pairs: measured 0.00065; same frame via both paths: 0.0004.
REAL_PAIR_DIFFERENCE_ERROR = 0.0012
SAME_FRAME_DIFFERENCE_ERROR = 0.001

needs_pillow = unittest.skipIf(Image is None, "Pillow is not installed (this test compares with live Pillow)")


def pure_thumbnails() -> dict[str, list[int]]:
    return {name: decode_jpeg_thumbnail(data) for name, data in REAL.items()}


PURE = pure_thumbnails()


def errors(a, b) -> tuple[int, float]:
    diffs = [abs(x - y) for x, y in zip(a, b)]
    return max(diffs), sum(diffs) / len(diffs)


def pillow_thumbnail(data: bytes) -> list[int]:
    with Image.open(io.BytesIO(data)) as img:
        return list(img.convert("L").resize((32, 18), Image.Resampling.BOX).tobytes())


def make_image(kind: str, width: int, height: int, seed: int = 1):
    """Deterministic Pillow images: flat, gradient, text (random rectangles + text), edges (1 px stripes), noise."""
    rng = random.Random(seed)
    if kind == "flat":
        return Image.new("RGB", (width, height), (30, 60, 90))
    if kind == "gradient":
        g = Image.linear_gradient("L").resize((width, height))
        return Image.merge("RGB", (g, g.transpose(Image.Transpose.FLIP_LEFT_RIGHT), Image.new("L", (width, height), 128)))
    if kind == "text":
        image = Image.new("RGB", (width, height), (20, 24, 40))
        draw = ImageDraw.Draw(image)
        for _ in range(max(5, width * height // 20000)):
            x, y = rng.randrange(width), rng.randrange(height)
            draw.rectangle((x, y, x + rng.randrange(3, 120), y + rng.randrange(3, 40)), fill=tuple(rng.randrange(256) for _ in range(3)))
            draw.text((x, y), "SCORE 0123 Press Space", fill=(255, 255, 255))
        return image
    if kind == "edges":
        image = Image.new("RGB", (width, height), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        for x in range(0, width, 6):
            draw.line((x, 0, x, height), fill=(255, 255, 255))
        for y in range(0, height, 9):
            draw.line((0, y, width, y), fill=(255, 0, 0))
        return image
    if kind == "noise":
        return Image.merge("RGB", [Image.frombytes("L", (width, height), rng.randbytes(width * height)) for _ in range(3)])
    raise ValueError(kind)


def pillow_jpeg(image, **options) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85, **options)
    return buffer.getvalue()


def patch_sof(data: bytes, height=None, width=None, precision=None, marker=None) -> bytes:
    at = data.index(b"\xff\xc0")
    out = bytearray(data)
    if marker is not None:
        out[at + 1] = marker
    if precision is not None:
        out[at + 4] = precision
    if height is not None:
        out[at + 5 : at + 7] = struct.pack(">H", height)
    if width is not None:
        out[at + 7 : at + 9] = struct.pack(">H", width)
    return bytes(out)


def random_levels(seed: int):
    rng = random.Random(seed)
    grid: dict[tuple[int, int], int] = {}

    def levels(bx: int, by: int) -> int:
        if (bx, by) not in grid:
            grid[(bx, by)] = rng.randint(0, 255)
        return grid[(bx, by)]

    return levels


class RealFramesTest(unittest.TestCase):
    def test_shape_range_and_determinism(self):
        self.assertEqual(len(REAL), 8)
        for name, data in REAL.items():
            thumb = decode_jpeg_thumbnail(data)
            self.assertEqual(len(thumb), 32 * 18, name)
            self.assertTrue(all(isinstance(v, int) and 0 <= v <= 255 for v in thumb), name)
            self.assertEqual(decode_jpeg_thumbnail(data), thumb, name)
            self.assertEqual(decode_jpeg_thumbnail(bytearray(data)), thumb, name)
            self.assertGreater(len(set(thumb)), 1, "a real frame is not a flat grid")

    def test_error_against_the_golden_pillow_thumbnails(self):
        for name, golden in GOLDEN.items():
            worst, mean = errors(PURE[name], golden["thumbnail"])
            self.assertLessEqual(worst, REAL_MAX_ERROR, f"{name}: max error {worst}")
            self.assertLessEqual(mean, REAL_MEAN_ERROR, f"{name}: mean error {mean:.3f}")

    def test_real_frames_cover_the_kit_sizes_and_the_documented_format(self):
        sizes = {tuple(GOLDEN[name]["size"]) for name in GOLDEN}
        self.assertEqual(sizes, {(1600, 1000), (1600, 900), (640, 640)})
        for data in REAL.values():
            self.assertIn(b"\xff\xc0", data)
            self.assertNotIn(b"\xff\xdd", data[:1000])

    def test_difference_between_real_frame_pairs_matches_pillow(self):
        pairs = list(itertools.combinations(sorted(GOLDEN), 2))
        self.assertEqual(len(pairs), 28)
        for a, b in pairs:
            expected = thumbnail_difference(GOLDEN[a]["thumbnail"], GOLDEN[b]["thumbnail"])
            actual = thumbnail_difference(PURE[a], PURE[b])
            self.assertLess(abs(expected - actual), REAL_PAIR_DIFFERENCE_ERROR, f"{a} vs {b}: {expected:.4f} vs {actual:.4f}")

    def test_same_frame_through_both_decoders_is_not_a_change(self):
        for name, golden in GOLDEN.items():
            diff = thumbnail_difference(golden["thumbnail"], PURE[name])
            self.assertLess(diff, SAME_FRAME_DIFFERENCE_ERROR, name)
            self.assertLess(diff, FRAME_CHANGE_THRESHOLD / 4, name)

    def test_moved_or_idle_classification_matches_for_clear_pairs(self):
        clear = 0
        for a, b in itertools.combinations(sorted(GOLDEN), 2):
            expected = thumbnail_difference(GOLDEN[a]["thumbnail"], GOLDEN[b]["thumbnail"])
            if FRAME_CHANGE_THRESHOLD / 2 <= expected <= FRAME_CHANGE_THRESHOLD * 2:
                continue
            clear += 1
            actual = thumbnail_difference(PURE[a], PURE[b])
            self.assertEqual(expected >= FRAME_CHANGE_THRESHOLD, actual >= FRAME_CHANGE_THRESHOLD, f"{a} vs {b}")
        self.assertGreaterEqual(clear, 24, "25 of the 28 pairs are clearly idle or clearly moved")
        idle = thumbnail_difference(PURE["blarglike-nopil-final.jpg"], PURE["blarglike-pil-final.jpg"])
        self.assertLess(idle, FRAME_CHANGE_THRESHOLD / 4, "two screenshots of the same scene read as idle")

    @needs_pillow
    def test_golden_thumbnails_are_what_live_pillow_computes(self):
        for name, data in REAL.items():
            self.assertLessEqual(errors(pillow_thumbnail(data), GOLDEN[name]["thumbnail"])[0], 2, name)

    @needs_pillow
    def test_error_against_live_pillow_on_the_real_frames(self):
        for name, data in REAL.items():
            worst, mean = errors(decode_jpeg_thumbnail(data), pillow_thumbnail(data))
            self.assertLessEqual(worst, REAL_MAX_ERROR, name)
            self.assertLessEqual(mean, REAL_MEAN_ERROR, name)


class ExactSyntheticTest(unittest.TestCase):
    """Images from tests/mini_jpeg.py: the expected thumbnail is exact, whatever the AC payload, sampling or restart interval."""

    SAMPLINGS = {
        "4:2:0": ((2, 2), (1, 1), (1, 1)),
        "4:4:4": ((1, 1), (1, 1), (1, 1)),
        "4:2:2": ((2, 1), (1, 1), (1, 1)),
        "4:4:0": ((1, 2), (1, 1), (1, 1)),
        "4:1:1": ((4, 1), (1, 1), (1, 1)),
        "gray": ((1, 1),),
        "gray with 2x2 factors": ((2, 2),),
        "Y2x2 C2x1": ((2, 2), (2, 1), (2, 1)),
        "Y2x1 C1x1 (4:2:2 with 2x1 luma only)": ((2, 1), (1, 1), (1, 1)),
    }

    def check(self, width, height, sampling, restart=0, seed=0, ac_density=0.3, app_bytes=0, levels=None, **options):
        levels = levels or random_levels(seed)
        luma_ac: dict = {}
        data = encode_jpeg(
            width,
            height,
            levels,
            sampling,
            restart=restart,
            seed=seed,
            ac_density=ac_density,
            app_bytes=app_bytes,
            luma_ac=luma_ac,
            **options,
        )
        thumb = decode_jpeg_thumbnail(data)
        label = f"{width}x{height} {sampling} restart={restart}"
        self.assertIsNotNone(thumb, label)
        self.assertEqual(len(thumb), 576)
        worst = errors(thumb, expected_thumbnail(width, height, levels, luma_ac=luma_ac, quantiser=options.get("luma_quantiser", 8)))[0]
        self.assertLessEqual(worst, 1, label)
        return data

    def test_every_sampling_with_and_without_restart_markers(self):
        for (name, sampling), restart in itertools.product(self.SAMPLINGS.items(), (0, 1, 7)):
            with self.subTest(sampling=name, restart=restart):
                self.check(256, 144, sampling, restart=restart, seed=3)

    def test_sizes_that_are_not_multiples_of_8_or_16(self):
        for width, height in ((333, 199), (1000, 563), (257, 129), (100, 61), (321, 205), (95, 77), (640, 641)):
            for name in ("4:2:0", "4:4:4", "4:2:2"):
                with self.subTest(size=(width, height), sampling=name):
                    self.check(width, height, self.SAMPLINGS[name], seed=width)

    def test_images_with_fewer_pixels_than_the_thumbnail_still_match(self):
        for width, height in ((33, 17), (31, 18), (32, 18), (40, 20), (64, 36)):
            with self.subTest(size=(width, height)):
                self.check(width, height, self.SAMPLINGS["4:2:0"], seed=height)

    def test_kit_sized_frame_with_restart_markers_and_an_app_segment(self):
        data = self.check(1599, 999, self.SAMPLINGS["4:2:0"], restart=100, seed=9, app_bytes=3000)
        self.assertIn(b"\xff\xdd", data)

    def test_byte_stuffing_and_dense_ac_payload(self):
        data = self.check(256, 144, self.SAMPLINGS["4:2:0"], seed=5, ac_density=1.0)
        self.assertIn(b"\xff\x00", data, "the random payload must contain stuffed 0xFF bytes")
        self.check(200, 120, self.SAMPLINGS["4:4:4"], seed=6, ac_density=1.0, restart=3)

    def test_the_luma_quantisation_table_is_the_one_the_component_names(self):
        # table 0 holds a decoy (40) the luma component does not use; the component selects table 2 (8) or 3 (16-bit, 512)
        for table in (2, 3):
            with self.subTest(table=table):
                self.check(256, 144, self.SAMPLINGS["4:2:0"], seed=table, luma_table=table)
                self.check(100, 61, self.SAMPLINGS["gray"], seed=table, luma_table=table)

    def test_sixteen_bit_quantisation_tables(self):
        # a luma step of 512 needs 16 bits per DQT entry; every level is a multiple of 64 so that the DC value is an integer
        steps = [0, 64, 128, 192]
        levels = lambda bx, by: steps[(bx * 7 + by * 3 + (bx * by) % 5) % 4]
        for sampling in ("4:2:0", "gray"):
            with self.subTest(sampling=sampling):
                data = self.check(333, 199, self.SAMPLINGS[sampling], seed=5, levels=levels, luma_quantiser=512, luma_table=3 if sampling == "gray" else 2)
                self.assertIn(b"\xff\xdb\x00\x83", data, "a DQT segment with 64 16-bit entries")
        self.check(256, 144, self.SAMPLINGS["4:2:0"], seed=6, levels=levels, luma_quantiser=512)

    def test_restart_intervals_above_255(self):
        for interval in (256, 257, 300, 513):
            with self.subTest(interval=interval):
                data = self.check(640, 480, self.SAMPLINGS["4:2:0"], restart=interval, seed=interval)
                self.assertIn(struct.pack(">H", interval), data[: data.index(b"\xff\xda")])
                self.assertEqual(len(re.findall(rb"\xff[\xd0-\xd7]", data)), -(-1200 // interval) - 1)
        self.check(1200, 100, self.SAMPLINGS["gray"], restart=300, seed=3)

    def test_chroma_planes_with_their_own_sampling_factors(self):
        for name in ("Y2x2 C2x1", "Y2x1 C1x1 (4:2:2 with 2x1 luma only)"):
            for restart in (0, 4):
                with self.subTest(sampling=name, restart=restart):
                    self.check(321, 205, self.SAMPLINGS[name], restart=restart, seed=restart + 1)
        data = encode_jpeg(128, 72, random_levels(1), ((1, 1), (2, 2), (2, 2)))
        self.assertIsNone(decode_jpeg_thumbnail(data), "chroma sampled finer than luma is not a layout the decoder accepts")

    def test_flat_levels_and_extremes(self):
        for level in (0, 1, 127, 128, 254, 255):
            data = encode_jpeg(96, 64, lambda bx, by: level, ac_density=0.0)
            self.assertEqual(decode_jpeg_thumbnail(data), [level] * 576, level)

    def test_decoding_other_images_in_between_changes_nothing(self):
        levels = random_levels(1)
        first = encode_jpeg(128, 72, levels, seed=1)
        before = decode_jpeg_thumbnail(first)
        for seed, sampling in enumerate(self.SAMPLINGS.values()):
            decode_jpeg_thumbnail(encode_jpeg(64, 64, random_levels(seed), sampling, seed=seed))
        decode_jpeg_thumbnail(JPEG_DARK)
        self.assertEqual(decode_jpeg_thumbnail(first), before)
        self.assertLessEqual(len(jpeg_thumb._tables), jpeg_thumb._TABLE_CACHE_SIZE)


class CellEdgeTest(unittest.TestCase):
    """A thumbnail cell edge that cuts through 8x8 blocks (640-class frames: cells of 20x35 px) must not bleed.

    Cycle 1 took the block mean for the pixels on both sides of the edge: on hard-edged grids the cells were off by 5 levels
    on average (up to 26), enough to flip the scene classification of small features. The AC terms of the blocks the edges
    cut are now integrated exactly over the cell intersections."""

    @staticmethod
    def grid(seed, levels=(20, 60, 110, 160, 200, 235)):
        rng = random.Random(seed)
        return [rng.choice(levels) for _ in range(32 * 18)]

    def render(self, width, height, grid, quantiser=4):
        def pixel(x, y):
            return grid[min(y * 18 // height, 17) * 32 + min(x * 32 // width, 31)]

        return encode_gray_pixels(width, height, pixel, quantiser)

    def test_hard_edged_grids_decode_to_the_grid_at_every_cell_geometry(self):
        # (width, height): cells of 20x35 (the 640x630 scenario), 20x20, 25x25, 5x5 (cells narrower than a block), 8x8, 10x10
        for width, height in ((640, 630), (640, 360), (800, 450), (160, 90), (256, 144), (320, 180)):
            for seed in (1, 2):
                with self.subTest(size=(width, height), seed=seed):
                    grid = self.grid(seed)
                    thumb = decode_jpeg_thumbnail(self.render(width, height, grid))
                    worst, mean = errors(thumb, grid)
                    self.assertLessEqual(worst, 1)
                    self.assertLessEqual(mean, 0.3)

    def test_cycle_one_dc_only_error_is_gone(self):
        grid = self.grid(7)
        data = self.render(640, 630, grid)
        thumb = decode_jpeg_thumbnail(data)
        dc_only = [0] * 576
        # what the block means alone would give: re-decode with every AC term dropped
        with mock.patch.object(jpeg_thumb, "_cut_blocks", return_value=None):
            dc_only = decode_jpeg_thumbnail(data)
        self.assertGreater(errors(dc_only, grid)[1], 4, "hard edges at 20 px cells are what a DC-only decoder gets wrong")
        self.assertLessEqual(errors(thumb, grid)[1], 0.3)

    def test_a_single_moved_cell_is_seen_as_exactly_that(self):
        grid = self.grid(3)
        moved = list(grid)
        moved[5 * 32 + 9], moved[5 * 32 + 10] = 255 - moved[5 * 32 + 9], 255 - moved[5 * 32 + 10]
        a = decode_jpeg_thumbnail(self.render(640, 630, grid))
        b = decode_jpeg_thumbnail(self.render(640, 630, moved))
        self.assertEqual([i for i in range(576) if abs(a[i] - b[i]) > 2], [5 * 32 + 9, 5 * 32 + 10], "the neighbours stay put")
        self.assertLess(abs(thumbnail_difference(a, b) - thumbnail_difference(grid, moved)), 0.001)

    def test_hard_edges_with_restart_markers_chroma_and_random_ac_match_the_oracle(self):
        # blocks cut by the cell edges carry random AC terms (mini_jpeg checks the exact inverse DCT of them)
        for sampling in ("4:2:0", "4:4:4", "4:2:2"):
            ExactSyntheticTest().check(640, 630, ExactSyntheticTest.SAMPLINGS[sampling], restart=0 if sampling == "4:2:0" else 37, seed=11, ac_density=1.0)

    def test_blocks_inside_one_cell_do_not_use_the_slow_path(self):
        # 1600x1000: most blocks are inside a cell; only blocks on the 31 + 17 cell boundaries keep their AC terms
        cut = jpeg_thumb._cut_blocks(jpeg_thumb._axis_geometry(1600, 32)[1], jpeg_thumb._axis_geometry(1000, 18)[1], 200, 125)
        share = sum(1 for flag in cut if flag) / (200 * 125)
        self.assertGreater(share, 0.15)
        self.assertLess(share, 0.35)
        self.assertIsNone(jpeg_thumb._cut_blocks(*[jpeg_thumb._axis_geometry(size, 32 if i == 0 else 18)[1] for i, size in enumerate((256, 144))], 32, 18))


@needs_pillow
class PillowSyntheticTest(unittest.TestCase):
    """Pillow-written quality-85 JPEGs against live Pillow thumbnails (bounds: measured worst case with a margin)."""

    # kind -> (max |error|, mean |error|) at the kit sizes; measured: flat 0/0, gradient 1/0.06, text 1/0.07, noise 1/0.05,
    # edges (1 px black/white/red stripes: Pillow clips the overshoot of every pixel, a linear decoder cannot) 4/3.7
    KIT_BOUNDS = {"flat": (0, 0.0), "gradient": (1, 0.1), "text": (2, 0.15), "noise": (2, 0.15), "edges": (5, 4.2)}
    KIT_SIZES = ((1600, 1000), (1599, 999), (1600, 900), (640, 640))

    def test_kit_sizes_every_kind(self):
        for (width, height), (kind, (max_bound, mean_bound)) in itertools.product(self.KIT_SIZES, self.KIT_BOUNDS.items()):
            if kind == "noise" and width * height > 700_000:
                continue
            with self.subTest(size=(width, height), kind=kind):
                data = pillow_jpeg(make_image(kind, width, height))
                worst, mean = errors(decode_jpeg_thumbnail(data), pillow_thumbnail(data))
                self.assertLessEqual(worst, max_bound)
                self.assertLessEqual(mean, mean_bound)

    def test_subsamplings_grayscale_and_restart_markers(self):
        image = make_image("text", 640, 640)
        variants = {
            "4:4:4": pillow_jpeg(image, subsampling=0),
            "4:2:2": pillow_jpeg(image, subsampling=1),
            "4:2:0": pillow_jpeg(image, subsampling=2),
            "gray": pillow_jpeg(image.convert("L")),
            "restart rows": pillow_jpeg(image, restart_marker_rows=2),
            "restart blocks": pillow_jpeg(image, restart_marker_blocks=37),
        }
        self.assertIn(b"\xff\xdd", variants["restart rows"])
        self.assertIn(b"\xff\xdd", variants["restart blocks"])
        for name, data in variants.items():
            with self.subTest(variant=name):
                worst, mean = errors(decode_jpeg_thumbnail(data), pillow_thumbnail(data))
                self.assertLessEqual(worst, 2)
                self.assertLessEqual(mean, 0.15)

    def test_hard_edged_grids_like_the_checker_scenarios_match_pillow_and_the_grid(self):
        # D-grid / F4-grid frames rendered as q85 4:2:0 JPEGs at 640x630 (cells 20x35), 640x360 and 1600x900: Pillow is exact
        # on them (flat cells, edges on block-aligned multiples only by luck); the cycle 1 decoder was off by 12 levels.
        for width, height in ((640, 630), (640, 360), (1600, 900)):
            for seed in (1, 2, 3):
                with self.subTest(size=(width, height), seed=seed):
                    grid = CellEdgeTest.grid(seed)
                    image = Image.new("L", (32, 18))
                    image.putdata(grid)
                    big = image.resize((width, height), Image.Resampling.NEAREST).convert("RGB")
                    data = pillow_jpeg(big, subsampling=2)
                    thumb = decode_jpeg_thumbnail(data)
                    self.assertEqual(pillow_thumbnail(data), grid)
                    self.assertLessEqual(errors(thumb, grid)[0], 1)
                    self.assertLessEqual(errors(thumb, grid)[1], 0.3)

    def test_the_adversarial_one_pixel_checker_pair_is_a_known_limit(self):
        # 1 px black/white checkerboard, then the same plus a brightness step of 12: Pillow clips every overshooting pixel, a
        # linear decoder cannot, so the thumbnail difference is off by more than for natural content (documented in the README)
        width, height = 1600, 1000
        pattern = bytes(255 * ((x + y) & 1) for y in range(height) for x in range(width))
        base = Image.frombytes("L", (width, height), pattern).convert("RGB")
        bright = Image.frombytes("L", (width, height), bytes(min(255, v + 12) for v in pattern)).convert("RGB")
        a, b = pillow_jpeg(base), pillow_jpeg(bright)
        expected = thumbnail_difference(pillow_thumbnail(a), pillow_thumbnail(b))
        actual = thumbnail_difference(decode_jpeg_thumbnail(a), decode_jpeg_thumbnail(b))
        self.assertLess(abs(expected - actual), 0.005, f"{expected:.4f} vs {actual:.4f}")

    def test_odd_sizes_with_smooth_content(self):
        for width, height in ((33, 17), (100, 61), (257, 129), (320, 180), (1000, 50)):
            for kind, bound in (("flat", 0), ("gradient", 2)):
                with self.subTest(size=(width, height), kind=kind):
                    data = pillow_jpeg(make_image(kind, width, height))
                    self.assertLessEqual(errors(decode_jpeg_thumbnail(data), pillow_thumbnail(data))[0], bound)

    def test_images_smaller_than_the_thumbnail_decode_to_a_full_grid(self):
        # every pixel is its own cell: the AC terms make the decoder follow Pillow (cycle 1: errors up to 223 on text)
        for kind, bound in (("text", 3.0), ("edges", 5.0), ("noise", 0.2)):
            data = pillow_jpeg(make_image(kind, 33, 17))
            thumb = decode_jpeg_thumbnail(data)
            self.assertEqual(len(thumb), 576)
            self.assertTrue(all(0 <= v <= 255 for v in thumb))
            self.assertLessEqual(errors(thumb, pillow_thumbnail(data))[1], bound, kind)

    def test_difference_between_pairs_matches_pillow(self):
        cases = {
            ("flat", "text"): 0.001,
            ("text", "text"): 0.001,
            ("noise", "noise"): 0.001,
            ("gradient", "flat"): 0.001,
            ("edges", "flat"): 0.02,
            ("text", "edges"): 0.02,
        }
        for (kind_a, kind_b), bound in cases.items():
            for width, height in ((1600, 900), (640, 640)):
                with self.subTest(pair=(kind_a, kind_b), size=(width, height)):
                    a = pillow_jpeg(make_image(kind_a, width, height, 1))
                    b = pillow_jpeg(make_image(kind_b, width, height, 2))
                    expected = thumbnail_difference(pillow_thumbnail(a), pillow_thumbnail(b))
                    actual = thumbnail_difference(decode_jpeg_thumbnail(a), decode_jpeg_thumbnail(b))
                    self.assertLess(abs(expected - actual), bound)

    def test_moved_or_idle_classification_matches_for_clear_pairs(self):
        idle = [
            (pillow_jpeg(make_image("flat", 1600, 900)), pillow_jpeg(make_image("flat", 1600, 900))),
            (pillow_jpeg(make_image("noise", 640, 640, 1)), pillow_jpeg(make_image("noise", 640, 640, 2))),
        ]
        moved = [
            (pillow_jpeg(make_image("flat", 1600, 900)), pillow_jpeg(make_image("text", 1600, 900))),
            (pillow_jpeg(make_image("gradient", 640, 640)), pillow_jpeg(make_image("flat", 640, 640))),
            (pillow_jpeg(make_image("text", 1600, 900, 1)), pillow_jpeg(make_image("text", 1600, 900, 2))),
        ]
        for a, b in idle:
            self.assertFalse(frame_changed(a, b), "idle pair read as moved")
            self.assertEqual(thumbnail_difference(pillow_thumbnail(a), pillow_thumbnail(b)) >= FRAME_CHANGE_THRESHOLD, False)
        for a, b in moved:
            self.assertTrue(frame_changed(a, b), "moved pair read as idle")
            self.assertGreaterEqual(thumbnail_difference(pillow_thumbnail(a), pillow_thumbnail(b)), FRAME_CHANGE_THRESHOLD)


class UnsupportedInputTest(unittest.TestCase):
    def setUp(self):
        self.good = encode_jpeg(128, 72, random_levels(2), seed=2)
        self.assertIsNotNone(decode_jpeg_thumbnail(self.good))

    def none(self, data, label=""):
        self.assertIsNone(decode_jpeg_thumbnail(data), label)

    def test_not_bytes(self):
        for value in (None, "jpeg", 7, 3.5, [1, 2, 3], object(), {"a": 1}, (0xFF, 0xD8)):
            self.none(value, repr(value))

    def test_empty_garbage_and_other_formats(self):
        self.none(b"")
        self.none(b"\xff")
        self.none(b"\xff\xd8")
        self.none(b"\xff\xd8\xff\xd9")
        self.none(b"not a jpeg at all")
        self.none(bytes(range(256)) * 20)
        self.none(random.Random(1).randbytes(5000))
        self.none(b"GIF89a" + bytes(100))

    def test_png_is_not_decoded(self):
        def chunk(kind, body):
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

        raw = b"".join(b"\x00" + bytes([40] * 64) for _ in range(40))
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 40, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        self.none(png)
        with mock.patch.object(perception, "Image", None):
            self.assertIsNone(decode_thumbnail(png))

    def test_progressive_and_other_frame_types(self):
        for name in ("progressive_dark_64x40.jpg", "progressive_bright_64x40.jpg"):
            self.none((DATA / name).read_bytes(), name)
        for marker, label in ((0xC2, "progressive"), (0xC3, "lossless"), (0xC5, "differential"), (0xC9, "arithmetic"), (0xCA, "progressive arithmetic"), (0xCF, "lossless arithmetic")):
            self.none(patch_sof(self.good, marker=marker), label)
        self.none(patch_sof(self.good, precision=12), "12-bit")
        self.none(patch_sof(self.good, precision=16), "16-bit")

    def test_four_component_two_component_and_rgb_coded_images(self):
        at = self.good.index(b"\xff\xc0")
        length = struct.unpack(">H", self.good[at + 2 : at + 4])[0]
        for ncomp in (2, 4):
            segment = struct.pack(">HBHHB", 8 + 3 * ncomp, 8, 72, 128, ncomp) + b"".join(bytes((i + 1, 0x11, 0)) for i in range(ncomp))
            self.none(self.good[: at + 2] + segment + self.good[at + 2 + length :], f"{ncomp} components")
        adobe = b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00\x00"
        self.none(self.good[:2] + adobe + self.good[2:], "Adobe transform 0 (RGB)")
        ycc = b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00\x01"
        self.assertIsNotNone(decode_jpeg_thumbnail(self.good[:2] + ycc + self.good[2:]), "Adobe transform 1 is YCbCr")
        rgb_ids = bytearray(self.good)
        sof = self.good.index(b"\xff\xc0")
        sos = self.good.index(b"\xff\xda")
        for i, cid in enumerate((0x52, 0x47, 0x42)):
            rgb_ids[sof + 10 + 3 * i] = cid
            rgb_ids[sos + 5 + 2 * i] = cid
        self.none(bytes(rgb_ids), "component ids R, G, B")

    @needs_pillow
    def test_cmyk_jpeg_from_pillow(self):
        self.none(pillow_jpeg(Image.new("CMYK", (64, 64), (10, 20, 30, 40))))

    def test_truncated_data(self):
        scan = self.good.index(b"\xff\xda")
        for fraction in (0.1, 0.3, 0.5, 0.7, 0.9):
            cut = scan + int((len(self.good) - scan) * fraction)
            self.none(self.good[:cut], f"cut at {fraction}")
        self.none(self.good[:scan], "header only")
        self.none(self.good[: scan - 3], "cut inside the header")
        self.none(self.good[:30], "cut inside the tables")
        for name, data in REAL.items():
            self.none(data[: len(data) // 2], name + " halved")
            self.none(data[: len(data) - 2000], name + " minus 2000 bytes")
        self.none(JPEG_DARK[: len(JPEG_DARK) // 2])
        self.assertEqual(decode_jpeg_thumbnail(self.good[:-2]), decode_jpeg_thumbnail(self.good), "a missing EOI alone is harmless")

    def test_a_frame_cut_within_its_last_bytes_is_never_decoded(self):
        # only the EOI (2 bytes) may be missing; anything more is lost entropy data (the consumed-bits guard)
        frames = dict(REAL)
        frames["mini_jpeg"] = self.good
        frames["mini_jpeg with restart markers"] = encode_jpeg(256, 144, random_levels(8), restart=9, seed=8)
        frames["mini_jpeg gray"] = encode_jpeg(96, 64, random_levels(9), ((1, 1),), seed=9)
        frames["dark fixture"] = JPEG_DARK
        for name, data in frames.items():
            self.assertIsNotNone(decode_jpeg_thumbnail(data), name)
            self.assertEqual(decode_jpeg_thumbnail(data[:-2]), decode_jpeg_thumbnail(data), name + " without its EOI")
            for cut in range(3, 41) if len(data) < 60_000 else (3, 4, 8, 16, 17, 40):
                self.none(data[:-cut], f"{name} minus {cut} bytes")

    def test_restart_segments_beyond_the_expected_count_are_refused_but_an_empty_trailing_one_is_not(self):
        data = encode_jpeg(256, 144, random_levels(4), restart=5, seed=4)
        expected = decode_jpeg_thumbnail(data)
        self.assertIsNotNone(expected)
        self.assertEqual(decode_jpeg_thumbnail(data[:-2] + b"\xff\xd0" + b"\xff\xd9"), expected, "an empty segment after the last one")
        self.none(data[:-2] + b"\xff\xd0\x12\x34\x56" + b"\xff\xd9", "a segment with data after the last one")
        first = [m.start() for m in re.finditer(rb"\xff[\xd0-\xd7]", data)][0]
        self.none(data[:first] + data[first + 2 :], "the first restart marker missing")

    def test_a_huffman_table_with_more_codes_than_the_code_space_holds_is_refused(self):
        dht = self.good.index(b"\xff\xc4")
        counts = dht + 5
        crowded = bytearray(self.good)
        total = sum(self.good[counts : counts + 16])
        crowded[counts : counts + 16] = bytes([3, total - 3]) + bytes(14)
        self.none(bytes(crowded), "three 1-bit codes")

    def test_a_second_frame_header_is_refused(self):
        sof = self.good.index(b"\xff\xc0")
        length = struct.unpack(">H", self.good[sof + 2 : sof + 4])[0]
        segment = self.good[sof : sof + 2 + length]
        self.none(self.good[:sof] + segment + self.good[sof:], "SOF twice")
        smaller = bytearray(segment)
        smaller[5:9] = struct.pack(">HH", 64, 64)
        self.none(self.good[:sof] + bytes(smaller) + self.good[sof:], "SOF twice, the first one with other dimensions")

    def test_scan_components_must_be_the_frame_components_in_order(self):
        sos = self.good.index(b"\xff\xda")
        for index, cid in ((0, 9), (1, 1), (2, 2), (0, 0)):
            data = bytearray(self.good)
            data[sos + 5 + 2 * index] = cid
            self.none(bytes(data), f"scan component {index} named {cid}")
        swapped = bytearray(self.good)
        swapped[sos + 5], swapped[sos + 7] = swapped[sos + 7], swapped[sos + 5]
        self.none(bytes(swapped), "scan lists component 3 before 1")
        fewer = bytearray(self.good)
        fewer[sos + 4] = 2
        self.none(bytes(fewer), "scan with 2 components in a 3 component frame")

    def test_missing_tables_and_headers(self):
        sof = self.good.index(b"\xff\xc0")
        dht = self.good.index(b"\xff\xc4")
        dqt = self.good.index(b"\xff\xdb")
        sos = self.good.index(b"\xff\xda")
        self.none(self.good[:dht] + self.good[sos:], "no DHT")
        self.none(self.good[:dqt] + self.good[sof:], "no DQT")
        self.none(self.good[:sof] + self.good[dht:], "no SOF")
        self.none(self.good[:sos], "no SOS")
        no_chroma_ac = re.sub(rb"\xff\xc4", b"\xff\xfe", self.good, count=1)
        self.none(no_chroma_ac, "the first DHT segment turned into a comment")
        spectral = bytearray(self.good)
        spectral[sos + 11] = 1
        self.none(bytes(spectral), "spectral selection that is not baseline")

    def test_zero_and_absurd_dimensions_are_rejected_fast(self):
        for kwargs in (dict(width=0), dict(height=0), dict(width=0, height=0)):
            self.none(patch_sof(self.good, **kwargs), str(kwargs))
        started = time.perf_counter()
        for width, height in ((65535, 65535), (65535, 1), (1, 65535), (MAX_DIMENSION + 1, 100), (8000, 8000), (4096, 4096), (4000, 4000)):
            self.none(patch_sof(self.good, height=height, width=width), f"{width}x{height}")
        self.assertLess(time.perf_counter() - started, 0.5, "a header that promises more than the bytes hold costs microseconds")
        self.assertEqual(MAX_DIMENSION, 8192)
        self.assertEqual(MAX_PIXELS, 16 * 1024 * 1024)

    def test_restart_markers_that_do_not_match_the_interval(self):
        data = encode_jpeg(256, 144, random_levels(4), restart=5, seed=4)
        self.assertIsNotNone(decode_jpeg_thumbnail(data))
        self.none(re.sub(rb"\xff[\xd0-\xd7]", b"", data), "restart markers removed")
        interval = data.index(b"\xff\xdd")
        too_long = bytearray(data)
        too_long[interval + 4 : interval + 6] = struct.pack(">H", 5000)
        self.none(bytes(too_long), "interval longer than the image")

    def test_corrupt_data_never_raises_and_never_returns_garbage_shapes(self):
        rng = random.Random(7)
        seeds = [encode_jpeg(96, 64, random_levels(i), s, restart=r, seed=i) for i, (s, r) in enumerate(itertools.product(ExactSyntheticTest.SAMPLINGS.values(), (0, 3)))]
        outcomes = {"none": 0, "list": 0}
        for data in seeds:
            for _ in range(60):
                mutated = bytearray(data)
                for _ in range(rng.randint(1, 4)):
                    mutated[rng.randrange(len(mutated))] = rng.randrange(256)
                if rng.random() < 0.3:
                    del mutated[rng.randrange(len(mutated)) :]
                thumb = decode_jpeg_thumbnail(bytes(mutated))
                if thumb is None:
                    outcomes["none"] += 1
                else:
                    outcomes["list"] += 1
                    self.assertEqual(len(thumb), 576)
                    self.assertTrue(all(isinstance(v, int) and 0 <= v <= 255 for v in thumb))
        self.assertGreater(outcomes["none"], 50, "most corruptions are detected")


class PerceptionIntegrationTest(unittest.TestCase):
    def setUp(self):
        perception._pure_cache.clear()
        self.addCleanup(perception._pure_cache.clear)
        self.a, self.b = REAL["cavebots-pil-final.jpg"], REAL["asteroid_capitalist-pil-final.jpg"]

    def without_pillow(self):
        return mock.patch.object(perception, "Image", None)

    def test_no_pillow_decodes_with_the_pure_decoder_and_the_difference_is_reliable(self):
        with self.without_pillow():
            self.assertEqual(decode_thumbnail(self.a), decode_jpeg_thumbnail(self.a))
            comparison = compare_frames(self.a, self.b)
            self.assertEqual((comparison.reliable, comparison.source), (True, "thumbnail"))
            self.assertAlmostEqual(
                comparison.difference, thumbnail_difference(GOLDEN["cavebots-pil-final.jpg"]["thumbnail"], GOLDEN["asteroid_capitalist-pil-final.jpg"]["thumbnail"]), delta=0.002
            )
            self.assertEqual(frame_difference(self.a, self.a), 0.0)
            self.assertTrue(frame_changed(self.a, self.b))
            self.assertFalse(frame_changed(self.a, self.a))

    def test_undecodable_bytes_stay_unreliable_byte_equality(self):
        progressive = (DATA / "progressive_dark_64x40.jpg").read_bytes()
        other = (DATA / "progressive_bright_64x40.jpg").read_bytes()
        with self.without_pillow():
            for first, second in ((progressive, other), (self.a[:5000], self.b[:5000]), (b"menu", b"game")):
                self.assertIsNone(decode_thumbnail(first))
                comparison = compare_frames(first, second)
                self.assertEqual((comparison.difference, comparison.reliable, comparison.source), (1.0, False, "bytes"))
                same = compare_frames(first, first)
                self.assertEqual((same.difference, same.reliable, same.source), (0.0, False, "bytes"))
                self.assertEqual(frame_difference(first, second), 1.0)

    @needs_pillow
    def test_pillow_path_is_unchanged_and_wins_when_it_succeeds(self):
        for name, data in REAL.items():
            self.assertEqual(decode_thumbnail(data), pillow_thumbnail(data), name)
        with mock.patch.object(perception, "decode_jpeg_thumbnail", side_effect=AssertionError("pure decoder must not run")):
            self.assertEqual(len(decode_thumbnail(self.a)), 576)
            self.assertEqual(frame_difference(self.a, self.b) > 0.0, True)

    @needs_pillow
    def test_pillow_failure_falls_back_to_the_pure_decoder(self):
        with mock.patch.object(perception, "_pillow_thumbnail", return_value=None):
            self.assertEqual(decode_thumbnail(self.a), decode_jpeg_thumbnail(self.a))
        broken = mock.Mock()
        broken.Resampling.BOX = 0
        broken.open.side_effect = OSError("cannot identify image file")
        with mock.patch.object(perception, "Image", broken):
            self.assertEqual(decode_thumbnail(self.a), decode_jpeg_thumbnail(self.a))
            self.assertIsNone(decode_thumbnail(b"junk"))

    def test_the_decoder_hook_still_wins(self):
        calls = []

        def hook(data):
            calls.append(data)
            return [0] * 576 if data == self.a else [255] * 576

        with self.without_pillow():
            self.assertEqual(frame_difference(self.a, self.b, decoder=hook), 1.0)
            self.assertEqual(compare_frames(self.a, self.b, decoder=hook).source, "thumbnail")
            self.assertEqual(frame_difference(self.a, self.b, decoder=lambda data: None), 1.0)
            self.assertFalse(compare_frames(self.a, self.b, decoder=lambda data: None).reliable)
        self.assertEqual(calls[:2], [self.a, self.b])

    def test_non_bytes_input_is_none_and_never_raises(self):
        for value in (None, "frame", 5, [1, 2], object()):
            self.assertIsNone(decode_thumbnail(value))
        with self.without_pillow():
            self.assertEqual(decode_thumbnail(bytearray(self.a)), decode_jpeg_thumbnail(self.a))

    def test_each_frame_is_decoded_once_per_tick(self):
        with self.without_pillow(), mock.patch.object(perception, "decode_jpeg_thumbnail", wraps=decode_jpeg_thumbnail) as pure:
            frame_difference(self.a, self.b)
            self.assertEqual(pure.call_count, 2)
            frame_difference(self.b, self.a)
            compare_frames(self.a, self.b)
            decode_thumbnail(self.b)
            self.assertEqual(pure.call_count, 2, "the same bytes are served from the cache")
            frame_difference(self.b, REAL["off_line-pil-final.jpg"])
            self.assertEqual(pure.call_count, 3, "only the new frame is decoded")

    def test_the_cache_is_bounded_exact_and_hands_out_copies(self):
        frames = list(REAL.values())
        with self.without_pillow(), mock.patch.object(perception, "decode_jpeg_thumbnail", wraps=decode_jpeg_thumbnail) as pure:
            for data in frames:
                decode_thumbnail(data)
            self.assertLessEqual(len(perception._pure_cache), perception.PURE_CACHE_SIZE)
            self.assertEqual(pure.call_count, len(frames))
            decode_thumbnail(frames[0])
            self.assertEqual(pure.call_count, len(frames) + 1, "an evicted frame is decoded again")
            first = decode_thumbnail(self.a)
            first[0] = -1
            self.assertNotEqual(decode_thumbnail(self.a)[0], -1, "mutating a result must not corrupt the cache")
            self.assertEqual(decode_thumbnail(self.a), decode_jpeg_thumbnail(self.a))

    def test_different_bytes_with_the_same_length_are_never_confused(self):
        levels = random_levels(11)
        one = encode_jpeg(128, 72, levels, seed=11)
        two = bytearray(one)
        two[one.index(b"\xff\xdb") + 5] = 16  # luma DC quantiser 8 -> 16: same length, different thumbnail
        two = bytes(two)
        self.assertEqual((len(one), one == two), (len(two), False))
        with self.without_pillow():
            first, second = decode_thumbnail(one), decode_thumbnail(two)
            self.assertNotEqual(first, second)
            self.assertEqual(decode_thumbnail(one), first)
            self.assertEqual(decode_thumbnail(two), second)
            colliding = hash(one)
            with mock.patch.object(perception, "hash", lambda _data: colliding, create=True):
                perception._pure_cache.clear()
                self.assertEqual(decode_thumbnail(one), first)
                self.assertEqual(decode_thumbnail(two), second, "even a hash collision cannot return the wrong thumbnail")

    def test_the_old_fixtures_decode_without_pillow(self):
        with self.without_pillow():
            dark, bright = decode_thumbnail(JPEG_DARK), decode_thumbnail(JPEG_BRIGHT)
        self.assertEqual((len(dark), len(bright)), (576, 576))
        self.assertGreater(thumbnail_difference(dark, bright), 0.1)

    def test_constants_agree_with_perception(self):
        self.assertEqual((jpeg_thumb.THUMB_WIDTH, jpeg_thumb.THUMB_HEIGHT), (perception.THUMB_WIDTH, perception.THUMB_HEIGHT))


if __name__ == "__main__":
    unittest.main()
