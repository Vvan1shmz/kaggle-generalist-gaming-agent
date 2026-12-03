#!/usr/bin/env python3
"""Time and check agent.jpeg_thumb on real and synthetic JPEG frames.

    python3 scripts/bench_jpeg_thumb.py [--repeat N] [--frames DIR [DIR ...]]

Real frames: every `*-final.jpg` in tests/data (or in each `--frames` directory when given). Synthetic frames (need Pillow, skipped
without it): quality-85 images of 1600x1000, 1600x900 and 640x640 in several flavours (flat, gradient, text/edges, noise).
Per frame: warmed-up decode time (median over N runs, ms) and, when Pillow is importable, the error of the thumbnail against
`Image.open(...).convert("L").resize((32, 18), BOX)` (max and mean absolute level error). Per frame class: median / p95 / max
over all frames of that class. Prints one table; nothing is written.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.jpeg_thumb import decode_jpeg_thumbnail  # noqa: E402

try:
    from PIL import Image  # type: ignore
except Exception:  # pragma: no cover
    Image = None


def pillow_thumbnail(data: bytes) -> list[int]:
    import io

    resample = getattr(Image, "Resampling", Image).BOX
    with Image.open(io.BytesIO(data)) as img:
        return list(img.convert("L").resize((32, 18), resample).tobytes())


def time_decode(data: bytes, repeat: int) -> list[float]:
    decode_jpeg_thumbnail(data)
    runs = []
    for _ in range(repeat):
        start = time.perf_counter()
        decode_jpeg_thumbnail(data)
        runs.append((time.perf_counter() - start) * 1000.0)
    return runs


def synthetic_frames() -> dict[str, bytes]:
    import io
    import random

    from PIL import ImageDraw  # type: ignore

    frames: dict[str, bytes] = {}
    for width, height in ((1600, 1000), (1600, 900), (640, 640)):
        rng = random.Random(width * height)
        kinds = {}
        kinds["flat"] = Image.new("RGB", (width, height), (30, 30, 40))
        gradient = Image.new("RGB", (width, height))
        gradient.putdata([(x * 255 // width, y * 255 // height, 128) for y in range(height) for x in range(width)])
        kinds["gradient"] = gradient
        text = Image.new("RGB", (width, height), (20, 24, 40))
        draw = ImageDraw.Draw(text)
        for _ in range(150):
            x, y = rng.randrange(width), rng.randrange(height)
            draw.rectangle((x, y, x + rng.randrange(5, 120), y + rng.randrange(3, 40)), fill=tuple(rng.randrange(256) for _ in range(3)))
            draw.text((x, y), "SCORE 0123 Press Space", fill=(255, 255, 255))
        kinds["text_edges"] = text
        noise = Image.frombytes("RGB", (width, height), bytes(rng.randrange(256) for _ in range(width * height * 3 // 8)) * 8)
        kinds["noise"] = noise
        for name, image in kinds.items():
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=85)
            frames[f"synthetic-{width}x{height}-{name}"] = buffer.getvalue()
    return frames


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repeat", type=int, default=15)
    parser.add_argument("--frames", nargs="*", type=Path, default=[], help="directories with *-final.jpg frames (default: tests/data)")
    args = parser.parse_args()

    frames: dict[str, bytes] = {}
    for directory in args.frames or [ROOT / "tests" / "data"]:
        for path in sorted(directory.glob("*-final.jpg")):
            frames[f"real:{path.parent.name}/{path.name}"] = path.read_bytes()
    if Image is not None:
        frames.update(synthetic_frames())

    classes: dict[str, list[float]] = {}
    print(f"{'frame':62} {'KB':>6} {'median ms':>10} {'max|err|':>9} {'mean|err|':>10}")
    for name, data in frames.items():
        runs = time_decode(data, args.repeat)
        median = statistics.median(runs)
        thumb = decode_jpeg_thumbnail(data)
        error = ("-", "-")
        if Image is not None and thumb is not None:
            ref = pillow_thumbnail(data)
            diffs = [abs(a - b) for a, b in zip(thumb, ref)]
            error = (str(max(diffs)), f"{sum(diffs) / len(diffs):.3f}")
        print(f"{name:62} {len(data) / 1024:6.1f} {median:10.1f} {error[0]:>9} {error[1]:>10}")
        from_real = name.startswith("real:")
        label = "real" if from_real else name.split("-")[1]
        classes.setdefault(label, []).extend(runs)
        if not from_real and not name.endswith("noise"):
            classes.setdefault(f"{label} (without noise)", []).extend(runs)
        if from_real:
            size = "large" if len(data) > 200_000 else "small"
            classes.setdefault(f"real/{size} (>200 KB)" if size == "large" else "real/small (<=200 KB)", []).extend(runs)
    print()
    print(f"{'class':32} {'n':>5} {'median ms':>10} {'p95 ms':>8} {'max ms':>8}")
    for label, runs in classes.items():
        print(f"{label:32} {len(runs):5d} {statistics.median(runs):10.1f} {percentile(runs, 0.95):8.1f} {max(runs):8.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
