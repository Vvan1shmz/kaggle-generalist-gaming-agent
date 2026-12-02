import unittest
from unittest import mock

from agent import perception
from agent.perception import (
    FRAME_CHANGE_THRESHOLD,
    MENU_EXIT_DIFF,
    decode_thumbnail,
    frame_changed,
    frame_difference,
)


def grid_decoder(table):
    """Decoder over fake bytes: looks the grid up in a dict; unknown bytes are undecodable."""

    def decode(data):
        return table.get(data)

    return decode


A = [[0, 0], [0, 0]]
ONE_PIXEL = [[255, 0], [0, 0]]  # mean abs diff vs A = 255 / (4 * 255) = 0.25
ALL_PIXELS = [[255, 255], [255, 255]]
DECODER = grid_decoder({b"a": A, b"one": ONE_PIXEL, b"all": ALL_PIXELS, b"flat": [255, 0, 0, 0]})


class FrameDifferenceTest(unittest.TestCase):
    def test_identical_frames_are_zero(self):
        self.assertEqual(frame_difference(b"menu", b"menu"), 0.0)
        self.assertEqual(frame_difference(b"a", b"a", decoder=DECODER), 0.0)

    def test_none_inputs_do_not_raise_and_mean_no_change(self):
        self.assertEqual(frame_difference(None, b"menu"), 0.0)
        self.assertEqual(frame_difference(b"menu", None), 0.0)
        self.assertEqual(frame_difference(None, None), 0.0)
        self.assertFalse(frame_changed(None, b"menu"))

    def test_fallback_bytes_comparison_when_not_decodable(self):
        self.assertEqual(frame_difference(b"menu", b"game"), 1.0)

    def test_fallback_when_decoder_fails_or_raises(self):
        def boom(_data):
            raise ValueError("bad image")

        self.assertEqual(frame_difference(b"x", b"y", decoder=boom), 1.0)
        self.assertEqual(frame_difference(b"x", b"x", decoder=boom), 0.0)
        self.assertEqual(frame_difference(b"x", b"y", decoder=DECODER), 1.0)
        self.assertEqual(frame_difference(b"a", b"y", decoder=DECODER), 1.0)

    def test_fallback_when_thumbnail_sizes_differ(self):
        decoder = grid_decoder({b"s": [[0, 0]], b"t": [[0, 0], [0, 0]]})
        self.assertEqual(frame_difference(b"s", b"t", decoder=decoder), 1.0)

    def test_injected_decoder_gives_normalised_mean_absolute_difference(self):
        self.assertEqual(frame_difference(b"a", b"one", decoder=DECODER), 0.25)
        self.assertEqual(frame_difference(b"one", b"a", decoder=DECODER), 0.25)
        self.assertEqual(frame_difference(b"a", b"all", decoder=DECODER), 1.0)

    def test_decoder_may_return_flat_sequences(self):
        self.assertEqual(frame_difference(b"a", b"flat", decoder=DECODER), 0.25)

    def test_result_stays_in_unit_interval(self):
        decoder = grid_decoder({b"lo": [[-50, 0]], b"hi": [[500, 0]]})
        value = frame_difference(b"lo", b"hi", decoder=decoder)
        self.assertGreaterEqual(value, 0.0)
        self.assertLessEqual(value, 1.0)

    def test_works_without_pillow(self):
        with mock.patch.object(perception, "Image", None):
            self.assertIsNone(decode_thumbnail(b"menu"))
            self.assertEqual(frame_difference(b"menu", b"menu"), 0.0)
            self.assertEqual(frame_difference(b"menu", b"game"), 1.0)
            self.assertTrue(frame_changed(b"menu", b"game"))

    def test_undecodable_bytes_return_none_from_decode_thumbnail(self):
        self.assertIsNone(decode_thumbnail(b"not a jpeg"))
        self.assertIsNone(decode_thumbnail(None))


class FrameChangedTest(unittest.TestCase):
    def test_thresholds_are_ordered_and_documented_constants(self):
        self.assertGreater(FRAME_CHANGE_THRESHOLD, 0.0)
        self.assertGreater(MENU_EXIT_DIFF, FRAME_CHANGE_THRESHOLD)

    def test_difference_below_threshold_is_noise(self):
        self.assertFalse(frame_changed(b"a", b"one", threshold=0.26, decoder=DECODER))

    def test_difference_equal_to_threshold_counts_as_changed(self):
        self.assertTrue(frame_changed(b"a", b"one", threshold=0.25, decoder=DECODER))

    def test_difference_above_threshold_is_changed(self):
        self.assertTrue(frame_changed(b"a", b"one", threshold=0.24, decoder=DECODER))

    def test_identical_frames_never_change_even_with_zero_threshold(self):
        self.assertFalse(frame_changed(b"a", b"a", threshold=0.0, decoder=DECODER))
        self.assertFalse(frame_changed(b"menu", b"menu", threshold=0.0))

    def test_default_threshold_ignores_tiny_jitter_but_sees_big_change(self):
        tiny = [[1, 0], [0, 0]]  # 1/1020, far below the tolerance
        decoder = grid_decoder({b"a": A, b"tiny": tiny, b"all": ALL_PIXELS})
        self.assertFalse(frame_changed(b"a", b"tiny", decoder=decoder))
        self.assertTrue(frame_changed(b"a", b"all", decoder=decoder))


if __name__ == "__main__":
    unittest.main()
