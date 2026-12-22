"""Compose proportional NVL text in the fixed cells used by the HDB keyword UI.

Each cell is addressed by one unused kanji (two CP932 bytes, three UTF-8
bytes). Never change the advance or bitmap of a normal dialogue character.
"""
from __future__ import annotations

import struct
from collections import Counter
from pathlib import Path

from tools.font.inspect_bffnt import parse_bffnt
from tools.font.patch_bffnt import (
    CELL_H, CELL_W, CELL_STRIDE_X, CELL_STRIDE_Y, CELLS_PER_ROW,
    GLYPHS_PER_SHEET, SHEET_BYTES, SHEET_H, decode_bc4_block, encode_bc4_block,
    get_addr_block_linear, repack_font_bea,
)

STEP = 54
MAX_TERM = 15  # 16th character disappeared in the Dark 08 selection pane.


def free_slots(cmap: dict[int, int], used: set[str]):
    """Skip aliases, reserved characters and CP932 codes that do not round-trip."""
    counts = Counter(cmap.values())
    for code, index in sorted(cmap.items(), key=lambda pair: pair[1]):
        if not 0x4E00 <= code <= 0x9FFF or counts[index] != 1:
            continue
        char = chr(code)
        if char in used:
            continue
        try:
            encoded = char.encode("cp932")
        except UnicodeEncodeError:
            continue
        if len(encoded) == 2 and encoded.decode("cp932") == char:
            yield char, index


def _blocks(base: int, index: int):
    """Yield only BC4 blocks intersecting this glyph, in top-down coordinates."""
    sheet, cell = divmod(index, GLYPHS_PER_SHEET)
    x = cell % CELLS_PER_ROW * CELL_STRIDE_X + 1
    y = cell // CELLS_PER_ROW * CELL_STRIDE_Y + 1
    for top in range(y // 4 * 4, y + CELL_H, 4):
        for left in range(x // 4 * 4, x + CELL_W, 4):
            address = get_addr_block_linear(left // 4, (SHEET_H - 4 - top) // 4)
            yield base + sheet * SHEET_BYTES + address, left - x, top - y


def _inside(x, y):
    return 0 <= x < CELL_W and 0 <= y < CELL_H


def _pixels(left, top):
    for j in range(16):
        yield j, left + j % 4, top + 3 - j // 4


def compose(run, keyword: bool):
    """Rasterize the entire run before splitting, including negative bearings."""
    pen = left = right = 0
    placements = []
    for cell, (bearing, ink, advance) in run:
        origin = pen + bearing
        placements.append((origin, ink, cell))
        left = min(left, origin)
        right = max(right, origin + ink)
        pen += advance

    width = max(right, pen) - left
    count = max(1, round(width / STEP))
    if keyword:
        count = min(count, MAX_TERM)
    length = count * STEP
    span = min(length, width)
    offset = (length - span) // 2
    # Tighten only when necessary. No cropping, even at the selection limit.
    samples = []
    for x in range(span):
        src = (x + 0.5) * width / span - 0.5
        i = int(src)
        samples.append((i, min(width - 1, i + 1), src - i))
    cells = [[] for _ in range(count)]
    for y in range(CELL_H):
        row = bytearray(width)
        for origin, ink, cell in placements:
            x = origin - left
            row[x:x + ink] = bytes(map(max, row[x:x + ink], cell[y][:ink]))
        output = bytearray(length)
        for x, (i, j, ratio) in enumerate(samples):
            output[offset + x] = round(row[i] * (1 - ratio) + row[j] * ratio)
        for i, cell in enumerate(cells):
            cell.append(bytes(output[i * STEP:(i + 1) * STEP]) + b"\0")
    return [tuple(cell) for cell in cells]


class KeywordFont:
    def __init__(self, raw: bytes, reserved: set[str]):
        self.info = parse_bffnt(raw)
        self.original = raw
        self.buffer = bytearray(raw)
        self.slots = free_slots(self.info.cmap, reserved)
        self.assigned = {}
        self.native = {}
        header = raw.find(b"BRTD", self.info.tglp["sheet_data_off"])
        if header < 0 or self.info.tglp["cell_width"] != CELL_W or self.info.tglp["cell_height"] != CELL_H:
            raise ValueError("Unsupported keyword font atlas")
        self.base = header + 16
        self.width_base = self.info.finf["cwdh_body_off"] + 8

    def _source(self, char):
        if char not in self.native:
            index = self.info.cmap[ord(char)]
            rows = [bytearray(CELL_W) for _ in range(CELL_H)]
            for addr, left, top in _blocks(self.base, index):
                block = decode_bc4_block(self.original[addr:addr + 8])
                for j, x, y in _pixels(left, top):
                    if _inside(x, y):
                        rows[y][x] = block[j]
            self.native[char] = rows, self.info.cwdh[index]
        return self.native[char]

    def _safe(self, index):
        # A 4x4 block can overlap the previous or next cell. Re-encoding
        # nonzero pixels in that neighbour would change an unrelated glyph.
        for addr, left, top in _blocks(self.base, index):
            if 0 <= left <= CELL_W - 4 and 0 <= top <= CELL_H - 4:
                continue
            block = decode_bc4_block(self.original[addr:addr + 8])
            if any(block[j] for j, x, y in _pixels(left, top) if not _inside(x, y)):
                return False
        return True

    def _store(self, key, cell, metrics):
        if key in self.assigned:
            return self.assigned[key]
        for char, index in self.slots:
            if self._safe(index):
                break
        else:
            raise ValueError("No safe unused CP932 glyphs left for HDB keywords")
        self.assigned[key] = char
        struct.pack_into("<bBB", self.buffer, self.width_base + 3 * index, *metrics)
        for addr, left, top in _blocks(self.base, index):
            block = decode_bc4_block(self.buffer[addr:addr + 8])
            for j, x, y in _pixels(left, top):
                if _inside(x, y):
                    block[j] = cell[y][x]
            self.buffer[addr:addr + 8] = encode_bc4_block(block)
        return char

    def plain(self, text: str) -> str:
        # Ordinary lines and suffixes do not need alignment to a later tag.
        return "".join(c if len(c.encode("utf-8")) == 3 else self._store(c, *self._source(c))
                       for c in text)

    def fixed(self, text: str, keyword: bool) -> str:
        if not text:
            return ""
        if text == " ":
            return "　"
        cells = compose((self._source(c) for c in text), keyword)
        return "".join(self._store(cell, cell, (0, STEP, STEP)) for cell in cells)

    def pack(self, template: Path) -> bytes:
        return repack_font_bea(template, bytes(self.buffer))
