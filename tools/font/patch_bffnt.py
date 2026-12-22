"""Reproducible PT-BR glyph injector for font/main.bffnt and Archive/font.nxonnx32.bea (T-0004, T-0014).

Composites the 30 missing PT-BR glyphs + a baseline-aligned compact proportional ellipsis
'…' (U+2026) directly from native glyphs already inside main.bffnt (matching exact stroke
weight and anti-aliasing with zero external font dependencies), writes them into free slots
7111..7141 on texture sheet 24 (BC4_UNORM, Tegra X1 block-linear, V-flipped) without
re-encoding sheet 0, extends CWDH (0..7141 = 7142 glyphs), and updates CMAP:
  1. True Unicode codepoints (for UTF-8 Lua UI strings, UTF-8 paths, and U+2026 -> 7141)
  2. Unused CP932 Cyrillic proxy codepoints U+0410..U+042D (for CP932 STCM2L/BIN_; note
     CP932 0x8163 already decodes natively to U+2026, so U+2026 -> 7141 covers both paths)
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path
from typing import Any

import zstandard as zstd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect_bffnt import PTBR_CHECK_CHARS, extract_bffnt_from_bea, parse_bffnt

SHEET_W = 1024
SHEET_H = 1024
SHEET_BYTES = 524288  # 1024*1024 / 2 (BC4_UNORM)
CELL_W = 55
CELL_H = 60
CELL_STRIDE_X = 56
CELL_STRIDE_Y = 61
CELLS_PER_ROW = 18
CELLS_PER_COL = 16
GLYPHS_PER_SHEET = CELLS_PER_ROW * CELLS_PER_COL  # 288
BLK_H_LOG2 = 4

ELLIPSIS_CHAR = "…"
ELLIPSIS_CODEPOINT = 0x2026
ELLIPSIS_GLYPH_INDEX = 7141  # Free slot on sheet 24 (after 7111..7140)
BEA_ZSTD_LEVEL = 9
BEA_ZSTD_WINDOW_LOG = 21  # Window Descriptor 0x58 (2 MiB), matching original Switch .bea


def get_addr_block_linear(x_blk: int, y_blk: int, width_blk: int = 256, bpp: int = 8, blk_h_log2: int = BLK_H_LOG2) -> int:
    w_gobs = (width_blk * bpp + 63) // 64
    gob_addr = (
        (y_blk // (8 << blk_h_log2)) * (512 << blk_h_log2) * w_gobs
        + (x_blk * bpp // 64) * (512 << blk_h_log2)
        + ((y_blk % (8 << blk_h_log2)) // 8) * 512
    )
    x_byte = (x_blk * bpp) % 64
    y_in_gob = y_blk % 8
    in_gob = (
        ((x_byte & 0x20) << 3)
        | ((y_in_gob & 0x06) << 5)
        | ((x_byte & 0x10) << 1)
        | ((y_in_gob & 0x01) << 4)
        | (x_byte & 0x0F)
    )
    return gob_addr + in_gob


def decode_bc4_block(blk: bytes) -> list[int]:
    a0, a1 = blk[0], blk[1]
    bits = int.from_bytes(blk[2:8], "little")
    if a0 > a1:
        lut = [a0, a1] + [((6 - i) * a0 + (i + 1) * a1) // 7 for i in range(6)]
    else:
        lut = [a0, a1] + [((4 - i) * a0 + (i + 1) * a1) // 5 for i in range(4)] + [0, 255]
    return [lut[(bits >> (3 * i)) & 7] for i in range(16)]


def encode_bc4_block(pixels16: list[int]) -> bytes:
    """Encode 16 grayscale pixels (4x4) into an 8-byte BC4_UNORM block."""
    pmin = min(pixels16)
    pmax = max(pixels16)
    if pmin == pmax:
        return bytes([pmax, pmin, 0, 0, 0, 0, 0, 0])
    # 8-level interpolation mode (a0 > a1)
    a0, a1 = pmax, pmin
    lut = [a0, a1] + [((6 - i) * a0 + (i + 1) * a1) // 7 for i in range(6)]
    bits = 0
    for i, val in enumerate(pixels16):
        best_idx = 0
        best_err = abs(val - lut[0])
        for j in range(1, 8):
            err = abs(val - lut[j])
            if err < best_err:
                best_err = err
                best_idx = j
        bits |= best_idx << (3 * i)
    return bytes([a0, a1]) + bits.to_bytes(6, "little")


def decode_sheet(sheet_bytes: bytes) -> list[list[int]]:
    """Decode a 1024x1024 V-flipped BC4 sheet into a top-down 2D pixel grid [y][x]."""
    grid = [[0] * SHEET_W for _ in range(SHEET_H)]
    for by in range(256):
        for bx in range(256):
            addr = get_addr_block_linear(bx, by)
            vals = decode_bc4_block(sheet_bytes[addr : addr + 8])
            for dy in range(4):
                gy = by * 4 + dy
                out_y = (SHEET_H - 1) - gy
                row = grid[out_y]
                base_x = bx * 4
                row[base_x : base_x + 4] = vals[dy * 4 : dy * 4 + 4]
    return grid


def encode_sheet(grid: list[list[int]]) -> bytes:
    """Encode a top-down 1024x1024 pixel grid [y][x] back to V-flipped Tegra BC4 bytes."""
    out = bytearray(SHEET_BYTES)
    for by in range(256):
        for bx in range(256):
            pixels16 = []
            for dy in range(4):
                gy = by * 4 + dy
                src_y = (SHEET_H - 1) - gy
                row = grid[src_y]
                base_x = bx * 4
                pixels16.extend(row[base_x : base_x + 4])
            addr = get_addr_block_linear(bx, by)
            out[addr : addr + 8] = encode_bc4_block(pixels16)
    return bytes(out)


def read_cell(grid: list[list[int]], glyph_in_sheet: int) -> list[list[int]]:
    col = glyph_in_sheet % CELLS_PER_ROW
    row = glyph_in_sheet // CELLS_PER_ROW
    x0 = col * CELL_STRIDE_X + 1
    y0 = row * CELL_STRIDE_Y + 1
    return [grid[y0 + y][x0 : x0 + CELL_W] for y in range(CELL_H)]


def write_cell(grid: list[list[int]], glyph_in_sheet: int, cell: list[list[int]]) -> None:
    col = glyph_in_sheet % CELLS_PER_ROW
    row = glyph_in_sheet // CELLS_PER_ROW
    x0 = col * CELL_STRIDE_X + 1
    y0 = row * CELL_STRIDE_Y + 1
    for y in range(CELL_H):
        grid[y0 + y][x0 : x0 + CELL_W] = cell[y]


def bbox(cell: list[list[int]], thresh: int = 20) -> tuple[int, int, int, int]:
    """Return (min_x, min_y, max_x, max_y) inclusive of pixels >= thresh."""
    xs, ys = [], []
    for y, row in enumerate(cell):
        for x, v in enumerate(row):
            if v >= thresh:
                xs.append(x)
                ys.append(y)
    if not xs:
        return (0, 0, 0, 0)
    return (min(xs), min(ys), max(xs), max(ys))


def crop(cell: list[list[int]], box: tuple[int, int, int, int]) -> list[list[int]]:
    x0, y0, x1, y1 = box
    return [cell[y][x0 : x1 + 1] for y in range(y0, y1 + 1)]


def scale_patch(patch: list[list[int]], new_w: int, new_h: int) -> list[list[int]]:
    """Bilinear resize of a small grayscale patch."""
    src_h = len(patch)
    src_w = len(patch[0]) if src_h else 0
    if src_w == 0 or src_h == 0 or new_w <= 0 or new_h <= 0:
        return [[0] * max(new_w, 1) for _ in range(max(new_h, 1))]
    out = [[0] * new_w for _ in range(new_h)]
    for y in range(new_h):
        sy = (y + 0.5) * src_h / new_h - 0.5
        y0 = max(0, min(src_h - 1, int(sy)))
        y1 = max(0, min(src_h - 1, y0 + 1))
        fy = max(0.0, sy - y0)
        for x in range(new_w):
            sx = (x + 0.5) * src_w / new_w - 0.5
            x0 = max(0, min(src_w - 1, int(sx)))
            x1 = max(0, min(src_w - 1, x0 + 1))
            fx = max(0.0, sx - x0)
            v = (
                patch[y0][x0] * (1 - fx) * (1 - fy)
                + patch[y0][x1] * fx * (1 - fy)
                + patch[y1][x0] * (1 - fx) * fy
                + patch[y1][x1] * fx * fy
            )
            out[y][x] = max(0, min(255, int(round(v))))
    return out


def blit_max(dst: list[list[int]], patch: list[list[int]], ox: int, oy: int) -> None:
    h, w = len(dst), len(dst[0])
    for py, row in enumerate(patch):
        dy = oy + py
        if 0 <= dy < h:
            drow = dst[dy]
            for px, val in enumerate(row):
                dx = ox + px
                if 0 <= dx < w and val > drow[dx]:
                    drow[dx] = val


def shift_cell_y(cell: list[list[int]], dy: int) -> list[list[int]]:
    out = [[0] * CELL_W for _ in range(CELL_H)]
    for y in range(CELL_H):
        ny = y + dy
        if 0 <= ny < CELL_H:
            out[ny] = list(cell[y])
    return out


def compose_ellipsis_from_period(
    period_cell: list[list[int]],
    period_cwdh: tuple[int, int, int],
) -> tuple[list[list[int]], tuple[int, int, int]]:
    """Compose a baseline-aligned compact proportional '…' (U+2026) from native '.'.

    Places 3 identical copies of the native period dot flush with its baseline bottom edge
    (instead of the vertically centered Japanese fullwidth ellipsis at glyph 226) and
    computes compact proportional CWDH (~30-36 px vs 54 px original).
    """
    _ = period_cwdh  # kept in signature for symmetry with other native glyph composers
    bx0, by0, bx1, by1 = bbox(period_cell)
    if (bx0, by0, bx1, by1) == (0, 0, 0, 0):
        raise ValueError("Period cell is empty; cannot compose ellipsis glyph")
    dot_patch = crop(period_cell, (bx0, by0, bx1, by1))
    src_w = bx1 - bx0 + 1
    src_h = by1 - by0 + 1

    # Scale slightly (~77%, capped at 10x10 for native 13x13 '.') so 3 dots + 2px transparent
    # gaps stay cleanly separated after BC4 compression (step=12 aligns with 4px BC4 blocks)
    # and yield a compact proportional char_width in the ~30-36 px range.
    dot_w = max(6, min(10, int(round(src_w * 0.77))))
    dot_h = max(6, min(10, int(round(src_h * 0.77))))
    scaled_dot = scale_patch(dot_patch, dot_w, dot_h) if (dot_w, dot_h) != (src_w, src_h) else dot_patch

    gap = 2
    step = dot_w + gap
    oy = max(0, by1 - dot_h + 1)  # flush with native '.' bottom edge on baseline (y=49/50)
    canvas = [[0] * CELL_W for _ in range(CELL_H)]
    for i in range(3):
        ox = i * step
        if ox + dot_w > CELL_W:
            raise ValueError(f"Composed ellipsis exceeds CELL_W ({ox + dot_w} > {CELL_W})")
        blit_max(canvas, scaled_dot, ox, oy)

    cb0, _cy0, cb1, _cy1 = bbox(canvas)
    gw = cb1 - cb0 + 1
    left = 1
    cw = left + gw + 1  # symmetric 1px sidebearings -> (1, 34, 36) for native 13x13 '.'
    return canvas, (left, gw, cw)


def validate_remap_entries(entries: list[dict[str, Any]]) -> None:
    """Validate cp932_remap.json consistency, including exact CP932 hex encoding."""
    seen_chars: set[str] = set()
    seen_proxies: set[str] = set()
    seen_glyphs: set[int] = set()
    for e in entries:
        ch = e["char"]
        proxy = e["proxy_char"]
        gidx = e["glyph_index"]
        if ch in seen_chars:
            raise ValueError(f"Duplicate char in remap table: {ch!r}")
        if proxy in seen_proxies:
            raise ValueError(f"Duplicate proxy_char in remap table: {proxy!r}")
        if gidx in seen_glyphs:
            raise ValueError(f"Duplicate glyph_index in remap table: {gidx}")
        if gidx == ELLIPSIS_GLYPH_INDEX:
            raise ValueError(f"Remap entry collides with reserved ellipsis slot {ELLIPSIS_GLYPH_INDEX}")
        seen_chars.add(ch)
        seen_proxies.add(proxy)
        seen_glyphs.add(gidx)

        expected_u = f"U+{ord(ch):04X}"
        expected_pu = f"U+{ord(proxy):04X}"
        if e["unicode"] != expected_u:
            raise ValueError(f"Unicode mismatch for {ch!r}: {e['unicode']} != {expected_u}")
        if e["proxy_unicode"] != expected_pu:
            raise ValueError(f"Proxy unicode mismatch for {proxy!r}: {e['proxy_unicode']} != {expected_pu}")
        actual_cp932_hex = proxy.encode("cp932").hex()
        if e["cp932_hex"].lower() != actual_cp932_hex:
            raise ValueError(
                f"cp932_hex mismatch for {ch!r} (proxy {proxy!r} {expected_pu}): "
                f"declared={e['cp932_hex']} actual={actual_cp932_hex}"
            )


def build_ptbr_glyphs(
    sheet0_grid: list[list[int]],
    cmap: dict[int, int],
    cwdh: dict[int, tuple[int, int, int]],
) -> dict[str, tuple[list[list[int]], tuple[int, int, int]]]:
    """Composite all 30 missing PT-BR glyphs from native sheet-0 glyphs."""

    def get_native(ch: str) -> tuple[list[list[int]], tuple[int, int, int]]:
        gidx = cmap[ord(ch)]
        if gidx >= GLYPHS_PER_SHEET:
            raise ValueError(f"Expected {ch!r} on sheet 0, got glyph {gidx}")
        return read_cell(sheet0_grid, gidx), cwdh[gidx]

    # Native diacritic patches
    acute_cell, _ = get_native("´")
    acute_p = crop(acute_cell, bbox(acute_cell))
    grave_p = [list(reversed(row)) for row in acute_p]  # mirror of native acute

    circum_cell, _ = get_native("^")
    circum_p = crop(circum_cell, bbox(circum_cell))
    circum_p = scale_patch(circum_p, min(len(circum_p[0]), 22), min(len(circum_p), 12))

    tilde_cell, _ = get_native("~")
    tilde_p = crop(tilde_cell, bbox(tilde_cell))
    tilde_p = scale_patch(tilde_p, min(len(tilde_p[0]), 24), min(len(tilde_p), 10))

    umlaut_cell, _ = get_native("¨")
    umlaut_p = crop(umlaut_cell, bbox(umlaut_cell))

    comma_cell, _ = get_native(",")
    comma_p = crop(comma_cell, bbox(comma_cell))
    cedilla_p = scale_patch(comma_p, max(8, int(len(comma_p[0]) * 0.85)), max(10, int(len(comma_p) * 0.75)))

    diacritics = {
        "acute": scale_patch(acute_p, max(10, int(len(acute_p[0]) * 0.85)), max(10, int(len(acute_p) * 0.78))),
        "grave": scale_patch(grave_p, max(10, int(len(grave_p[0]) * 0.85)), max(10, int(len(grave_p) * 0.78))),
        "circum": circum_p,
        "tilde": tilde_p,
        "umlaut": scale_patch(umlaut_p, max(14, int(len(umlaut_p[0]) * 0.9)), max(7, int(len(umlaut_p) * 0.85))),
    }

    def compose_accented(base_ch: str, mark_name: str, is_upper: bool) -> tuple[list[list[int]], tuple[int, int, int]]:
        base_cell, base_w = get_native(base_ch)
        canvas = [list(r) for r in base_cell]
        if base_ch == "i":
            # Erase dot on lowercase 'i' (clear everything down to the last empty/faint row before stem)
            bx0, by0, bx1, by1 = bbox(canvas)
            gap_y = by0 + 10
            for y in range(by0 + 2, min(by1, by0 + 22)):
                if max(canvas[y]) < 60:
                    gap_y = y
            for y in range(0, gap_y + 1):
                canvas[y] = [0] * CELL_W

        bx0, by0, bx1, by1 = bbox(canvas)
        mark = diacritics[mark_name]
        mh, mw = len(mark), len(mark[0])

        if is_upper:
            # Make compact room at top if uppercase starts high (y ~ 6)
            needed_top = mh + 2
            if by0 < needed_top:
                # Gently compress uppercase height slightly from baseline (y=50) to keep baseline aligned
                cropped_base = crop(canvas, (bx0, by0, bx1, by1))
                new_h = max(24, by1 - needed_top + 1)
                shrunk = scale_patch(cropped_base, bx1 - bx0 + 1, new_h)
                canvas = [[0] * CELL_W for _ in range(CELL_H)]
                blit_max(canvas, shrunk, bx0, by1 - new_h + 1)
                bx0, by0, bx1, by1 = bbox(canvas)
            oy = max(0, by0 - mh - 2)
        else:
            oy = max(0, by0 - mh - 3)

        cx = (bx0 + bx1) // 2
        ox = max(0, min(CELL_W - mw, cx - mw // 2))
        blit_max(canvas, mark, ox, oy)
        return canvas, base_w

    def compose_cedilla(base_ch: str) -> tuple[list[list[int]], tuple[int, int, int]]:
        base_cell, base_w = get_native(base_ch)
        canvas = [list(r) for r in base_cell]
        bx0, by0, bx1, by1 = bbox(canvas)
        cx = (bx0 + bx1) // 2
        ch_h, ch_w = len(cedilla_p), len(cedilla_p[0])
        ox = max(0, min(CELL_W - ch_w, cx - ch_w // 2))
        oy = min(CELL_H - ch_h, max(0, by1 - 2))
        blit_max(canvas, cedilla_p, ox, oy)
        return canvas, base_w

    def compose_ordinal(base_ch: str) -> tuple[list[list[int]], tuple[int, int, int]]:
        base_cell, _ = get_native(base_ch)
        b = bbox(base_cell)
        cropped = crop(base_cell, b)
        sw = max(14, int((b[2] - b[0] + 1) * 0.62))
        sh = max(14, int((b[3] - b[1] + 1) * 0.62))
        small = scale_patch(cropped, sw, sh)
        canvas = [[0] * CELL_W for _ in range(CELL_H)]
        ox = 3
        oy = 8
        blit_max(canvas, small, ox, oy)
        # Underline bar under the superscript letter
        bar_y = oy + sh + 3
        for y in range(bar_y, min(CELL_H, bar_y + 3)):
            for x in range(ox, min(CELL_W, ox + sw)):
                canvas[y][x] = 235
        return canvas, (1, sw + 4, sw + 6)

    def compose_dash(kind: str) -> tuple[list[list[int]], tuple[int, int, int]]:
        if kind == "em":
            # Native U+2015 '―' is already a clean horizontal bar
            return get_native("―")
        # En-dash: ~65% width of native '―'
        bar_cell, (left, gw, cw) = get_native("―")
        b = bbox(bar_cell)
        cropped = crop(bar_cell, b)
        nw = max(18, int((b[2] - b[0] + 1) * 0.65))
        scaled = scale_patch(cropped, nw, b[3] - b[1] + 1)
        canvas = [[0] * CELL_W for _ in range(CELL_H)]
        blit_max(canvas, scaled, 3, b[1])
        return canvas, (2, nw + 4, nw + 8)

    specs: list[tuple[str, str, str, bool]] = [
        ("á", "a", "acute", False),
        ("à", "a", "grave", False),
        ("â", "a", "circum", False),
        ("ã", "a", "tilde", False),
        ("é", "e", "acute", False),
        ("ê", "e", "circum", False),
        ("í", "i", "acute", False),
        ("ó", "o", "acute", False),
        ("ô", "o", "circum", False),
        ("õ", "o", "tilde", False),
        ("ú", "u", "acute", False),
        ("ü", "u", "umlaut", False),
        ("Á", "A", "acute", True),
        ("À", "A", "grave", True),
        ("Â", "A", "circum", True),
        ("Ã", "A", "tilde", True),
        ("É", "E", "acute", True),
        ("Ê", "E", "circum", True),
        ("Í", "I", "acute", True),
        ("Ó", "O", "acute", True),
        ("Ô", "O", "circum", True),
        ("Õ", "O", "tilde", True),
        ("Ú", "U", "acute", True),
        ("Ü", "U", "umlaut", True),
    ]

    result: dict[str, tuple[list[list[int]], tuple[int, int, int]]] = {}
    for ch, base, mark, is_up in specs:
        result[ch] = compose_accented(base, mark, is_up)
    result["ç"] = compose_cedilla("c")
    result["Ç"] = compose_cedilla("C")
    result["—"] = compose_dash("em")
    result["–"] = compose_dash("en")
    result["º"] = compose_ordinal("o")
    result["ª"] = compose_ordinal("a")
    return result


def patch_bffnt_bytes(raw: bytes, remap_entries: list[dict[str, Any]]) -> bytes:
    """Apply PT-BR glyph injection, CWDH extension, and CMAP dual-mapping to main.bffnt."""
    info = parse_bffnt(raw)
    tglp_hdr = info.finf["tglp_body_off"] - 8
    tglp_end = tglp_hdr + info.tglp["size"]
    bntx_start = info.tglp["sheet_data_off"]
    bntx = bytearray(raw[bntx_start:tglp_end])

    brtd_off = bntx.find(b"BRTD")
    tex_base = brtd_off + 0x10

    # Decode sheet 0 (source native glyphs, read-only) and sheet 24 (destination free slots 7111..7141)
    sheet0_grid = decode_sheet(bytes(bntx[tex_base : tex_base + SHEET_BYTES]))
    sheet24_off = tex_base + 24 * SHEET_BYTES
    sheet24_grid = decode_sheet(bytes(bntx[sheet24_off : sheet24_off + SHEET_BYTES]))

    new_glyphs = build_ptbr_glyphs(sheet0_grid, info.cmap, info.cwdh)
    new_cwdh_entries: dict[int, tuple[int, int, int]] = {}
    for entry in remap_entries:
        ch = entry["char"]
        gidx = entry["glyph_index"]
        sheet_idx = gidx // GLYPHS_PER_SHEET
        if sheet_idx != 24:
            raise ValueError(f"Expected sheet 24 for glyph {gidx}, got sheet {sheet_idx}")
        cell, width_tuple = new_glyphs[ch]
        write_cell(sheet24_grid, gidx % GLYPHS_PER_SHEET, cell)
        new_cwdh_entries[gidx] = width_tuple

    # Compose baseline-aligned compact ellipsis '…' (U+2026) from native '.' on sheet 0 -> slot 7141
    period_gidx = info.cmap[ord(".")]
    if period_gidx >= GLYPHS_PER_SHEET:
        raise ValueError(f"Expected '.' on sheet 0, got glyph {period_gidx}")
    period_cell = read_cell(sheet0_grid, period_gidx)
    ellipsis_cell, ellipsis_cwdh = compose_ellipsis_from_period(period_cell, info.cwdh[period_gidx])
    if ELLIPSIS_GLYPH_INDEX // GLYPHS_PER_SHEET != 24:
        raise ValueError(f"Expected ellipsis slot {ELLIPSIS_GLYPH_INDEX} on sheet 24")
    write_cell(sheet24_grid, ELLIPSIS_GLYPH_INDEX % GLYPHS_PER_SHEET, ellipsis_cell)
    new_cwdh_entries[ELLIPSIS_GLYPH_INDEX] = ellipsis_cwdh

    # Re-encode sheet 24 in-place (exact same byte length! sheet 0 is never re-encoded)
    bntx[sheet24_off : sheet24_off + SHEET_BYTES] = encode_sheet(sheet24_grid)

    # Rebuild prefix up to end of TGLP (unchanged size)
    prefix = bytearray(raw[:tglp_end])
    prefix[bntx_start:tglp_end] = bntx

    # Rebuild CWDH (single block extended from 0..7110 to 0..7141)
    cwdh_hdr = info.finf["cwdh_body_off"] - 8
    old_start, old_end, old_next = struct.unpack_from("<HHI", raw, cwdh_hdr + 8)
    if old_next != 0:
        raise ValueError("Expected single CWDH block")
    new_end = max(old_end, max(new_cwdh_entries.keys()))
    cwdh_body = bytearray()
    cwdh_body += struct.pack("<HHI", old_start, new_end, 0)
    for idx in range(old_start, new_end + 1):
        left, gw, cw = new_cwdh_entries[idx] if idx in new_cwdh_entries else info.cwdh[idx]
        cwdh_body += struct.pack("<bBB", left, gw, cw)
    # Pad CWDH block to 4-byte alignment
    while (8 + len(cwdh_body)) % 4 != 0:
        cwdh_body += b"\x00"
    new_cwdh_block = b"CWDH" + struct.pack("<I", 8 + len(cwdh_body)) + cwdh_body

    # Calculate delta for all CMAP offsets
    old_cmap_hdr = info.finf["cmap_body_off"] - 8
    new_cmap_hdr = len(prefix) + len(new_cwdh_block)
    delta = new_cmap_hdr - old_cmap_hdr

    # Copy CMAP chain and shift every non-zero next_off by delta
    cmap_region = bytearray(raw[old_cmap_hdr:])
    proxy_map = {ord(e["proxy_char"]): e["glyph_index"] for e in remap_entries}
    unicode_map = {ord(e["char"]): e["glyph_index"] for e in remap_entries}
    unicode_map[ELLIPSIS_CODEPOINT] = ELLIPSIS_GLYPH_INDEX

    cur_rel = 0
    last_scan_rel = None
    while True:
        if cmap_region[cur_rel : cur_rel + 4] != b"CMAP":
            raise ValueError(f"Expected CMAP at rel {cur_rel:#x}")
        c_begin, c_end, method, pad, next_abs = struct.unpack_from("<IIHHI", cmap_region, cur_rel + 8)
        # Update Cyrillic method=1 block in-place to remap U+0410..U+042D -> new glyph indices
        if method == 1 and c_begin <= 0x0410 and c_end >= 0x042D:
            for cp, gidx in proxy_map.items():
                slot_off = cur_rel + 24 + (cp - c_begin) * 2
                struct.pack_into("<H", cmap_region, slot_off, gidx)
        # Guard against any earlier CMAP block shadowing U+2026 ('…')
        if method == 1 and c_begin <= ELLIPSIS_CODEPOINT <= c_end:
            slot_off = cur_rel + 24 + (ELLIPSIS_CODEPOINT - c_begin) * 2
            struct.pack_into("<H", cmap_region, slot_off, ELLIPSIS_GLYPH_INDEX)
        elif method == 0 and c_begin <= ELLIPSIS_CODEPOINT <= c_end:
            raise ValueError(f"Unexpected CMAP method=0 block covering U+{ELLIPSIS_CODEPOINT:04X}")
        if method == 2 and next_abs == 0:
            last_scan_rel = cur_rel
        if next_abs == 0:
            break
        struct.pack_into("<I", cmap_region, cur_rel + 20, next_abs + delta)
        cur_rel = (next_abs - 8) - old_cmap_hdr

    if last_scan_rel is None:
        raise ValueError("Could not locate terminal CMAP method=2 Scan block")

    # Rebuild terminal CMAP method=2 Scan block with the 30 real Unicode PT-BR codepoints merged & sorted
    scan_count = struct.unpack_from("<I", cmap_region, last_scan_rel + 24)[0]
    scan_entries: dict[int, int] = {}
    pos = last_scan_rel + 28
    for _ in range(scan_count):
        cp, gidx, _gpad = struct.unpack_from("<IHH", cmap_region, pos)
        scan_entries[cp] = gidx
        pos += 8
    scan_entries.update(unicode_map)
    sorted_items = sorted(scan_entries.items())

    new_scan_body = bytearray()
    new_scan_body += struct.pack("<IIHHI", 0x0000, 0xFFFF, 2, 0, 0)
    new_scan_body += struct.pack("<I", len(sorted_items))
    for cp, gidx in sorted_items:
        new_scan_body += struct.pack("<IHH", cp, gidx, 0)
    new_scan_block = b"CMAP" + struct.pack("<I", 8 + len(new_scan_body)) + new_scan_body
    cmap_region = cmap_region[:last_scan_rel] + new_scan_block

    out = prefix + new_cwdh_block + cmap_region
    # Patch FFNT file_size (offset 0x0C) and FINF.cmap_body_off (FINF+0x1C = 0x30)
    struct.pack_into("<I", out, 0x0C, len(out))
    struct.pack_into("<I", out, 0x30, new_cmap_hdr + 8)
    return bytes(out)


def repack_font_bea(orig_bea_path: Path, patched_bffnt: bytes) -> bytes:
    """Repack Archive/font.nxonnx32.bea with Zstd window_log=21 (Window Descriptor 0x58)."""
    orig = bytearray(orig_bea_path.read_bytes())
    asset_count, asset_array_off, _ = struct.unpack_from("<QQQ", orig, 0x20)
    if asset_count != 1:
        raise ValueError(f"Expected 1 asset in font BEA, got {asset_count}")
    asst_off = struct.unpack_from("<Q", orig, asset_array_off)[0]
    _comp_flag, _align, old_comp_size = struct.unpack_from("<HHI", orig, asst_off + 0x10)
    _old_uncomp_size, data_off, _name_off = struct.unpack_from("<QQQ", orig, asst_off + 0x18)

    cparams = zstd.ZstdCompressionParameters.from_level(BEA_ZSTD_LEVEL, window_log=BEA_ZSTD_WINDOW_LOG)
    cctx = zstd.ZstdCompressor(compression_params=cparams)
    comp_data = cctx.compress(patched_bffnt)

    # Update ASST compressed_size and uncompressed_size
    struct.pack_into("<I", orig, asst_off + 0x14, len(comp_data))
    struct.pack_into("<Q", orig, asst_off + 0x18, len(patched_bffnt))
    trailing = bytes(orig[data_off + old_comp_size :])
    repacked = bytes(orig[:data_off]) + comp_data + trailing
    return repacked


def preview_glyph(
    grid: list[list[int]],
    gidx: int,
    label: str,
    cwdh: tuple[int, int, int] | None = None,
    step_y: int = 2,
    step_x: int = 2,
) -> None:
    cell = read_cell(grid, gidx % GLYPHS_PER_SHEET)
    b = bbox(cell)
    cwdh_str = f", cwdh={cwdh}" if cwdh is not None else ""
    print(f"--- Preview {label} (glyph {gidx}{cwdh_str}, bbox={b}) ---")
    for y in range(0, CELL_H, step_y):
        line = "".join(
            "#" if cell[y][x] > 120 else ("." if cell[y][x] > 30 else " ")
            for x in range(0, min(CELL_W, 48), step_x)
        )
        if line.strip():
            print(f"  {y:02d}: {line}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Patch font/main.bffnt with 30 PT-BR glyphs, baseline ellipsis '…', and dual CMAP."
    )
    parser.add_argument(
        "--input-bea",
        type=Path,
        default=Path("work/dump/romfs/Archive/font.nxonnx32.bea"),
        help="Path to original font.nxonnx32.bea",
    )
    parser.add_argument(
        "--remap-json",
        type=Path,
        default=Path("tools/font/cp932_remap.json"),
        help="Path to deterministic PT-BR -> CP932 proxy mapping JSON",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("work/build"),
        help="Output directory (writes font/main.bffnt and romfs/Archive/font.nxonnx32.bea)",
    )
    parser.add_argument("--preview", action="store_true", help="Print ASCII previews of sample composited glyphs")
    args = parser.parse_args()

    remap_data = json.loads(args.remap_json.read_text(encoding="utf-8"))
    entries = remap_data["entries"]
    validate_remap_entries(entries)

    orig_bffnt = extract_bffnt_from_bea(args.input_bea)
    patched_bffnt = patch_bffnt_bytes(orig_bffnt, entries)
    repacked_bea = repack_font_bea(args.input_bea, patched_bffnt)

    out_bffnt = args.out_dir / "font" / "main.bffnt"
    out_bea = args.out_dir / "romfs" / "Archive" / "font.nxonnx32.bea"
    out_bffnt.parent.mkdir(parents=True, exist_ok=True)
    out_bea.parent.mkdir(parents=True, exist_ok=True)
    out_bffnt.write_bytes(patched_bffnt)
    out_bea.write_bytes(repacked_bea)

    # Self-verify Zstd Window Descriptor (0x58 = 2 MiB window_log=21)
    zpos = repacked_bea.find(b"\x28\xb5\x2f\xfd")
    if zpos < 0 or repacked_bea[zpos + 5] != 0x58:
        actual_wd = f"0x{repacked_bea[zpos + 5]:02x}" if zpos >= 0 else "missing"
        raise RuntimeError(f"Expected Zstd Window Descriptor 0x58 (window_log=21), got {actual_wd}")

    # Self-verify by re-reading repacked BEA and parsing patched BFFNT
    verify_bffnt = extract_bffnt_from_bea(out_bea)
    if verify_bffnt != patched_bffnt:
        raise RuntimeError("BEA roundtrip decompression mismatch!")
    info = parse_bffnt(verify_bffnt)

    missing = [ch for ch in PTBR_CHECK_CHARS if ord(ch) not in info.cmap]
    if missing:
        raise RuntimeError(f"Missing PT-BR chars after patch: {missing}")

    for e in entries:
        u_g = info.cmap[ord(e["char"])]
        p_g = info.cmap[ord(e["proxy_char"])]
        if u_g != e["glyph_index"] or p_g != e["glyph_index"]:
            raise RuntimeError(f"CMAP mismatch for {e['char']}: unicode->{u_g}, proxy->{p_g}, expected->{e['glyph_index']}")
        if e["glyph_index"] not in info.cwdh:
            raise RuntimeError(f"Missing CWDH for glyph {e['glyph_index']}")

    ell_g = info.cmap[ELLIPSIS_CODEPOINT]
    if ell_g != ELLIPSIS_GLYPH_INDEX:
        raise RuntimeError(f"CMAP mismatch for '…' (U+2026): got {ell_g}, expected {ELLIPSIS_GLYPH_INDEX}")
    if ELLIPSIS_GLYPH_INDEX not in info.cwdh:
        raise RuntimeError(f"Missing CWDH for ellipsis glyph {ELLIPSIS_GLYPH_INDEX}")
    ell_cwdh = info.cwdh[ELLIPSIS_GLYPH_INDEX]

    print(f"OK! Patched main.bffnt: {len(orig_bffnt):,} -> {len(patched_bffnt):,} bytes ({out_bffnt})")
    print(f"OK! Repacked font.nxonnx32.bea: {args.input_bea.stat().st_size:,} -> {len(repacked_bea):,} bytes ({out_bea}, Zstd WD=0x58)")
    print(
        f"Verified: CWDH={len(info.cwdh)} glyphs, CMAP={len(info.cmap)} codepoints, "
        f"PT-BR coverage=35/35, dual proxy=30/30, ellipsis U+2026->glyph {ell_g} cwdh={ell_cwdh}"
    )

    if args.preview:
        tglp_hdr = info.finf["tglp_body_off"] - 8
        bntx = verify_bffnt[info.tglp["sheet_data_off"] : tglp_hdr + info.tglp["size"]]
        tex_base = bntx.find(b"BRTD") + 0x10
        s0 = decode_sheet(bntx[tex_base : tex_base + SHEET_BYTES])
        s24 = decode_sheet(bntx[tex_base + 24 * SHEET_BYTES : tex_base + 25 * SHEET_BYTES])
        preview_glyph(s0, info.cmap[ord(".")], "'.' (nativo sheet 0)", info.cwdh[info.cmap[ord(".")]], step_y=1, step_x=1)
        preview_glyph(s24, ELLIPSIS_GLYPH_INDEX, "'…' (novo baseline sheet 24)", ell_cwdh, step_y=1, step_x=1)
        for ch in ("á", "ã", "í", "ç", "É", "º"):
            g = info.cmap[ord(ch)]
            preview_glyph(s24, g, ch, info.cwdh[g])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
