"""A tiny baseline-JPEG writer for tests: no Pillow needed, so the no-Pillow flavour can craft frames too.

The luma DC level of every 8x8 block is chosen by the caller (`levels(bx, by)`, 0..255; quantiser 8 so DC = level - 128), the
chroma DC values and the AC coefficients are random but seeded: they exercise the decoder's skipping (EOB, ZRL, a coefficient at
index 63 with no EOB, byte stuffing, restart markers). The luma AC coefficients do not change a block mean, but they do change
what a thumbnail cell sees when its edge cuts through the block, so `encode_jpeg` can report them (`luma_ac`) and
`expected_thumbnail` then adds the exact (unclamped) inverse DCT of those blocks to the level grid: an oracle that does not
depend on Pillow.

Huffman tables are the standard (Annex K) ones, read from the DHT segments of the embedded Pillow-made fixture.
"""

from __future__ import annotations

import math
import random
import struct
from typing import Callable

from tests.jpeg_fixtures import JPEG_DARK


def _standard_tables() -> dict[tuple[int, int], dict[int, tuple[int, int]]]:
    data = JPEG_DARK
    pos = 2
    out: dict[tuple[int, int], dict[int, tuple[int, int]]] = {}
    while pos < len(data):
        marker = data[pos + 1]
        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        if marker == 0xC4:
            seg = data[pos + 4 : pos + 2 + length]
            i = 0
            while i < len(seg):
                tc, th = seg[i] >> 4, seg[i] & 15
                counts = seg[i + 1 : i + 17]
                symbols = seg[i + 17 : i + 17 + sum(counts)]
                codes: dict[int, tuple[int, int]] = {}
                code = k = 0
                for bits in range(1, 17):
                    for _ in range(counts[bits - 1]):
                        codes[symbols[k]] = (code, bits)
                        code += 1
                        k += 1
                    code <<= 1
                out[(tc, th)] = codes
                i += 17 + len(symbols)
        if marker == 0xDA:
            break
        pos += 2 + length
    return out


def _dht_segment() -> bytes:
    data = JPEG_DARK
    pos = 2
    segments = b""
    while pos < len(data):
        marker = data[pos + 1]
        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        if marker == 0xC4:
            segments += data[pos : pos + 2 + length]
        if marker == 0xDA:
            break
        pos += 2 + length
    return segments


_CODES = _standard_tables()
_DHT = _dht_segment()


class _Bits:
    def __init__(self) -> None:
        self.out = bytearray()
        self.acc = 0
        self.n = 0

    def put(self, value: int, bits: int) -> None:
        if not bits:
            return
        self.acc = (self.acc << bits) | (value & ((1 << bits) - 1))
        self.n += bits
        while self.n >= 8:
            byte = (self.acc >> (self.n - 8)) & 0xFF
            self.out.append(byte)
            if byte == 0xFF:
                self.out.append(0)
            self.n -= 8
        self.acc &= (1 << self.n) - 1

    def flush(self) -> None:
        if self.n:
            self.put((1 << (8 - self.n)) - 1, 8 - self.n)


def _size(value: int) -> int:
    return abs(value).bit_length()


def _put_value(bits: _Bits, value: int, size: int) -> None:
    bits.put(value if value > 0 else value + (1 << size) - 1, size)


def _put_block(bits: _Bits, dc_codes, ac_codes, diff: int, ac: list[tuple[int, int]]) -> None:
    size = _size(diff)
    code, length = dc_codes[size]
    bits.put(code, length)
    if size:
        _put_value(bits, diff, size)
    last = 0
    for index, value in ac:
        run = index - last - 1
        while run >= 16:
            bits.put(*ac_codes[0xF0])
            run -= 16
        size = _size(value)
        bits.put(*ac_codes[(run << 4) | size])
        _put_value(bits, value, size)
        last = index
    if last != 63:
        bits.put(*ac_codes[0x00])


def _random_ac(rng: random.Random, density: float, ac_max: int) -> list[tuple[int, int]]:
    if rng.random() >= density:
        return []
    indices = sorted(rng.sample(range(1, 64), rng.randint(1, 6)))
    if rng.random() < 0.1:
        indices = sorted(set(indices) | {63})
    if rng.random() < 0.1:
        indices = sorted(set(indices) | {40})
    out = []
    for index in indices:
        magnitude = rng.choice([m for m in (1, 2, 3, 7, 31, 100, 1023) if m <= ac_max])
        out.append((index, rng.choice((-1, 1)) * magnitude))
    return out


def encode_jpeg(
    width: int,
    height: int,
    levels: Callable[[int, int], float],
    sampling: tuple[tuple[int, int], ...] = ((2, 2), (1, 1), (1, 1)),
    restart: int = 0,
    seed: int = 0,
    ac_density: float = 0.3,
    app_bytes: int = 0,
    ac_max: int = 1023,
    chroma_dc: int = 60,
    luma_ac: dict | None = None,
    luma_table: int = 0,
    luma_quantiser: int = 8,
) -> bytes:
    """A baseline JPEG whose luma block (bx, by) has mean `levels(bx, by)` (rounded to an integer 0..255).

    The defaults stress the decoder (AC coefficients far outside the pixel range, strong random chroma): the luma means are
    still exact. `ac_max=4, chroma_dc=3` gives pictures that a real decoder (Pillow) also reads as the intended gray levels.
    `luma_table` is the DQT id of the luma component (table 0 then holds a decoy of 40s), `luma_quantiser` its value (a DQT
    with 16-bit entries above 255); the level grid must then be representable: (level - 128) * 8 divisible by the quantiser.
    When `luma_ac` is a dict it receives {(bx, by): [(zigzag index, coefficient)]} for the luma blocks that carry AC terms.
    """
    rng = random.Random(seed)
    ncomp = len(sampling)
    header_sampling = sampling
    if ncomp == 1:
        sampling = ((1, 1),)
    hmax = max(h for h, _ in sampling)
    vmax = max(v for _, v in sampling)
    mcux = -(-width // (8 * hmax))
    mcuy = -(-height // (8 * vmax))
    blocks_x = -(-width // 8)
    blocks_y = -(-height // 8)

    def level(bx: int, by: int) -> int:
        value = levels(min(bx, blocks_x - 1), min(by, blocks_y - 1))
        return max(0, min(255, int(round(value))))

    bits = _Bits()
    preds = [0] * ncomp
    mcu = 0
    restart_number = 0
    for my in range(mcuy):
        for mx in range(mcux):
            if restart and mcu and mcu % restart == 0:
                bits.flush()
                bits.out += bytes((0xFF, 0xD0 + restart_number % 8))
                restart_number += 1
                preds = [0] * ncomp
            for c, (h, v) in enumerate(sampling):
                table = 0 if c == 0 else 1
                for dy in range(v):
                    for dx in range(h):
                        if c == 0:
                            dc, rest = divmod((level(mx * h + dx, my * v + dy) - 128) * 8, luma_quantiser)
                            assert not rest, "level not representable with this quantiser"
                        else:
                            dc = rng.randint(-chroma_dc, chroma_dc)
                        ac = _random_ac(rng, ac_density, ac_max)
                        if c == 0 and ac and luma_ac is not None:
                            luma_ac[(mx * h + dx, my * v + dy)] = ac
                        _put_block(bits, _CODES[(0, table)], _CODES[(1, table)], dc - preds[c], ac)
                        preds[c] = dc
            mcu += 1
    bits.flush()

    out = bytearray(b"\xff\xd8")
    out += b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    if app_bytes:
        out += b"\xff\xed" + struct.pack(">H", app_bytes + 2) + bytes(rng.randrange(256) for _ in range(app_bytes))
    if luma_table:
        out += b"\xff\xdb\x00\x43\x00" + bytes([40] * 64)
    if luma_quantiser > 255:
        out += b"\xff\xdb" + struct.pack(">HB", 2 + 1 + 128, 0x10 | luma_table) + struct.pack(">64H", *([luma_quantiser] * 64))
    else:
        out += b"\xff\xdb\x00\x43" + bytes([luma_table]) + bytes([luma_quantiser] * 64)
    out += b"\xff\xdb\x00\x43\x01" + bytes([16] * 64)
    out += b"\xff\xc0" + struct.pack(">HBHHB", 8 + 3 * ncomp, 8, height, width, ncomp)
    for c, (h, v) in enumerate(header_sampling):
        out += bytes((c + 1, (h << 4) | v, luma_table if c == 0 else 1))
    out += _DHT
    if restart:
        out += b"\xff\xdd\x00\x04" + struct.pack(">H", restart)
    out += b"\xff\xda" + struct.pack(">HB", 6 + 2 * ncomp, ncomp)
    for c in range(ncomp):
        out += bytes((c + 1, 0x00 if c == 0 else 0x11))
    out += b"\x00\x3f\x00"
    out += bits.out
    out += b"\xff\xd9"
    return bytes(out)


_FORWARD = [
    [(math.sqrt(0.125) if u == 0 else 0.5) * math.cos((2 * x + 1) * u * math.pi / 16.0) for x in range(8)] for u in range(8)
]


def encode_gray_pixels(width: int, height: int, pixel: Callable[[int, int], int], quantiser: int = 4) -> bytes:
    """A grayscale baseline JPEG of an arbitrary pixel function (a forward DCT of every 8x8 block, uniform quantiser).

    Edge pixels beyond the image repeat the last row/column, like real encoders. Hard edges inside blocks (a 20x35 px
    cell grid, say) give the strong AC terms a real screenshot has; flat blocks cost almost nothing."""
    blocks_x, blocks_y = -(-width // 8), -(-height // 8)
    bits = _Bits()
    pred = 0
    for by in range(blocks_y):
        for bx in range(blocks_x):
            rows = [[pixel(min(bx * 8 + x, width - 1), min(by * 8 + y, height - 1)) - 128 for x in range(8)] for y in range(8)]
            flat = all(value == rows[0][0] for row in rows for value in row)
            if flat:
                coefs = [rows[0][0] * 8] + [0] * 63
            else:
                tmp = [[sum(row[x] * _FORWARD[u][x] for x in range(8)) for u in range(8)] for row in rows]
                coefs = [0] * 64
                for v in range(8):
                    for u in range(8):
                        coefs[v * 8 + u] = sum(tmp[y][u] * _FORWARD[v][y] for y in range(8))
            quantised = [int(round(c / quantiser)) for c in coefs]
            ac = [(k, quantised[_ZIGZAG[k]]) for k in range(1, 64) if quantised[_ZIGZAG[k]]]
            _put_block(bits, _CODES[(0, 0)], _CODES[(1, 0)], quantised[0] - pred, ac)
            pred = quantised[0]
    bits.flush()
    out = bytearray(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    out += b"\xff\xdb\x00\x43\x00" + bytes([quantiser] * 64)
    out += b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + bytes((1, 0x11, 0))
    out += _DHT + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + bits.out + b"\xff\xd9"
    return bytes(out)


_ZIGZAG = (
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55,
    62, 63,
)


def _block_offsets(ac: list[tuple[int, int]], quantiser: int = 8) -> list[float]:
    """The exact inverse DCT of the AC terms of one block (row-major 64 pixel offsets from the block mean)."""
    out = [0.0] * 64
    for index, value in ac:
        natural = _ZIGZAG[index]
        v, u = divmod(natural, 8)
        scale = value * quantiser * 0.25 * (math.sqrt(0.5) if u == 0 else 1.0) * (math.sqrt(0.5) if v == 0 else 1.0)
        for y in range(8):
            cy = math.cos((2 * y + 1) * v * math.pi / 16.0)
            for x in range(8):
                out[y * 8 + x] += scale * cy * math.cos((2 * x + 1) * u * math.pi / 16.0)
    return out


def expected_thumbnail(
    width: int,
    height: int,
    levels: Callable[[int, int], float],
    out_w: int = 32,
    out_h: int = 18,
    luma_ac: dict | None = None,
    quantiser: int = 8,
) -> list[int]:
    """The box average of the per-pixel luma image, with Pillow's BOX coverage (`ImagingResample`) written out per pixel.

    Pixels are the block level plus, for the blocks listed in `luma_ac` (see `encode_jpeg`), their unclamped AC inverse DCT."""

    def cells(size: int, out: int) -> list[list[int]]:
        scale = size / out
        support = 0.5 * max(scale, 1.0)
        inverse = 1.0 / max(scale, 1.0)
        members: list[list[int]] = []
        for cell in range(out):
            center = (cell + 0.5) * scale
            low = max(int(center - support + 0.5), 0)
            high = min(int(center + support + 0.5), size)
            members.append([p for p in range(low, high) if -0.5 < (p - center + 0.5) * inverse <= 0.5])
        return members

    def level(bx: int, by: int) -> int:
        return max(0, min(255, int(round(levels(bx, by)))))

    offsets = {key: _block_offsets(ac, quantiser) for key, ac in (luma_ac or {}).items()}
    xs, ys = cells(width, out_w), cells(height, out_h)
    out = []
    for cell_y in ys:
        for cell_x in xs:
            total = 0.0
            for y in cell_y:
                for x in cell_x:
                    total += level(x >> 3, y >> 3)
                    block = offsets.get((x >> 3, y >> 3))
                    if block is not None:
                        total += block[(y & 7) * 8 + (x & 7)]
            value = total / (len(cell_x) * len(cell_y))
            out.append(0 if value < 0.0 else 255 if value >= 254.5 else int(value + 0.5))
    return out
