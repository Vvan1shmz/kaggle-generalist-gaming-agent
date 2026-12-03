"""Stage 2 helper: tolerant frame differencing.

`frame_difference` compares two screenshots as low-resolution grayscale thumbnails and returns the mean absolute
pixel difference normalised to [0.0, 1.0]. Pillow is optional: without it (or when the bytes cannot be decoded, e.g.
the fake bytes used in tests) `frame_difference` falls back to byte comparison, identical -> 0.0, different -> 1.0.

Byte equality is not a measurement: `compare_frames` returns the same number together with a `reliable` flag and its
`source` ("thumbnail" or "bytes"). The play loop (agent/play_loop.py) uses it so that an unreliable difference never confirms
a menu exit, never judges a probe good or bad and never counts as a launch success. Decoded thumbnails also feed the
adaptive scene tracker (agent/scene.py), which is what actually decides "the scene changed" in START_MENU.

Two magnitudes are used on top of the raw difference, both generic (no game knowledge):

* `FRAME_CHANGE_THRESHOLD` is the tolerance for "did the frame change at all": it ignores compression jitter and
  tiny noise, so a static screen is not reported as moving.
* `MENU_EXIT_DIFF` is the larger absolute bar for "the game really started". Idle menu animation (blinking cursor, drifting
  background, pulsing title) usually moves a small share of the thumbnail; a scene change (menu -> gameplay) moves
  much more. A menu exit is only credited when the difference reaches this bar on consecutive ticks
  (see `MENU_EXIT_CONFIRM_TICKS` in play_loop.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from typing import Any, Callable, Sequence

try:  # optional: the no-Pillow path is the one that must always work
    from PIL import Image  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - depends on the environment
    Image = None

THUMB_WIDTH = 32
THUMB_HEIGHT = 18
MAX_LEVEL = 255.0

# Tolerance for general "frame changed": 2% mean grayscale difference.
FRAME_CHANGE_THRESHOLD = 0.02
# Bar a menu-exit change must reach (10%): above typical idle-menu animation, below a full scene switch.
MENU_EXIT_DIFF = 0.10

# A decoder turns image bytes into a grayscale grid (rows of 0..255 numbers, or a flat sequence), or None if it cannot.
Decoder = Callable[[Any], "Sequence[Any] | None"]


def decode_thumbnail(data: Any) -> list[int] | None:
    """Decode JPEG/PNG bytes to a flat THUMB_WIDTH x THUMB_HEIGHT grayscale list; None without Pillow or on failure."""
    if Image is None or not isinstance(data, (bytes, bytearray)):
        return None
    try:
        resample = getattr(Image, "Resampling", Image).BOX
        with Image.open(BytesIO(bytes(data))) as img:
            thumb = img.convert("L").resize((THUMB_WIDTH, THUMB_HEIGHT), resample)
            return list(thumb.tobytes())
    except Exception:
        return None


def _flatten(grid: Any) -> list[float] | None:
    try:
        flat: list[float] = []
        for item in grid:
            if isinstance(item, (int, float)):
                flat.append(float(item))
            else:
                flat.extend(float(v) for v in item)
        return flat
    except Exception:
        return None


def _thumbnail(data: Any, decoder: Decoder) -> list[float] | None:
    try:
        grid = decoder(data)
    except Exception:
        return None
    return None if grid is None else _flatten(grid)


def decode_with(data: Any, decoder: Decoder | None = None) -> list[float] | None:
    """A decoded thumbnail as a flat list of floats, or None when it cannot be decoded. Never raises."""
    return _thumbnail(data, decoder if decoder is not None else decode_thumbnail)


def thumbnail_difference(a: Sequence[float], b: Sequence[float]) -> float | None:
    """Mean absolute difference of two decoded thumbnails in [0, 1]; None when either is empty or the sizes differ."""
    if not a or not b or len(a) != len(b):
        return None
    total = sum(abs(x - y) for x, y in zip(a, b))
    return max(0.0, min(1.0, total / (len(a) * MAX_LEVEL)))


@dataclass
class FrameComparison:
    """A frame difference together with how far it can be trusted.

    `source` is "thumbnail" (both frames decoded: the difference is a real pixel measure), or "bytes" (at least one frame
    could not be decoded: 0.0 / 1.0 byte equality, which says nothing about whether the game changed and must never decide
    a menu exit, a probe verdict or a launch success).
    """

    difference: float
    reliable: bool
    source: str


def compare_frames(prev: Any, cur: Any, decoder: Decoder | None = None) -> FrameComparison:
    """Like `frame_difference`, but says whether the number is a pixel measure (reliable) or byte equality."""
    if prev is None or cur is None:
        return FrameComparison(0.0, True, "thumbnail")
    decode = decoder if decoder is not None else decode_thumbnail
    a = _thumbnail(prev, decode)
    b = _thumbnail(cur, decode)
    value = thumbnail_difference(a, b) if a and b else None
    if value is None:
        return FrameComparison(_bytes_difference(prev, cur), False, "bytes")
    return FrameComparison(value, True, "thumbnail")


def _bytes_difference(prev: Any, cur: Any) -> float:
    try:
        return 0.0 if prev == cur else 1.0
    except Exception:
        return 1.0


bytes_difference = _bytes_difference


def frame_difference(prev: Any, cur: Any, decoder: Decoder | None = None) -> float:
    """Normalised mean absolute grayscale difference in [0.0, 1.0].

    No previous (or no current) frame -> 0.0. Both frames decodable to same-sized thumbnails -> mean |a - b| / 255.
    Otherwise byte comparison: identical -> 0.0, different -> 1.0. Never raises.
    """
    if prev is None or cur is None:
        return 0.0
    decode = decoder if decoder is not None else decode_thumbnail
    a = _thumbnail(prev, decode)
    b = _thumbnail(cur, decode)
    if not a or not b or len(a) != len(b):
        return _bytes_difference(prev, cur)
    total = sum(abs(x - y) for x, y in zip(a, b))
    return max(0.0, min(1.0, total / (len(a) * MAX_LEVEL)))


def frame_changed(
    prev: Any,
    cur: Any,
    threshold: float = FRAME_CHANGE_THRESHOLD,
    decoder: Decoder | None = None,
) -> bool:
    """True when the difference is non-zero and reaches `threshold` (a difference equal to it counts as changed)."""
    diff = frame_difference(prev, cur, decoder)
    return diff > 0.0 and diff >= threshold
