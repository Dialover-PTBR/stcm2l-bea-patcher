"""Pure-Python text renderer & RGBA compositor for UI texture localization (M4.5 / T-0127).

Loads anti-aliased glyphs directly from the game's own `main.bffnt` (only decoding the
texture sheets actually referenced — sheets 0 and 24 cover all ASCII + PT-BR Latin-1
characters), matching the authentic *Diabolik Lovers* serif aesthetic with zero
external dependencies (stdlib only).

Also provides a built-in synthetic 5x7 bitmap font (`FallbackBitmapFont`) so unit
tests in `tests/tools/test_textures.py` never depend on any copyrighted game file.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Protocol

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

RGBA = tuple[int, int, int, int]
Box = tuple[int, int, int, int]  # (x0, y0, x1, y1) half-open


class GlyphFont(Protocol):
    cell_height: int

    def get_glyph(self, ch: str) -> tuple[list[list[int]], int, int, int]:
        """Return `(alpha_grid_h_by_w, left, glyph_width, char_width)`."""
        ...


class BffntFont:
    """Lazy glyph reader over a Nintendo Switch `main.bffnt` binary."""

    def __init__(self, bffnt_bytes: bytes) -> None:
        from tools.font.inspect_bffnt import parse_bffnt
        from tools.font.patch_bffnt import (
            GLYPHS_PER_SHEET,
            SHEET_BYTES,
            decode_sheet,
            read_cell,
        )

        self._data = bffnt_bytes
        self._info = parse_bffnt(bffnt_bytes)
        self._decode_sheet = decode_sheet
        self._read_cell = read_cell
        self._glyphs_per_sheet = GLYPHS_PER_SHEET
        self._sheet_bytes = SHEET_BYTES
        sheet_data_off = int(self._info.tglp["sheet_data_off"])
        # Switch BFFNT embeds a BNTX container at sheet_data_off; BRTD pixel data
        # begins at BRTD + 0x10 (0x1000 bytes after the BNTX header).
        if bffnt_bytes[sheet_data_off : sheet_data_off + 4] == b"BNTX":
            brtd = bffnt_bytes.find(b"BRTD", sheet_data_off)
            self._sheet_data_off = (brtd + 0x10) if brtd != -1 else (sheet_data_off + 0x1000)
        else:
            self._sheet_data_off = sheet_data_off
        self._sheets_cache: dict[int, list[list[int]]] = {}
        self.cell_height = int(self._info.tglp["cell_height"])

    @classmethod
    def from_path(cls, path: Path) -> "BffntFont":
        return cls(path.read_bytes())

    def _get_sheet(self, sheet_idx: int) -> list[list[int]]:
        cached = self._sheets_cache.get(sheet_idx)
        if cached is not None:
            return cached
        start = self._sheet_data_off + sheet_idx * self._sheet_bytes
        raw = self._data[start : start + self._sheet_bytes]
        grid = self._decode_sheet(raw)
        self._sheets_cache[sheet_idx] = grid
        return grid

    def get_glyph(self, ch: str) -> tuple[list[list[int]], int, int, int]:
        cp = ord(ch)
        gi = self._info.cmap.get(cp)
        if gi is None:
            # Fallback to space if missing
            if ch != " ":
                return self.get_glyph(" ")
            return [[0] * 12 for _ in range(self.cell_height)], 0, 12, 16
        sheet_idx = gi // self._glyphs_per_sheet
        in_sheet = gi % self._glyphs_per_sheet
        cell = self._read_cell(self._get_sheet(sheet_idx), in_sheet)
        cwdh = self._info.cwdh.get(gi, (0, 24, 28))
        left, gw, cw = int(cwdh[0]), int(cwdh[1]), int(cwdh[2])
        if ch == " ":
            return [[0] * max(1, cw) for _ in range(self.cell_height)], 0, max(1, cw), max(12, cw)
        return cell, left, gw, cw


# Minimal 5x7 fallback font for 100% synthetic tests (no game font file needed)
_FALLBACK_5X7: dict[str, list[int]] = {
    " ": [0, 0, 0, 0, 0, 0, 0],
    "-": [0, 0, 0, 31, 0, 0, 0],
    ".": [0, 0, 0, 0, 0, 12, 12],
    ":": [0, 12, 12, 0, 12, 12, 0],
    "/": [1, 2, 4, 8, 16, 0, 0],
    "?": [14, 17, 1, 2, 4, 0, 4],
    "!": [4, 4, 4, 4, 4, 0, 4],
    "0": [14, 17, 19, 21, 25, 17, 14],
    "1": [4, 12, 4, 4, 4, 4, 14],
    "2": [14, 17, 1, 6, 8, 16, 31],
    "3": [31, 2, 4, 2, 1, 17, 14],
    "4": [2, 6, 10, 18, 31, 2, 2],
    "5": [31, 16, 30, 1, 1, 17, 14],
    "6": [6, 8, 16, 30, 17, 17, 14],
    "7": [31, 1, 2, 4, 8, 8, 8],
    "8": [14, 17, 17, 14, 17, 17, 14],
    "9": [14, 17, 17, 15, 1, 2, 12],
    "A": [14, 17, 17, 31, 17, 17, 17],
    "B": [30, 17, 17, 30, 17, 17, 30],
    "C": [14, 17, 16, 16, 16, 17, 14],
    "D": [28, 18, 17, 17, 17, 18, 28],
    "E": [31, 16, 16, 30, 16, 16, 31],
    "F": [31, 16, 16, 30, 16, 16, 16],
    "G": [14, 17, 16, 23, 17, 17, 15],
    "H": [17, 17, 17, 31, 17, 17, 17],
    "I": [14, 4, 4, 4, 4, 4, 14],
    "J": [7, 2, 2, 2, 2, 18, 12],
    "K": [17, 18, 20, 24, 20, 18, 17],
    "L": [16, 16, 16, 16, 16, 16, 31],
    "M": [17, 27, 21, 21, 17, 17, 17],
    "N": [17, 25, 21, 19, 17, 17, 17],
    "O": [14, 17, 17, 17, 17, 17, 14],
    "P": [30, 17, 17, 30, 16, 16, 16],
    "Q": [14, 17, 17, 17, 21, 18, 13],
    "R": [30, 17, 17, 30, 20, 18, 17],
    "S": [15, 16, 16, 14, 1, 1, 30],
    "T": [31, 4, 4, 4, 4, 4, 4],
    "U": [17, 17, 17, 17, 17, 17, 14],
    "V": [17, 17, 17, 17, 17, 10, 4],
    "W": [17, 17, 17, 21, 21, 27, 17],
    "X": [17, 17, 10, 4, 10, 17, 17],
    "Y": [17, 17, 10, 4, 4, 4, 4],
    "Z": [31, 1, 2, 4, 8, 16, 31],
}

_ACCENT_FOLD = {
    "Á": "A", "À": "A", "Â": "A", "Ã": "A", "É": "E", "Ê": "E", "Í": "I",
    "Ó": "O", "Ô": "O", "Õ": "O", "Ú": "U", "Ü": "U", "Ç": "C",
}


class FallbackBitmapFont:
    """Self-contained bitmap font for synthetic unit tests (no external assets)."""

    cell_height = 14

    def get_glyph(self, ch: str) -> tuple[list[list[int]], int, int, int]:
        key = ch.upper()
        key = _ACCENT_FOLD.get(key, key)
        rows = _FALLBACK_5X7.get(key, _FALLBACK_5X7[" "])
        grid = [[0] * 10 for _ in range(self.cell_height)]
        for ry, bits in enumerate(rows):
            for rx in range(5):
                if bits & (1 << (4 - rx)):
                    for sy in range(2):
                        for sx in range(2):
                            grid[ry * 2 + sy][rx * 2 + sx] = 255
        return grid, 0, 10, 12


class AtlasFont:
    """Deterministic bitmap font backed by a pre-rasterized SIL OFL PNG+JSON atlas."""

    def __init__(self, atlas_png: Path, atlas_json: Path) -> None:
        import json as _json
        from tools.textures.png_io import decode_png_rgba

        meta = _json.loads(atlas_json.read_text(encoding="utf-8-sig"))
        self.font_name: str = meta.get("font_name", "AtlasFont")
        self.cell_width: int = int(meta["cell_width"])
        self.cell_height: int = int(meta["cell_height"])
        self._glyphs_meta: dict[str, dict[str, int]] = meta["glyphs"]
        self._aw, self._ah, self._rgba = decode_png_rgba(atlas_png.read_bytes())
        self._cache: dict[str, tuple[list[list[int]], int, int, int]] = {}

    @classmethod
    def manufacturing_consent(cls) -> "AtlasFont":
        fdir = Path(__file__).resolve().parent / "fonts"
        return cls(
            fdir / "manufacturing_consent_atlas.png",
            fdir / "manufacturing_consent_atlas.json",
        )

    def get_glyph(self, ch: str) -> tuple[list[list[int]], int, int, int]:
        cached = self._cache.get(ch)
        if cached is not None:
            return cached
        info = self._glyphs_meta.get(ch)
        if info is None:
            info = self._glyphs_meta.get(ch.upper()) or self._glyphs_meta.get(" ")
        if info is None or int(info.get("width", 0)) == 0:
            adv = int(info.get("advance", self.cell_height // 3)) if info else self.cell_height // 3
            res = ([[0] for _ in range(self.cell_height)], 0, 1, adv)
            self._cache[ch] = res
            return res

        col = int(info["col"])
        row = int(info["row"])
        x0 = int(info.get("x0", 0))
        gw = int(info["width"])
        left = int(info.get("left", 0))
        adv = int(info.get("advance", gw + 2))
        ox = col * self.cell_width + x0
        oy = row * self.cell_height

        grid: list[list[int]] = []
        aw = self._aw
        rgba = self._rgba
        for yy in range(self.cell_height):
            r_off = ((oy + yy) * aw + ox) * 4
            grid.append([rgba[r_off + xx * 4 + 3] for xx in range(gw)])
        res = (grid, left, gw, adv)
        self._cache[ch] = res
        return res


# ---------------------------------------------------------------------------
# Background editing helpers
# ---------------------------------------------------------------------------


def clear_transparent(rgba: bytearray, w: int, h: int, box: Box) -> None:
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    span = (x1 - x0) * 4
    if span <= 0:
        return
    zeros = bytes(span)
    for y in range(y0, y1):
        off = (y * w + x0) * 4
        rgba[off : off + span] = zeros


def fill_solid_rect(rgba: bytearray, w: int, h: int, box: Box, color: RGBA) -> None:
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    row = bytes(color) * (x1 - x0)
    if not row:
        return
    for y in range(y0, y1):
        off = (y * w + x0) * 4
        rgba[off : off + len(row)] = row


def inpaint_rect(
    rgba: bytearray,
    w: int,
    h: int,
    box: Box,
    mode: str = "vertical",
    pad: int = 1,
    blur_radius: int = 4,
) -> None:
    """Reconstruct a rectangular area smoothly from its surrounding border pixels.

    Uses a small tangential box average on the border samples to eliminate any
    1-pixel streaks when reconstructing watercolor/blood splatter backgrounds.
    """
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    bw = x1 - x0
    bh = y1 - y0
    if bw <= 0 or bh <= 0:
        return

    src = bytes(rgba)
    top_y = max(0, y0 - pad)
    bot_y = min(h - 1, y1 - 1 + pad)
    left_x = max(0, x0 - pad)
    right_x = min(w - 1, x1 - 1 + pad)

    def px_h(x: int, y: int) -> tuple[float, float, float, float]:
        if blur_radius <= 0:
            off = (y * w + x) * 4
            return float(src[off]), float(src[off + 1]), float(src[off + 2]), float(src[off + 3])
        rs = gs = bs = as_ = 0.0
        cnt = 0
        for dx in range(-blur_radius, blur_radius + 1):
            xx = max(0, min(w - 1, x + dx))
            off = (y * w + xx) * 4
            rs += src[off]
            gs += src[off + 1]
            bs += src[off + 2]
            as_ += src[off + 3]
            cnt += 1
        return rs / cnt, gs / cnt, bs / cnt, as_ / cnt

    def px_v(x: int, y: int) -> tuple[float, float, float, float]:
        if blur_radius <= 0:
            off = (y * w + x) * 4
            return float(src[off]), float(src[off + 1]), float(src[off + 2]), float(src[off + 3])
        rs = gs = bs = as_ = 0.0
        cnt = 0
        for dy in range(-blur_radius, blur_radius + 1):
            yy = max(0, min(h - 1, y + dy))
            off = (yy * w + x) * 4
            rs += src[off]
            gs += src[off + 1]
            bs += src[off + 2]
            as_ += src[off + 3]
            cnt += 1
        return rs / cnt, gs / cnt, bs / cnt, as_ / cnt

    top_row = [px_h(x, top_y) for x in range(x0, x1)]
    bot_row = [px_h(x, bot_y) for x in range(x0, x1)]
    left_col = [px_v(left_x, y) for y in range(y0, y1)]
    right_col = [px_v(right_x, y) for y in range(y0, y1)]

    for yi, y in enumerate(range(y0, y1)):
        tv = yi / max(1, bh - 1) if bh > 1 else 0.5
        cl = left_col[yi]
        cr = right_col[yi]
        for xi, x in enumerate(range(x0, x1)):
            th = xi / max(1, bw - 1) if bw > 1 else 0.5
            if mode == "horizontal":
                r = cl[0] * (1 - th) + cr[0] * th
                g = cl[1] * (1 - th) + cr[1] * th
                b = cl[2] * (1 - th) + cr[2] * th
                a = cl[3] * (1 - th) + cr[3] * th
            elif mode == "bilinear":
                ct = top_row[xi]
                cb = bot_row[xi]
                vr = ct[0] * (1 - tv) + cb[0] * tv
                vg = ct[1] * (1 - tv) + cb[1] * tv
                vb = ct[2] * (1 - tv) + cb[2] * tv
                va = ct[3] * (1 - tv) + cb[3] * tv
                hr = cl[0] * (1 - th) + cr[0] * th
                hg = cl[1] * (1 - th) + cr[1] * th
                hb = cl[2] * (1 - th) + cr[2] * th
                ha = cl[3] * (1 - th) + cr[3] * th
                dv = min(tv, 1 - tv)
                dh = min(th, 1 - th)
                wv = 1.0 / (dv + 0.05)
                wh = 1.0 / (dh + 0.05)
                wt = wv + wh
                r = (vr * wv + hr * wh) / wt
                g = (vg * wv + hg * wh) / wt
                b = (vb * wv + hb * wh) / wt
                a = (va * wv + ha * wh) / wt
            else:
                ct = top_row[xi]
                cb = bot_row[xi]
                r = ct[0] * (1 - tv) + cb[0] * tv
                g = ct[1] * (1 - tv) + cb[1] * tv
                b = ct[2] * (1 - tv) + cb[2] * tv
                a = ct[3] * (1 - tv) + cb[3] * tv
            off = (y * w + x) * 4
            rgba[off] = int(r)
            rgba[off + 1] = int(g)
            rgba[off + 2] = int(b)
            rgba[off + 3] = int(a)


# ---------------------------------------------------------------------------
# Alpha mask rasterization & styling
# ---------------------------------------------------------------------------


def _bilinear_sample(grid: list[list[int]], fx: float, fy: float) -> float:
    gh = len(grid)
    gw = len(grid[0]) if gh else 0
    if fx < -0.5 or fy < -0.5 or fx >= gw - 0.5 or fy >= gh - 0.5:
        return 0.0
    x0 = int(math.floor(fx))
    y0 = int(math.floor(fy))
    tx = fx - x0
    ty = fy - y0

    def g(x: int, y: int) -> int:
        if 0 <= x < gw and 0 <= y < gh:
            return grid[y][x]
        return 0

    top = g(x0, y0) * (1.0 - tx) + g(x0 + 1, y0) * tx
    bot = g(x0, y0 + 1) * (1.0 - tx) + g(x0 + 1, y0 + 1) * tx
    return top * (1.0 - ty) + bot * ty


def _dilate_alpha(mask: bytearray, mw: int, mh: int, radius: float) -> bytearray:
    """Fast circular morphological dilation for crisp anti-aliased text outlines."""
    if radius <= 0:
        return bytearray(mw * mh)
    ri = int(math.ceil(radius))
    offsets: list[tuple[int, int, float]] = []
    for dy in range(-ri, ri + 1):
        for dx in range(-ri, ri + 1):
            d = math.hypot(dx, dy)
            if d <= radius + 0.5:
                w = 1.0 if d <= radius - 0.25 else max(0.0, 1.0 - (d - (radius - 0.25)) / 0.75)
                if w > 0:
                    offsets.append((dx, dy, w))

    out = bytearray(mw * mh)
    for y in range(mh):
        row_off = y * mw
        for x in range(mw):
            src_a = mask[row_off + x]
            if src_a == 0:
                continue
            for dx, dy, weight in offsets:
                nx = x + dx
                ny = y + dy
                if 0 <= nx < mw and 0 <= ny < mh:
                    val = int(src_a * weight)
                    idx = ny * mw + nx
                    if val > out[idx]:
                        out[idx] = val
    return out


def _blend_pixel(rgba: bytearray, w: int, h: int, x: int, y: int, sr: int, sg: int, sb: int, sa: int) -> None:
    if sa <= 0 or x < 0 or y < 0 or x >= w or y >= h:
        return
    off = (y * w + x) * 4
    if sa >= 255:
        rgba[off] = sr
        rgba[off + 1] = sg
        rgba[off + 2] = sb
        rgba[off + 3] = 255
        return
    da = rgba[off + 3]
    if da == 0:
        rgba[off] = sr
        rgba[off + 1] = sg
        rgba[off + 2] = sb
        rgba[off + 3] = sa
        return
    fa = sa / 255.0
    fda = da / 255.0
    out_a = fa + fda * (1.0 - fa)
    if out_a <= 1e-6:
        return
    rgba[off] = int(round((sr * fa + rgba[off] * fda * (1.0 - fa)) / out_a))
    rgba[off + 1] = int(round((sg * fa + rgba[off + 1] * fda * (1.0 - fa)) / out_a))
    rgba[off + 2] = int(round((sb * fa + rgba[off + 2] * fda * (1.0 - fa)) / out_a))
    rgba[off + 3] = min(255, int(round(out_a * 255.0)))


def _rotate_mask(mask: bytearray, mw: int, mh: int, angle_deg: float) -> tuple[bytearray, int, int]:
    """Rotate a single-channel alpha mask clockwise by `angle_deg` degrees."""
    if abs(angle_deg) < 0.01:
        return mask, mw, mh
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    nw = max(1, int(math.ceil(abs(mw * cos_a) + abs(mh * sin_a))) + 2)
    nh = max(1, int(math.ceil(abs(mw * sin_a) + abs(mh * cos_a))) + 2)
    out = bytearray(nw * nh)
    cx_src = (mw - 1) * 0.5
    cy_src = (mh - 1) * 0.5
    cx_dst = (nw - 1) * 0.5
    cy_dst = (nh - 1) * 0.5
    for y in range(nh):
        dy = y - cy_dst
        for x in range(nw):
            dx = x - cx_dst
            sx = cx_src + dx * cos_a + dy * sin_a
            sy = cy_src - dx * sin_a + dy * cos_a
            if sx < 0 or sy < 0 or sx >= mw - 1 or sy >= mh - 1:
                continue
            ix = int(sx)
            iy = int(sy)
            tx = sx - ix
            ty = sy - iy
            p00 = mask[iy * mw + ix]
            p10 = mask[iy * mw + ix + 1]
            p01 = mask[(iy + 1) * mw + ix]
            p11 = mask[(iy + 1) * mw + ix + 1]
            v = (p00 * (1 - tx) + p10 * tx) * (1 - ty) + (p01 * (1 - tx) + p11 * tx) * ty
            out[y * nw + x] = min(255, int(round(v)))
    return out, nw, nh


def _tight_bbox_of_mask(mask: bytearray, mw: int, mh: int, thresh: int = 8) -> tuple[int, int, int, int] | None:
    min_x, min_y = mw, mh
    max_x, max_y = -1, -1
    for y in range(mh):
        row = y * mw
        for x in range(mw):
            if mask[row + x] >= thresh:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
    if max_x < min_x:
        return None
    return (min_x, min_y, max_x + 1, max_y + 1)


def render_line_masks(
    font: GlyphFont,
    text: str,
    target_height: float,
    letter_spacing: float = 0.0,
    first_char_scale: float = 1.0,
) -> tuple[bytearray, bytearray, int, int]:
    """Render a single line of text into `(all_mask, first_char_mask, width, height)`.

    `first_char_mask` isolates the first non-space glyph so callers can tint it
    with a distinct accent color (matching HDB's crimson initial capitals).
    """
    if not text:
        return bytearray(1), bytearray(1), 1, 1

    scale = target_height / max(1.0, float(font.cell_height))
    glyphs: list[tuple[list[list[int]], float, float, float, bool]] = []
    total_w = 0.0
    first_seen = False
    for ch in text:
        cell, left, _gw, cw = font.get_glyph(ch)
        is_first = (not first_seen) and (ch != " ")
        if is_first:
            first_seen = True
        gscale = scale * first_char_scale if is_first else scale
        adv = max(4.0, (cw * gscale) + letter_spacing)
        glyphs.append((cell, gscale, left * gscale, adv, is_first))
        total_w += adv

    pad = max(2, int(math.ceil(target_height * 0.2)))
    mw = max(1, int(math.ceil(total_w)) + pad * 2)
    mh = max(1, int(math.ceil(target_height * max(1.0, first_char_scale))) + pad * 2)
    all_mask = bytearray(mw * mh)
    first_mask = bytearray(mw * mh)

    cursor_x = float(pad)
    base_y_bottom = pad + target_height * max(1.0, first_char_scale)
    for cell, gscale, left_px, adv, is_first in glyphs:
        ch_src = len(cell)
        cw_src = len(cell[0]) if ch_src else 0
        draw_h = ch_src * gscale
        draw_w = cw_src * gscale
        y_top = base_y_bottom - draw_h
        x_left = cursor_x + left_px

        y0 = max(0, int(math.floor(y_top)))
        y1 = min(mh, int(math.ceil(y_top + draw_h)))
        x0 = max(0, int(math.floor(x_left)))
        x1 = min(mw, int(math.ceil(x_left + draw_w)))
        inv_s = 1.0 / max(1e-6, gscale)
        for y in range(y0, y1):
            sy = (y - y_top) * inv_s
            row = y * mw
            for x in range(x0, x1):
                sx = (x - x_left) * inv_s
                a = int(round(_bilinear_sample(cell, sx, sy)))
                if a > 0:
                    idx = row + x
                    if a > all_mask[idx]:
                        all_mask[idx] = a
                    if is_first and a > first_mask[idx]:
                        first_mask[idx] = a
        cursor_x += adv

    # Crop tightly with 1px safety border
    tb = _tight_bbox_of_mask(all_mask, mw, mh, thresh=4)
    if tb is None:
        return bytearray(1), bytearray(1), 1, 1
    bx0, by0, bx1, by1 = max(0, tb[0] - 1), max(0, tb[1] - 1), min(mw, tb[2] + 1), min(mh, tb[3] + 1)
    cw_out = bx1 - bx0
    ch_out = by1 - by0
    c_all = bytearray(cw_out * ch_out)
    c_first = bytearray(cw_out * ch_out)
    for y in range(ch_out):
        src_off = (by0 + y) * mw + bx0
        dst_off = y * cw_out
        c_all[dst_off : dst_off + cw_out] = all_mask[src_off : src_off + cw_out]
        c_first[dst_off : dst_off + cw_out] = first_mask[src_off : src_off + cw_out]
    return c_all, c_first, cw_out, ch_out


def draw_styled_text(
    rgba: bytearray,
    w: int,
    h: int,
    font: GlyphFont,
    text: str,
    x: float,
    y: float,
    height: float,
    fill: RGBA = (255, 255, 255, 255),
    fill_bottom: RGBA | None = None,
    first_char_fill: RGBA | None = None,
    first_char_scale: float = 1.0,
    outline_color: RGBA | None = None,
    outline_px: float = 0.0,
    shadow_color: RGBA | None = None,
    shadow_dx: int = 0,
    shadow_dy: int = 0,
    align: str = "center",
    valign: str = "center",
    max_width: float | None = None,
    letter_spacing: float = 0.0,
    angle_deg: float = 0.0,
) -> tuple[int, int]:
    """Draw styled single-line text onto `rgba` (`w x h`). Returns rendered `(tw, th)`."""
    eff_h = float(height)
    eff_ls = float(letter_spacing)
    all_m, first_m, mw, mh = render_line_masks(font, text, eff_h, eff_ls, first_char_scale)

    # Auto-shrink proportionally if text exceeds max_width (accounting for outline margin)
    if max_width is not None:
        avail = max(8.0, max_width - outline_px * 2.0)
        if mw > avail:
            ratio = avail / mw
            eff_h = max(8.0, eff_h * ratio)
            eff_ls *= ratio
            all_m, first_m, mw, mh = render_line_masks(font, text, eff_h, eff_ls, first_char_scale)

    # Pad mask canvas so outline/shadow never clips
    opad = int(math.ceil(outline_px)) + 2
    pmw = mw + opad * 2
    pmh = mh + opad * 2
    padded_all = bytearray(pmw * pmh)
    padded_first = bytearray(pmw * pmh)
    for ry in range(mh):
        src = ry * mw
        dst = (ry + opad) * pmw + opad
        padded_all[dst : dst + mw] = all_m[src : src + mw]
        padded_first[dst : dst + mw] = first_m[src : src + mw]

    if abs(angle_deg) >= 0.01:
        orig_w, orig_h = pmw, pmh
        padded_all, pmw, pmh = _rotate_mask(padded_all, orig_w, orig_h, angle_deg)
        padded_first, _, _ = _rotate_mask(padded_first, orig_w, orig_h, angle_deg)

    # Compute top-left anchor on destination canvas
    if align == "center":
        ox = int(round(x - pmw * 0.5))
    elif align == "right":
        ox = int(round(x - pmw))
    else:
        ox = int(round(x - opad))

    if valign == "center":
        oy = int(round(y - pmh * 0.5))
    elif valign == "bottom":
        oy = int(round(y - pmh))
    else:
        oy = int(round(y - opad))

    # 1. Drop shadow
    if shadow_color is not None and shadow_color[3] > 0:
        sr, sg, sb, sa_base = shadow_color
        sh_src = _dilate_alpha(padded_all, pmw, pmh, outline_px * 0.85) if outline_px > 0 else padded_all
        for ry in range(pmh):
            row = ry * pmw
            for rx in range(pmw):
                a = sh_src[row + rx]
                if a > 0:
                    _blend_pixel(rgba, w, h, ox + rx + shadow_dx, oy + ry + shadow_dy, sr, sg, sb, (a * sa_base) // 255)

    # 2. Outline
    if outline_color is not None and outline_px > 0 and outline_color[3] > 0:
        or_, og, ob, oa_base = outline_color
        dil = _dilate_alpha(padded_all, pmw, pmh, outline_px)
        for ry in range(pmh):
            row = ry * pmw
            for rx in range(pmw):
                a = dil[row + rx]
                if a > 0:
                    _blend_pixel(rgba, w, h, ox + rx, oy + ry, or_, og, ob, (a * oa_base) // 255)

    # 3. Fill (with optional vertical gradient and first-character accent)
    fr0, fg0, fb0, fa0 = fill
    fr1, fg1, fb1, fa1 = fill_bottom if fill_bottom is not None else fill
    for ry in range(pmh):
        t = ry / max(1, pmh - 1) if pmh > 1 else 0.0
        cr = int(round(fr0 * (1.0 - t) + fr1 * t))
        cg = int(round(fg0 * (1.0 - t) + fg1 * t))
        cb = int(round(fb0 * (1.0 - t) + fb1 * t))
        ca = int(round(fa0 * (1.0 - t) + fa1 * t))
        row = ry * pmw
        for rx in range(pmw):
            a = padded_all[row + rx]
            if a <= 0:
                continue
            if first_char_fill is not None and padded_first[row + rx] > 0:
                ff = padded_first[row + rx] / 255.0
                r = int(round(cr * (1.0 - ff) + first_char_fill[0] * ff))
                g = int(round(cg * (1.0 - ff) + first_char_fill[1] * ff))
                b = int(round(cb * (1.0 - ff) + first_char_fill[2] * ff))
                fa = int(round(ca * (1.0 - ff) + first_char_fill[3] * ff))
                _blend_pixel(rgba, w, h, ox + rx, oy + ry, r, g, b, (a * fa) // 255)
            else:
                _blend_pixel(rgba, w, h, ox + rx, oy + ry, cr, cg, cb, (a * ca) // 255)

    return pmw, pmh


def draw_wrapped_text(
    rgba: bytearray,
    w: int,
    h: int,
    font: GlyphFont,
    lines: list[str],
    x: float,
    y: float,
    height: float,
    line_gap: float = 1.32,
    **kwargs: object,
) -> None:
    """Draw multiple explicit lines stacked vertically."""
    step = height * line_gap
    align = str(kwargs.get("align", "center"))
    valign = str(kwargs.get("valign", "center"))
    if valign == "center":
        total = step * (len(lines) - 1)
        cur_y = y - total * 0.5
    else:
        cur_y = y
    sub_kwargs = dict(kwargs)
    sub_kwargs["align"] = align
    sub_kwargs["valign"] = valign
    for line in lines:
        if line:
            draw_styled_text(rgba, w, h, font, line, x, cur_y, height, **sub_kwargs)  # type: ignore[arg-type]
        cur_y += step
