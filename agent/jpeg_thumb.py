"""Pure-stdlib JPEG -> 32x18 grayscale thumbnail (no Pillow): luma DC levels, plus AC terms where a cell cuts a block.

`decode_jpeg_thumbnail(data)` returns the same thing `Image.open(data).convert("L").resize((32, 18), BOX)` returns, as a flat
list of 576 ints (0..255, row-major), or None when the bytes are not a JPEG this module can decode. It never raises, does no
I/O, uses no randomness and imports only the standard library. The only state is a small bounded memo of Huffman lookup
tables (a pure function of the DHT bytes).

Why (almost) DC-only is enough. A 32x18 thumbnail of a 1600x1000 frame averages 50x55 pixels per cell. The DC coefficient of
an 8x8 luma block *is* the block's mean (DC * quantiser / 8 + 128), so a cell that contains whole blocks only is the weighted
mean of their DC levels, and the AC coefficients (edges, texture) average out of the box filter exactly: the integral of any
AC basis function over a full 8x8 block is zero. The AC coefficients of those blocks are therefore only *skipped* (EOB, ZRL,
byte stuffing, restart markers): the bit stream has to be parsed to find the next block, and the DC prediction chains through
every block, so there is no early exit and no skipping of whole regions: the cost is the Huffman decode of the whole scan.

A cell edge that cuts through a block is different: the pixels on both sides would get the block mean, a hard edge at a 20 px
cell (640x640 frames) is then off by several levels, and small high-contrast features flip the scene classification. For
exactly those luma blocks (every block whose 8 pixel columns or rows do not all belong to one cell, computed from the
geometry: `_cut_blocks`) the decoder also reads the value bits of every AC coefficient (a second AC lookup table that keeps the
size of the symbol) and integrates the exact, unclamped inverse DCT of the block over its intersections with the cells
(`_corrections`): per nonzero coefficient and intersection two multiplications, no IDCT and no pixel plane. On the DCT basis
that is a sum of coefficient x (sum of the basis function over the pixels of the intersection), separable per axis. Blocks
inside one cell, all chroma blocks and blocks without AC terms (EOB first) keep the cheap path. The result equals the box average of
the decoded luma plane except for what a real decoder does to single pixels (clamping to 0..255, rounding, the colour
conversion), i.e. within 1-2 levels on real frames and exactly on flat-cell grids. A full-plane baseline decode is deliberately
NOT implemented.

Supported: baseline (SOF0) and extended-sequential (SOF1) 8-bit Huffman JPEG, one interleaved scan, 1 component (gray) or 3
components (YCbCr, first component = luma at full resolution, any common sampling: 4:2:0, 4:2:2, 4:4:0, 4:4:4, 4:1:1),
restart intervals (DRI/RSTn), APPn/COM segments skipped, 8- and 16-bit quantisation tables, any image size up to
`MAX_DIMENSION` per side and `MAX_PIXELS` in total.

None (never garbage, never an exception) for: progressive (SOF2), lossless, hierarchical, arithmetic or 12-bit JPEG;
4-component (CMYK/YCCK) and 2-component images; RGB-coded JPEG (Adobe transform 0 or component ids R, G, B); several scans
(non-interleaved baseline); PNG or any other format; truncated or corrupt data (invalid Huffman code, coefficient overrun,
fewer restart intervals than needed, scan shorter than the image needs); missing quantisation or Huffman tables; zero or
absurd dimensions; non-bytes input. A header that promises more blocks than the bytes can hold (at least 2 bits per block)
is rejected before anything is allocated, so a huge-dimension header costs microseconds.

The cell geometry is Pillow's BOX filter on the full image, ported exactly (`_axis_geometry`): every pixel row/column is
assigned to the output cell whose box contains its centre, pixels past the image edge do not exist, and each luma block
contributes its mean once per pixel it covers (so blocks overhanging the image edge are weighted by their real coverage; they
are "cut" blocks and get the AC treatment too). The result is rounded to the nearest integer and clamped to 0..255.

Cost (one CPU core, Python 3.12, scripts/bench_jpeg_thumb.py; README "Pure-Python JPEG decoder" has the table): linear in
the encoded size (about 5.5 MB/s); the cut blocks (23 % of the luma blocks at 1600x1000, 36 % at 640x640) cost more per
symbol than skipped ones. Typically 3-30 ms for the kit's 6-130 KB frames, about 80 ms for a 450 KB full-detail 1600x1000
frame and up to about 220 ms for a 1.2 MB white-noise one: not every kit frame is under 20 ms. The perception layer caches the
last decodes (agent/perception.py), so a frame is decoded once per tick.
"""

from __future__ import annotations

import math
import re
import struct
from functools import lru_cache
from typing import Any

THUMB_WIDTH = 32
THUMB_HEIGHT = 18

MAX_DIMENSION = 8192
MAX_PIXELS = 16 * 1024 * 1024
MAX_BLOCKS_PER_MCU = 10

_SQRT_HALF = math.sqrt(0.5)
_MASK = [(1 << i) - 1 for i in range(65)]
_SCAN_END = re.compile(rb"\xff[\x01-\xcf\xd8-\xfe]")
_RESTART = re.compile(rb"\xff[\xd0-\xd7]")
_STUFFED = b"\xff\x00"

_EOB_ADVANCE = 100
_BAD_ADVANCE = 10000
_ZRL_ADVANCE = 16
_UNSUPPORTED_SOF = frozenset((0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xCB, 0xCC, 0xCD, 0xCE, 0xCF))

_ZIGZAG = (
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55,
    62, 63,
)
# which zigzag positions a block cut on one axis only can use: along the other axis the cell covers whole rows (or columns), where
# every basis function but the constant integrates to zero. Index: 1 = cut by a vertical cell edge only (horizontal
# frequencies), 2 = by a horizontal edge only, 3 = both. 16 padding entries: a corrupt run can point past index 63 (the
# end-of-block check rejects such a block afterwards).
_KEEP = (
    None,
    bytes(1 if _ZIGZAG[k] < 8 else 0 for k in range(64)) + bytes(16),
    bytes(1 if _ZIGZAG[k] % 8 == 0 else 0 for k in range(64)) + bytes(16),
    b"\x01" * 64 + bytes(16),
)
_LAST = tuple(max((k for k in range(64) if keep[k]), default=0) if keep else 63 for keep in _KEEP)  # last position that can matter
_COS = tuple(tuple(math.cos((2 * x + 1) * u * math.pi / 16.0) * (0.5 * _SQRT_HALF if u == 0 else 0.5) for x in range(8)) for u in range(8))

_TABLE_CACHE_SIZE = 12
_tables: dict[tuple[str, bytes], list[int]] = {}


def decode_jpeg_thumbnail(data: Any) -> list[int] | None:
    """The 32x18 grayscale thumbnail of a baseline/extended-sequential Huffman JPEG, or None. Never raises."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    try:
        return _decode(bytes(data))
    except Exception:
        return None


def _decode(data: bytes) -> list[int] | None:
    parsed = _parse(data)
    if parsed is None:
        return None
    width, height, comps, quant, tables, restart, adobe_transform, scan_pos = parsed
    ncomp = len(comps)
    if adobe_transform == 0 and ncomp == 3:
        return None
    if ncomp == 3 and tuple(c[0] for c in comps) == (0x52, 0x47, 0x42):
        return None
    if ncomp == 1:
        hmax = vmax = 1
        sampling = [(1, 1)]
    else:
        sampling = [(c[1], c[2]) for c in comps]
        hmax = max(h for h, _ in sampling)
        vmax = max(v for _, v in sampling)
        if sampling[0] != (hmax, vmax):
            return None
    per_mcu = sum(h * v for h, v in sampling)
    if per_mcu > MAX_BLOCKS_PER_MCU:
        return None
    mcux = -(-width // (8 * hmax))
    mcuy = -(-height // (8 * vmax))
    nmcu = mcux * mcuy
    scan = _read_scan(data, scan_pos, comps, tables)
    if scan is None:
        return None
    dc_ids, ac_ids, entropy = scan
    segments = _split_segments(entropy, restart, nmcu)
    if segments is None:
        return None
    if sum(len(s) for s in segments) * 8 < nmcu * per_mcu * 2:
        return None

    xs = _axis_geometry(width, THUMB_WIDTH)
    ys = _axis_geometry(height, THUMB_HEIGHT)
    if xs is None or ys is None:
        return None
    template = []
    luma_h, luma_v = sampling[0]
    bw = mcux * luma_h
    bh = mcuy * luma_v
    cut = _cut_blocks(xs[1], ys[1], bw, bh)
    for index, (h, v) in enumerate(sampling):
        luma = index == 0
        dct = _table("dc_luma" if luma else "dc_skip", tables[(0, dc_ids[index])])
        act = _table("ac", tables[(1, ac_ids[index])])
        actf = _table("ac_full", tables[(1, ac_ids[index])]) if luma and cut is not None else None
        if dct is None or act is None or (luma and cut is not None and actf is None):
            return None
        for dy in range(v):
            for dx in range(h):
                template.append((dct, act, actf, luma, dy * bw + dx if luma else 0))
    if ncomp == 1:
        bases = list(range(nmcu))
    else:
        bases = [my * luma_v * bw + mx * luma_h for my in range(mcuy) for mx in range(mcux)]
    decoded = _decode_luma_dc(segments, bases, template, restart, bw * bh, cut)
    if decoded is None:
        return None
    lum, acs = decoded
    qtab = quant[comps[0][3]]
    corrections = _corrections(acs, bw, qtab, xs[1], ys[1]) if acs else None
    return _thumbnail(lum, bw, width, height, qtab[0] / 8.0, xs[0], ys[0], corrections)


def _parse(data: bytes):
    n = len(data)
    if n < 4 or data[0] != 0xFF or data[1] != 0xD8:
        return None
    pos = 2
    qdc: dict[int, tuple[int, ...]] = {}
    tables: dict[tuple[int, int], tuple[bytes, bytes]] = {}
    frame = None
    restart = 0
    adobe = None
    while True:
        if pos >= n or data[pos] != 0xFF:
            return None
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            return None
        marker = data[pos]
        pos += 1
        if marker == 0x00 or marker == 0xD9:
            return None
        if marker == 0xD8 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > n:
            return None
        length = (data[pos] << 8) | data[pos + 1]
        if length < 2 or pos + length > n:
            return None
        seg = data[pos + 2 : pos + length]
        pos += length
        if marker in _UNSUPPORTED_SOF:
            return None
        if marker == 0xC0 or marker == 0xC1:
            if frame is not None:
                return None
            frame = _parse_frame(seg)
            if frame is None:
                return None
        elif marker == 0xC4:
            if not _parse_dht(seg, tables):
                return None
        elif marker == 0xDB:
            if not _parse_dqt(seg, qdc):
                return None
        elif marker == 0xDD:
            if len(seg) != 2:
                return None
            restart = (seg[0] << 8) | seg[1]
        elif marker == 0xEE:
            if seg[:5] == b"Adobe" and len(seg) >= 12:
                adobe = seg[11]
        elif marker == 0xDA:
            if frame is None:
                return None
            width, height, comps = frame
            if comps[0][3] not in qdc:
                return None
            return width, height, comps, qdc, tables, restart, adobe, (pos - length, length)


def _parse_frame(seg: bytes):
    if len(seg) < 6 or seg[0] != 8:
        return None
    height = (seg[1] << 8) | seg[2]
    width = (seg[3] << 8) | seg[4]
    ncomp = seg[5]
    if ncomp not in (1, 3) or len(seg) != 6 + 3 * ncomp:
        return None
    if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION) or width * height > MAX_PIXELS:
        return None
    comps = []
    for i in range(ncomp):
        cid, sampling, tq = seg[6 + 3 * i : 9 + 3 * i]
        h, v = sampling >> 4, sampling & 15
        if not (1 <= h <= 4 and 1 <= v <= 4) or tq > 3:
            return None
        comps.append((cid, h, v, tq))
    if len({c[0] for c in comps}) != ncomp:
        return None
    return width, height, comps


def _parse_dqt(seg: bytes, qdc: dict[int, tuple[int, ...]]) -> bool:
    pos = 0
    while pos < len(seg):
        pq, tq = seg[pos] >> 4, seg[pos] & 15
        if pq > 1 or tq > 3:
            return False
        size = 64 * (pq + 1)
        if pos + 1 + size > len(seg):
            return False
        body = seg[pos + 1 : pos + 1 + size]
        qdc[tq] = tuple(body) if pq == 0 else tuple((body[i] << 8) | body[i + 1] for i in range(0, size, 2))
        pos += 1 + size
    return True


def _parse_dht(seg: bytes, tables: dict) -> bool:
    pos = 0
    while pos < len(seg):
        if pos + 17 > len(seg):
            return False
        tc, th = seg[pos] >> 4, seg[pos] & 15
        if tc > 1 or th > 3:
            return False
        counts = seg[pos + 1 : pos + 17]
        total = sum(counts)
        if total > 256 or pos + 17 + total > len(seg):
            return False
        tables[(tc, th)] = (bytes(counts), bytes(seg[pos + 17 : pos + 17 + total]))
        pos += 17 + total
    return True


def _read_scan(data: bytes, header, comps, tables):
    start, length = header
    seg = data[start + 2 : start + length]
    ncomp = len(comps)
    if len(seg) != 4 + 2 * ncomp or seg[0] != ncomp:
        return None
    dc_ids, ac_ids = [], []
    for i in range(ncomp):
        cid, selector = seg[1 + 2 * i], seg[2 + 2 * i]
        if cid != comps[i][0]:
            return None
        td, ta = selector >> 4, selector & 15
        if (0, td) not in tables or (1, ta) not in tables:
            return None
        dc_ids.append(td)
        ac_ids.append(ta)
    ss, se, approx = seg[1 + 2 * ncomp :]
    if ss != 0 or se != 63 or approx != 0:
        return None
    begin = start + length
    end = _SCAN_END.search(data, begin)
    entropy = data[begin : end.start() if end else len(data)]
    return dc_ids, ac_ids, entropy


def _split_segments(entropy: bytes, restart: int, nmcu: int):
    if restart:
        needed = -(-nmcu // restart)
        parts = _RESTART.split(entropy)
        while len(parts) > needed and not parts[-1]:
            parts.pop()
        if len(parts) != needed:
            return None
    else:
        parts = [entropy]
    return [p.replace(_STUFFED, b"\xff") if b"\xff" in p else p for p in parts]


def _table(kind: str, definition: tuple[bytes, bytes]) -> list[int] | None:
    key = (kind, definition[0] + definition[1])
    table = _tables.get(key)
    if table is None:
        table = _build_table(kind, definition[0], definition[1])
        if table is None:
            return None
        if len(_tables) >= _TABLE_CACHE_SIZE:
            _tables.pop(next(iter(_tables)))
        _tables[key] = table
    return table


def _build_table(kind: str, counts: bytes, symbols: bytes) -> list[int] | None:
    """A 16-bit-peek lookup table: entry -> bits to consume (and what the symbol means, see `_decode_luma_dc`)."""
    ac = kind in ("ac", "ac_full")
    full = kind == "ac_full"
    # "ac" entries: bits | advance << 5; "ac_full" entries: bits | size << 5 | advance << 9 (the value bits are read)
    shift = 9 if full else 5
    bad = 1 | (_BAD_ADVANCE << shift) if ac else 0
    table = [bad] * 65536
    code = 0
    index = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            symbol = symbols[index]
            index += 1
            if code >= (1 << length):
                return None
            if ac:
                run, size = symbol >> 4, symbol & 15
                if symbol == 0x00:
                    entry = length | (_EOB_ADVANCE << shift)
                elif symbol == 0xF0:
                    entry = length | (_ZRL_ADVANCE << shift)
                elif size == 0 or size > 10:
                    entry = bad
                else:
                    entry = (length + size) | ((run + 1) << shift) | (size << 5 if full else 0)
            elif symbol > 11:
                entry = bad
            elif kind == "dc_luma":
                entry = length | (symbol << 5)
            else:
                entry = length + symbol
            low = code << (16 - length)
            high = (code + 1) << (16 - length)
            table[low:high] = [entry] * (high - low)
            code += 1
        code <<= 1
    return table


def _decode_luma_dc(segments, bases, template, restart, size, cut):
    """Huffman-decode every block of every MCU. Keeps the DC level of the luma blocks and, for the luma blocks a thumbnail
    cell boundary cuts (`cut[position]`), their AC coefficients too: `(dc levels, {position: [(zigzag index, value), ...]})`
    (None on any inconsistency)."""
    lum = [0] * size
    acs: dict[int, list[tuple[int, int]]] = {}
    total = len(bases)
    masks = _MASK
    start = 0
    for seg in segments:
        count = min(restart, total - start) if restart else total
        if count <= 0:
            break
        padded = seg + b"\x00" * (16 + (-len(seg) % 8))
        words = struct.unpack(">%dQ" % (len(padded) // 8), padded)
        acc = nb = wi = 0
        pred = 0
        for base in bases[start : start + count]:
            for dct, act, actf, luma, offset in template:
                if nb < 32:
                    acc = ((acc & masks[nb]) << 64) | words[wi]
                    wi += 1
                    nb += 64
                e = dct[(acc >> (nb - 16)) & 0xFFFF]
                if not e:
                    return None
                if luma:
                    nb -= e & 31
                    s = e >> 5
                    if s:
                        v = (acc >> (nb - s)) & masks[s]
                        nb -= s
                        pred += v if v >> (s - 1) else v - masks[s]
                    position = base + offset
                    lum[position] = pred
                    k = 1
                    kind = cut[position] if cut is not None else 0
                    if kind:
                        keep = _KEEP[kind]
                        limit = _LAST[kind]
                        coefs = []
                        while k <= limit:
                            if nb < 32:
                                acc = ((acc & masks[nb]) << 64) | words[wi]
                                wi += 1
                                nb += 64
                            e = actf[(acc >> (nb - 16)) & 0xFFFF]
                            nb -= e & 31
                            k += e >> 9
                            s = (e >> 5) & 15
                            if s and keep[k - 1]:
                                v = (acc >> nb) & masks[s]
                                coefs.append((k - 1, v if v >> (s - 1) else v - masks[s]))
                        if coefs:
                            acs[position] = coefs
                else:
                    nb -= e
                    k = 1
                while k < 64:
                    if nb < 32:
                        acc = ((acc & masks[nb]) << 64) | words[wi]
                        wi += 1
                        nb += 64
                    e = act[(acc >> (nb - 16)) & 0xFFFF]
                    nb -= e & 31
                    k += e >> 5
                if k != 64 and (k < 101 or k > 163):
                    return None
        if wi * 64 - nb > len(seg) * 8:
            return None
        start += count
    if start != total:
        return None
    return lum, acs


@lru_cache(maxsize=16)
def _axis_geometry(in_size: int, out_size: int):
    """Pillow's BOX coverage for one axis. Returns `(cells, blocks)`: per cell ((block, pixel count), ...) over the 8-pixel
    blocks, and per block ((cell, pixel mask), ...), the mask being the in-block pixel offsets that belong to that cell."""
    scale = in_size / out_size
    filterscale = max(scale, 1.0)
    support = 0.5 * filterscale
    inverse = 1.0 / filterscale
    cells = []
    masks: dict[tuple[int, int], int] = {}
    for cell in range(out_size):
        center = (cell + 0.5) * scale
        low = max(int(center - support + 0.5), 0)
        high = min(int(center + support + 0.5), in_size)
        counts: dict[int, int] = {}
        for pixel in range(low, high):
            t = (pixel - center + 0.5) * inverse
            if -0.5 < t <= 0.5:
                block = pixel >> 3
                counts[block] = counts.get(block, 0) + 1
                masks[(block, cell)] = masks.get((block, cell), 0) | (1 << (pixel & 7))
        if not counts:
            return None
        cells.append(tuple(counts.items()))
    blocks: list[list[tuple[int, int]]] = [[] for _ in range(-(-in_size // 8))]
    for (block, cell), mask in sorted(masks.items()):
        blocks[block].append((cell, mask))
    return tuple(cells), tuple(tuple(parts) for parts in blocks)


def _cut_blocks(x_blocks, y_blocks, stride: int, rows: int) -> bytearray | None:
    """Per luma block (in the padded block grid): 0 when all its pixels are in one cell, 1 / 2 / 3 when vertical / horizontal /
    both kinds of cell edge cut it; None when no block is cut.

    Such a block gets its AC terms integrated over the cell intersections instead of being taken as its mean."""
    simple_x = [len(parts) == 1 and parts[0][1] == 255 for parts in x_blocks]
    simple_y = [len(parts) == 1 and parts[0][1] == 255 for parts in y_blocks]
    if all(simple_x) and all(simple_y):
        return None
    cut = bytearray(stride * rows)
    row_x = bytes(0 if flag else 1 for flag in simple_x)
    row_y = bytes(2 if flag else 3 for flag in simple_x)
    for index, flag in enumerate(simple_y):
        cut[index * stride : index * stride + len(row_x)] = row_x if flag else row_y
    return cut


@lru_cache(maxsize=256)
def _basis_sums(mask: int) -> tuple[float, ...]:
    """For a set of pixel offsets in a block: sum over them of the (normalised) DCT basis function, per frequency."""
    return tuple(sum(_COS[u][x] for x in range(8) if mask >> x & 1) for u in range(8))


def _corrections(acs, stride: int, quant, x_blocks, y_blocks) -> list[float]:
    """Level sums the AC coefficients of the cut blocks add to the cells (the DC part is the block mean, already counted)."""
    corrections = [0.0] * (THUMB_WIDTH * THUMB_HEIGHT)
    zigzag = _ZIGZAG
    for position, coefs in acs.items():
        block_y, block_x = divmod(position, stride)
        for cell_x, mask_x in x_blocks[block_x]:
            sums_x = _basis_sums(mask_x)
            rows = [0.0] * 8
            for k, value in coefs:
                natural = zigzag[k]
                rows[natural >> 3] += value * quant[k] * sums_x[natural & 7]
            for cell_y, mask_y in y_blocks[block_y]:
                sums_y = _basis_sums(mask_y)
                total = 0.0
                for v in range(8):
                    if rows[v]:
                        total += rows[v] * sums_y[v]
                corrections[cell_y * THUMB_WIDTH + cell_x] += total
    return corrections


def _thumbnail(lum, stride, width, height, scale, xs, ys, corrections=None) -> list[int] | None:
    blocks_x = -(-width // 8)
    nx = [sum(c for _, c in cell) for cell in xs]
    out: list[int] = []
    for j, cell_y in enumerate(ys):
        ny = sum(c for _, c in cell_y)
        column = None
        for block_row, count in cell_y:
            row = lum[block_row * stride : block_row * stride + blocks_x]
            if column is None:
                column = [count * g for g in row]
            else:
                column = [a + count * g for a, g in zip(column, row)]
        for i, cell_x in enumerate(xs):
            total = 0
            for block, count in cell_x:
                total += count * column[block]
            ac = corrections[j * THUMB_WIDTH + i] if corrections is not None else 0.0
            value = (total * scale + ac) / (nx[i] * ny) + 128.0
            out.append(0 if value < 0.0 else 255 if value >= 254.5 else int(value + 0.5))
    return out
