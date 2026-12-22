"""Pure-Python block-compressed & uncompressed texture codecs for Nintendo Switch BNTX.

Supported BNTX surface formats:
  - RGBA8_UNORM (`0x0b01`) / RGBA8_SRGB (`0x0b06`)
  - BC1_UNORM   (`0x1a01`) / BC1_SRGB   (`0x1a06`)  (DXT1)
  - BC3_UNORM   (`0x1c01`) / BC3_SRGB   (`0x1c06`)  (DXT5)
  - BC4_UNORM   (`0x1d01`)                          (RGTC1)
  - BC5_UNORM   (`0x1e01`)                          (RGTC2)
  - BC7_UNORM   (`0x2001`) / BC7_SRGB   (`0x2006`)  (BPTC: full modes 0..7 decode, Mode 6 encode)

Also handles BNTX `comp_sel` channel swizzling (e.g. `0x05040302` = RGBA,
`0x03020202` = RRRG for grayscale+alpha BC5, `0x01020202` = RRR1, `0x02010101` = 111R).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from tools.textures.swizzle import div_round_up


@dataclass(frozen=True)
class FormatSpec:
    code: int
    name: str
    bpp: int  # bytes per block (or per pixel if block_w == block_h == 1)
    block_w: int
    block_h: int
    kind: str  # "rgba8", "bc1", "bc3", "bc4", "bc5", "bc7"


FORMATS: dict[int, FormatSpec] = {
    0x0B01: FormatSpec(0x0B01, "RGBA8_UNORM", 4, 1, 1, "rgba8"),
    0x0B06: FormatSpec(0x0B06, "RGBA8_SRGB", 4, 1, 1, "rgba8"),
    0x1A01: FormatSpec(0x1A01, "BC1_UNORM", 8, 4, 4, "bc1"),
    0x1A06: FormatSpec(0x1A06, "BC1_SRGB", 8, 4, 4, "bc1"),
    0x1C01: FormatSpec(0x1C01, "BC3_UNORM", 16, 4, 4, "bc3"),
    0x1C06: FormatSpec(0x1C06, "BC3_SRGB", 16, 4, 4, "bc3"),
    0x1D01: FormatSpec(0x1D01, "BC4_UNORM", 8, 4, 4, "bc4"),
    0x1E01: FormatSpec(0x1E01, "BC5_UNORM", 16, 4, 4, "bc5"),
    0x2001: FormatSpec(0x2001, "BC7_UNORM", 16, 4, 4, "bc7"),
    0x2006: FormatSpec(0x2006, "BC7_SRGB", 16, 4, 4, "bc7"),
}


def get_format_spec(fmt_code: int) -> FormatSpec:
    spec = FORMATS.get(fmt_code)
    if spec is None:
        raise ValueError(f"Unsupported BNTX pixel format: {fmt_code:#06x}")
    return spec


# ============================================================================
# Channel mapping (BRTI comp_sel)
# 0=Zero, 1=One, 2=Red, 3=Green, 4=Blue, 5=Alpha
# ============================================================================

DEFAULT_COMP_SEL = 0x05040302  # R=2, G=3, B=4, A=5


def apply_comp_sel_decode(rgba: bytearray, comp_sel: int) -> None:
    """Apply BNTX `comp_sel` channel swizzle in-place on decoded RGBA8 pixels."""
    if comp_sel == DEFAULT_COMP_SEL or comp_sel == 0:
        return
    c0 = comp_sel & 0xFF
    c1 = (comp_sel >> 8) & 0xFF
    c2 = (comp_sel >> 16) & 0xFF
    c3 = (comp_sel >> 24) & 0xFF
    if (c0, c1, c2, c3) == (2, 3, 4, 5):
        return
    for i in range(0, len(rgba), 4):
        src = (0, 255, rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3])
        rgba[i] = src[c0] if c0 < 6 else 0
        rgba[i + 1] = src[c1] if c1 < 6 else 0
        rgba[i + 2] = src[c2] if c2 < 6 else 0
        rgba[i + 3] = src[c3] if c3 < 6 else 255


def map_rgba_for_encode(rgba: bytes | bytearray, comp_sel: int) -> bytes:
    """Invert BNTX `comp_sel` so raw channels (R, G, B, A) sit in slots 0..3 before encoding."""
    if comp_sel == DEFAULT_COMP_SEL or comp_sel == 0:
        return bytes(rgba)
    chans = (
        comp_sel & 0xFF,
        (comp_sel >> 8) & 0xFF,
        (comp_sel >> 16) & 0xFF,
        (comp_sel >> 24) & 0xFF,
    )
    if chans == (2, 3, 4, 5):
        return bytes(rgba)
    # Find which output RGBA lane carries raw channel R(2), G(3), B(4), A(5)
    raw_src = [-1, -1, -1, -1]
    for dst_lane, sel in enumerate(chans):
        if 2 <= sel <= 5 and raw_src[sel - 2] == -1:
            raw_src[sel - 2] = dst_lane
    out = bytearray(len(rgba))
    r_idx, g_idx, b_idx, a_idx = raw_src
    for i in range(0, len(rgba), 4):
        out[i] = rgba[i + r_idx] if r_idx >= 0 else 0
        out[i + 1] = rgba[i + g_idx] if g_idx >= 0 else 0
        out[i + 2] = rgba[i + b_idx] if b_idx >= 0 else 0
        out[i + 3] = rgba[i + a_idx] if a_idx >= 0 else 255
    return bytes(out)


# ============================================================================
# BC4 / BC5 helpers (8-byte alpha/single-channel block)
# ============================================================================


def _decode_bc4_block(blk: bytes | memoryview) -> list[int]:
    a0, a1 = blk[0], blk[1]
    bits = int.from_bytes(blk[2:8], "little")
    if a0 > a1:
        lut = (
            a0,
            a1,
            (6 * a0 + a1) // 7,
            (5 * a0 + 2 * a1) // 7,
            (4 * a0 + 3 * a1) // 7,
            (3 * a0 + 4 * a1) // 7,
            (2 * a0 + 5 * a1) // 7,
            (a0 + 6 * a1) // 7,
        )
    else:
        lut = (
            a0,
            a1,
            (4 * a0 + a1) // 5,
            (3 * a0 + 2 * a1) // 5,
            (2 * a0 + 3 * a1) // 5,
            (a0 + 4 * a1) // 5,
            0,
            255,
        )
    return [lut[(bits >> (3 * i)) & 7] for i in range(16)]


def _encode_bc4_block(vals: list[int]) -> bytes:
    vmin = min(vals)
    vmax = max(vals)
    if vmin == vmax:
        return bytes((vmax, vmin, 0, 0, 0, 0, 0, 0))
    # Use 6-step mode when 0 and 255 are both present alongside intermediate values
    use_6 = (vmin == 0 or vmax == 255) and any(0 < v < 255 for v in vals)
    if use_6:
        mid = [v for v in vals if 0 < v < 255]
        a0, a1 = min(mid), max(mid)
        if a0 == a1:
            lut = (a0, a1, a0, a0, a0, a0, 0, 255)
        else:
            lut = (
                a0,
                a1,
                (4 * a0 + a1) // 5,
                (3 * a0 + 2 * a1) // 5,
                (2 * a0 + 3 * a1) // 5,
                (a0 + 4 * a1) // 5,
                0,
                255,
            )
    else:
        a0, a1 = vmax, vmin
        lut = (
            a0,
            a1,
            (6 * a0 + a1) // 7,
            (5 * a0 + 2 * a1) // 7,
            (4 * a0 + 3 * a1) // 7,
            (3 * a0 + 4 * a1) // 7,
            (2 * a0 + 5 * a1) // 7,
            (a0 + 6 * a1) // 7,
        )
    bits = 0
    for i, v in enumerate(vals):
        best_j = 0
        best_d = abs(v - lut[0])
        for j in range(1, 8):
            d = abs(v - lut[j])
            if d < best_d:
                best_d = d
                best_j = j
                if d == 0:
                    break
        bits |= best_j << (3 * i)
    return bytes((a0, a1)) + bits.to_bytes(6, "little")


# ============================================================================
# BC1 / BC3 RGB565 color block
# ============================================================================


def _rgb565_to_888(c: int) -> tuple[int, int, int]:
    r = (c >> 11) & 0x1F
    g = (c >> 5) & 0x3F
    b = c & 0x1F
    return (r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)


def _rgb888_to_565(r: int, g: int, b: int) -> int:
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def _decode_bc1_color(blk: bytes | memoryview, four_color_always: bool) -> list[tuple[int, int, int, int]]:
    c0, c1, bits = struct.unpack_from("<HHI", blk, 0)
    r0, g0, b0 = _rgb565_to_888(c0)
    r1, g1, b1 = _rgb565_to_888(c1)
    if four_color_always or c0 > c1:
        pal = (
            (r0, g0, b0, 255),
            (r1, g1, b1, 255),
            ((2 * r0 + r1) // 3, (2 * g0 + g1) // 3, (2 * b0 + b1) // 3, 255),
            ((r0 + 2 * r1) // 3, (g0 + 2 * g1) // 3, (b0 + 2 * b1) // 3, 255),
        )
    else:
        pal = (
            (r0, g0, b0, 255),
            (r1, g1, b1, 255),
            ((r0 + r1) // 2, (g0 + g1) // 2, (b0 + b1) // 2, 255),
            (0, 0, 0, 0),
        )
    return [pal[(bits >> (2 * i)) & 3] for i in range(16)]


def _encode_bc1_color(pixels: list[tuple[int, int, int, int]], allow_punchthrough: bool) -> bytes:
    """Encode 16 RGBA pixels into an 8-byte BC1/DXT1 RGB565 color block."""
    has_trans = allow_punchthrough and any(p[3] < 128 for p in pixels)
    opaque = [p for p in pixels if not has_trans or p[3] >= 128]
    if not opaque:
        return struct.pack("<HHI", 0, 0, 0xFFFFFFFF)

    # Bounding-box + principal diagonal endpoint selection in RGB
    min_r = min(p[0] for p in opaque)
    max_r = max(p[0] for p in opaque)
    min_g = min(p[1] for p in opaque)
    max_g = max(p[1] for p in opaque)
    min_b = min(p[2] for p in opaque)
    max_b = max(p[2] for p in opaque)

    # Pick actual farthest pair along luminance/dominant axis to avoid false corners
    dr, dg, db = max_r - min_r, max_g - min_g, max_b - min_b
    if dr == 0 and dg == 0 and db == 0:
        c0 = _rgb888_to_565(min_r, min_g, min_b)
        if has_trans:
            bits = 0
            for i, p in enumerate(pixels):
                if p[3] < 128:
                    bits |= 3 << (2 * i)
            return struct.pack("<HHI", c0, c0, bits)
        return struct.pack("<HHI", c0, c0, 0)

    # Project onto dominant channel / luminance to pick best extreme pixels
    best_lo = min(opaque, key=lambda p: p[0] * 3 + p[1] * 6 + p[2])
    best_hi = max(opaque, key=lambda p: p[0] * 3 + p[1] * 6 + p[2])
    c0 = _rgb888_to_565(best_hi[0], best_hi[1], best_hi[2])
    c1 = _rgb888_to_565(best_lo[0], best_lo[1], best_lo[2])

    if has_trans:
        if c0 > c1:
            c0, c1 = c1, c0
        r0, g0, b0 = _rgb565_to_888(c0)
        r1, g1, b1 = _rgb565_to_888(c1)
        pal = (
            (r0, g0, b0),
            (r1, g1, b1),
            ((r0 + r1) // 2, (g0 + g1) // 2, (b0 + b1) // 2),
        )
        bits = 0
        for i, (r, g, b, a) in enumerate(pixels):
            if a < 128:
                best_j = 3
            else:
                best_j = 0
                best_e = (r - pal[0][0]) ** 2 + (g - pal[0][1]) ** 2 + (b - pal[0][2]) ** 2
                for j in (1, 2):
                    e = (r - pal[j][0]) ** 2 + (g - pal[j][1]) ** 2 + (b - pal[j][2]) ** 2
                    if e < best_e:
                        best_e = e
                        best_j = j
            bits |= best_j << (2 * i)
        return struct.pack("<HHI", c0, c1, bits)

    if c0 < c1:
        c0, c1 = c1, c0
    r0, g0, b0 = _rgb565_to_888(c0)
    r1, g1, b1 = _rgb565_to_888(c1)
    pal = (
        (r0, g0, b0),
        (r1, g1, b1),
        ((2 * r0 + r1) // 3, (2 * g0 + g1) // 3, (2 * b0 + b1) // 3),
        ((r0 + 2 * r1) // 3, (g0 + 2 * g1) // 3, (b0 + 2 * b1) // 3),
    )
    bits = 0
    for i, (r, g, b, _a) in enumerate(pixels):
        best_j = 0
        best_e = (r - pal[0][0]) ** 2 + (g - pal[0][1]) ** 2 + (b - pal[0][2]) ** 2
        for j in (1, 2, 3):
            e = (r - pal[j][0]) ** 2 + (g - pal[j][1]) ** 2 + (b - pal[j][2]) ** 2
            if e < best_e:
                best_e = e
                best_j = j
                if e == 0:
                    break
        bits |= best_j << (2 * i)
    return struct.pack("<HHI", c0, c1, bits)


# ============================================================================
# BC7 (BPTC) decoder (all modes 0..7) + Mode 6 encoder
# Standard Khronos ARB_texture_compression_bptc / Direct3D BC7 tables
# ============================================================================

_BC7_WEIGHTS2 = (0, 21, 43, 64)
_BC7_WEIGHTS3 = (0, 9, 18, 27, 37, 46, 55, 64)
_BC7_WEIGHTS4 = (0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64)
_BC7_WEIGHTS = {2: _BC7_WEIGHTS2, 3: _BC7_WEIGHTS3, 4: _BC7_WEIGHTS4}

# 64 2-subset partition masks (bit i = subset 0 or 1 for pixel i)
_BC7_PART2 = (
    0xCCCC, 0x8888, 0xEEEE, 0xECC8, 0xC880, 0xFEEC, 0xFEC8, 0xEC80,
    0xC800, 0xFFEC, 0xFE80, 0xE800, 0xFFE8, 0xFF00, 0xFFF0, 0xF000,
    0xF710, 0x008E, 0x7100, 0x08CE, 0x008C, 0x7310, 0x3100, 0x8CCE,
    0x088C, 0x3110, 0x6666, 0x366C, 0x17E8, 0x0FF0, 0x718E, 0x399C,
    0xAAAA, 0xF0F0, 0x5A5A, 0x33CC, 0x3C3C, 0x55AA, 0x9696, 0xA55A,
    0x73CE, 0x13C8, 0x324C, 0x3BDC, 0x6996, 0xC33C, 0x9966, 0x0660,
    0x0272, 0x04E4, 0x4E40, 0x2720, 0xC936, 0x936C, 0x39C6, 0x639C,
    0x9336, 0x9CC6, 0x817E, 0xE718, 0xCCF0, 0x0FCC, 0x7744, 0xEE22,
)

# 64 3-subset partition tables (16 values in {0, 1, 2} per partition)
_BC7_PART3 = (
    (0,0,1,1,0,0,1,1,0,2,2,1,2,2,2,2), (0,0,0,1,0,0,1,1,2,2,1,1,2,2,2,1),
    (0,0,0,0,2,0,0,1,2,2,1,1,2,2,1,1), (0,2,2,2,0,0,2,2,0,0,1,1,0,1,1,1),
    (0,0,0,0,0,0,0,0,1,1,2,2,1,1,2,2), (0,0,1,1,0,0,1,1,0,0,2,2,0,0,2,2),
    (0,0,2,2,0,0,2,2,1,1,1,1,1,1,1,1), (0,0,1,1,0,0,1,1,2,2,1,1,2,2,1,1),
    (0,0,0,0,0,0,0,0,1,1,1,1,2,2,2,2), (0,0,0,0,1,1,1,1,1,1,1,1,2,2,2,2),
    (0,0,0,0,1,1,1,1,2,2,2,2,2,2,2,2), (0,0,1,2,0,0,1,2,0,0,1,2,0,0,1,2),
    (0,1,1,2,0,1,1,2,0,1,1,2,0,1,1,2), (0,1,2,2,0,1,2,2,0,1,2,2,0,1,2,2),
    (0,0,1,1,0,1,1,2,1,1,2,2,1,2,2,2), (0,0,1,1,2,0,0,1,2,2,0,0,2,2,2,0),
    (0,0,0,1,0,0,1,1,0,1,1,2,1,1,2,2), (0,1,1,1,0,0,1,1,2,0,0,1,2,2,0,0),
    (0,0,0,0,1,1,2,2,1,1,2,2,1,1,2,2), (0,0,2,2,0,0,2,2,0,0,2,2,1,1,1,1),
    (0,1,1,1,0,1,1,1,0,2,2,2,0,2,2,2), (0,0,0,1,0,0,0,1,2,2,2,1,2,2,2,1),
    (0,0,0,0,0,0,1,1,0,1,2,2,0,1,2,2), (0,0,0,0,1,1,0,0,2,2,1,0,2,2,1,0),
    (0,1,2,2,0,1,2,2,0,0,1,1,0,0,0,0), (0,0,1,2,0,0,1,2,1,1,2,2,2,2,2,2),
    (0,1,1,0,1,2,2,1,1,2,2,1,0,1,1,0), (0,0,0,0,0,1,1,0,1,2,2,1,1,2,2,1),
    (0,0,2,2,1,1,0,2,1,1,0,2,0,0,2,2), (0,1,1,0,0,1,1,0,2,0,0,2,2,2,2,2),
    (0,0,1,1,0,1,2,2,0,1,2,2,0,0,1,1), (0,0,0,0,2,0,0,0,2,2,1,1,2,2,2,1),
    (0,0,0,0,0,0,0,2,1,1,2,2,1,2,2,2), (0,2,2,2,0,0,2,2,0,0,1,2,0,0,1,1),
    (0,0,1,1,0,0,1,2,0,0,2,2,0,2,2,2), (0,1,2,0,0,1,2,0,0,1,2,0,0,1,2,0),
    (0,0,0,0,1,1,1,1,2,2,2,2,0,0,0,0), (0,1,2,0,1,2,0,1,2,0,1,2,0,1,2,0),
    (0,1,2,0,2,0,1,2,1,2,0,1,0,1,2,0), (0,0,1,1,2,2,0,0,1,1,2,2,0,0,1,1),
    (0,0,1,1,1,1,2,2,2,2,0,0,0,0,1,1), (0,1,0,1,0,1,0,1,2,2,2,2,2,2,2,2),
    (0,0,0,0,0,0,0,0,2,1,2,1,2,1,2,1), (0,0,2,2,1,1,2,2,0,0,2,2,1,1,2,2),
    (0,0,2,2,0,0,1,1,0,0,2,2,0,0,1,1), (0,2,2,0,1,2,2,1,0,2,2,0,1,2,2,1),
    (0,1,0,1,2,2,2,2,2,2,2,2,0,1,0,1), (0,0,0,0,2,1,2,1,2,1,2,1,2,1,2,1),
    (0,1,0,1,0,1,0,1,0,1,0,1,2,2,2,2), (0,2,2,2,0,1,1,1,0,2,2,2,0,1,1,1),
    (0,0,0,2,1,1,1,2,0,0,0,2,1,1,1,2), (0,0,0,0,2,1,1,2,2,1,1,2,2,1,1,2),
    (0,2,2,2,0,1,1,1,0,1,1,1,0,2,2,2), (0,0,0,2,1,1,1,2,1,1,1,2,0,0,0,2),
    (0,1,1,0,0,1,1,0,0,1,1,0,2,2,2,2), (0,0,0,0,0,0,0,0,2,1,1,2,2,1,1,2),
    (0,1,1,0,0,1,1,0,2,2,2,2,2,2,2,2), (0,0,2,2,0,0,1,1,0,0,1,1,0,0,2,2),
    (0,0,2,2,1,1,2,2,1,1,2,2,0,0,2,2), (0,0,0,0,0,0,0,0,0,0,0,0,2,1,1,2),
    (0,0,0,2,0,0,0,1,0,0,0,2,0,0,0,1), (0,2,2,2,1,2,2,2,0,2,2,2,1,2,2,2),
    (0,1,0,1,2,2,2,2,2,2,2,2,2,2,2,2), (0,1,1,1,2,0,1,1,2,2,0,1,2,2,2,0),
)

_BC7_ANCHOR2 = (
    15,15,15,15,15,15,15,15,15,15,15,15,15,15,15,15,
    15, 2, 8, 2, 2, 8, 8,15, 2, 8, 2, 2, 8, 8, 2, 2,
    15,15, 6, 8, 2, 8,15,15, 2, 8, 2, 2, 2,15,15, 6,
     6, 2, 6, 8,15,15, 2, 2,15,15,15,15,15, 2, 2,15,
)

_BC7_ANCHOR3_1 = (
     3, 3,15,15, 8, 3,15,15, 8, 8, 6, 6, 6, 5, 3, 3,
     3, 3, 8,15, 3, 3, 6,10, 5, 8, 8, 6, 8, 5,15,15,
     8,15, 3, 5, 6,10, 8,15,15, 3,15, 5,15,15,15,15,
     3,15, 5, 5, 5, 8, 5,10, 5,10, 8,13,15,12, 3, 3,
)

_BC7_ANCHOR3_2 = (
    15, 8, 8, 3,15,15, 3, 8,15,15,15,15,15,15,15, 8,
    15, 8,15, 3,15, 8,15, 8, 3,15, 6,10,15,15,10, 8,
    15, 3,15,10,10, 8, 9,10, 6,15, 8,15, 3, 6, 6, 8,
    15, 3,15,15,15,15,15,15,15,15,15,15, 3,15,15, 8,
)

# (subsets, part_bits, rot_bits, idx_sel_bits, color_bits, alpha_bits, ep_pbit, sh_pbit, idx_bits, idx2_bits)
_BC7_MODES = (
    (3, 4, 0, 0, 4, 0, 1, 0, 3, 0),  # Mode 0
    (2, 6, 0, 0, 6, 0, 0, 1, 3, 0),  # Mode 1
    (3, 6, 0, 0, 5, 0, 0, 0, 2, 0),  # Mode 2
    (2, 6, 0, 0, 7, 0, 1, 0, 2, 0),  # Mode 3
    (1, 0, 2, 1, 5, 6, 0, 0, 2, 3),  # Mode 4
    (1, 0, 2, 0, 7, 8, 0, 0, 2, 2),  # Mode 5
    (1, 0, 0, 0, 7, 7, 1, 0, 4, 0),  # Mode 6
    (2, 6, 0, 0, 5, 5, 1, 0, 2, 0),  # Mode 7
)


def _bc7_interp(e0: int, e1: int, weight: int) -> int:
    return ((64 - weight) * e0 + weight * e1 + 32) >> 6


def _bc7_unquant(val: int, bits: int) -> int:
    val <<= 8 - bits
    return val | (val >> bits)


def _decode_bc7_block(blk: bytes | memoryview) -> list[tuple[int, int, int, int]]:
    b0 = blk[0]
    if b0 == 0:
        return [(0, 0, 0, 0)] * 16
    mode = 0
    while (b0 & (1 << mode)) == 0:
        mode += 1
    (
        subsets,
        part_bits,
        rot_bits,
        idx_sel_bits,
        color_bits,
        alpha_bits,
        ep_pbit,
        sh_pbit,
        idx_bits,
        idx2_bits,
    ) = _BC7_MODES[mode]

    val128 = int.from_bytes(blk, "little")
    bitpos = mode + 1

    def get_bits(n: int) -> int:
        nonlocal bitpos
        if n == 0:
            return 0
        v = (val128 >> bitpos) & ((1 << n) - 1)
        bitpos += n
        return v

    part = get_bits(part_bits)
    rot = get_bits(rot_bits)
    idx_sel = get_bits(idx_sel_bits)

    n_ep = subsets * 2
    ep_r = [get_bits(color_bits) for _ in range(n_ep)]
    ep_g = [get_bits(color_bits) for _ in range(n_ep)]
    ep_b = [get_bits(color_bits) for _ in range(n_ep)]
    ep_a = [get_bits(alpha_bits) for _ in range(n_ep)] if alpha_bits else [255] * n_ep

    cb = color_bits
    ab = alpha_bits
    if ep_pbit:
        pbits = [get_bits(1) for _ in range(n_ep)]
        for i in range(n_ep):
            ep_r[i] = (ep_r[i] << 1) | pbits[i]
            ep_g[i] = (ep_g[i] << 1) | pbits[i]
            ep_b[i] = (ep_b[i] << 1) | pbits[i]
            if alpha_bits:
                ep_a[i] = (ep_a[i] << 1) | pbits[i]
        cb += 1
        if alpha_bits:
            ab += 1
    elif sh_pbit:
        pbits = [get_bits(1) for _ in range(subsets)]
        for s in range(subsets):
            p = pbits[s]
            for j in (2 * s, 2 * s + 1):
                ep_r[j] = (ep_r[j] << 1) | p
                ep_g[j] = (ep_g[j] << 1) | p
                ep_b[j] = (ep_b[j] << 1) | p
        cb += 1

    for i in range(n_ep):
        ep_r[i] = _bc7_unquant(ep_r[i], cb)
        ep_g[i] = _bc7_unquant(ep_g[i], cb)
        ep_b[i] = _bc7_unquant(ep_b[i], cb)
        if alpha_bits:
            ep_a[i] = _bc7_unquant(ep_a[i], ab)

    if subsets == 1:
        anchors = (0,)
        pixel_sub = (0,) * 16
    elif subsets == 2:
        anchors = (0, _BC7_ANCHOR2[part])
        mask = _BC7_PART2[part]
        pixel_sub = tuple((mask >> i) & 1 for i in range(16))
    else:
        anchors = (0, _BC7_ANCHOR3_1[part], _BC7_ANCHOR3_2[part])
        pixel_sub = _BC7_PART3[part]

    idx1 = [get_bits(idx_bits - 1 if i in anchors else idx_bits) for i in range(16)]
    idx2 = [get_bits(idx2_bits - 1 if i == 0 else idx2_bits) for i in range(16)] if idx2_bits else None

    w1_tbl = _BC7_WEIGHTS[idx_bits]
    w2_tbl = _BC7_WEIGHTS[idx2_bits] if idx2_bits else None

    out: list[tuple[int, int, int, int]] = []
    for i in range(16):
        s = pixel_sub[i]
        e0 = s * 2
        e1 = e0 + 1
        if idx2 is None:
            wc = wa = w1_tbl[idx1[i]]
        elif idx_sel == 0:
            wc = w1_tbl[idx1[i]]
            wa = w2_tbl[idx2[i]]  # type: ignore[index]
        else:
            wc = w2_tbl[idx2[i]]  # type: ignore[index]
            wa = w1_tbl[idx1[i]]

        r = _bc7_interp(ep_r[e0], ep_r[e1], wc)
        g = _bc7_interp(ep_g[e0], ep_g[e1], wc)
        b = _bc7_interp(ep_b[e0], ep_b[e1], wc)
        a = _bc7_interp(ep_a[e0], ep_a[e1], wa) if alpha_bits else 255

        if rot == 1:
            r, a = a, r
        elif rot == 2:
            g, a = a, g
        elif rot == 3:
            b, a = a, b
        out.append((r, g, b, a))
    return out


def _encode_bc7_mode6_block(pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Encode 16 RGBA pixels into a 16-byte BC7 Mode 6 block (7-bit RGBA + p-bit + 4-bit indices)."""
    # Choose endpoints along principal luminance+alpha axis
    lo = min(pixels, key=lambda p: p[0] * 3 + p[1] * 6 + p[2] + p[3] * 4)
    hi = max(pixels, key=lambda p: p[0] * 3 + p[1] * 6 + p[2] + p[3] * 4)

    # Quantize to 7 bits + shared per-endpoint p-bit (prioritize exact alpha=255/0)
    r0, g0, b0, a0 = lo[0] >> 1, lo[1] >> 1, lo[2] >> 1, lo[3] >> 1
    r1, g1, b1, a1 = hi[0] >> 1, hi[1] >> 1, hi[2] >> 1, hi[3] >> 1

    def _pick_pbit(col: tuple[int, int, int, int]) -> int:
        # Weight alpha 4x so opaque alpha=255 (LSB=1) and transparent alpha=0 (LSB=0) stay exact
        score1 = (col[0] & 1) + (col[1] & 1) + (col[2] & 1) + 4 * (col[3] & 1)
        return 1 if score1 >= 4 else 0

    p0 = _pick_pbit(lo)
    p1 = _pick_pbit(hi)

    e0 = ((r0 << 1) | p0, (g0 << 1) | p0, (b0 << 1) | p0, (a0 << 1) | p0)
    e1 = ((r1 << 1) | p1, (g1 << 1) | p1, (b1 << 1) | p1, (a1 << 1) | p1)

    # Build 16-entry RGBA palette
    pal = [
        (
            _bc7_interp(e0[0], e1[0], w),
            _bc7_interp(e0[1], e1[1], w),
            _bc7_interp(e0[2], e1[2], w),
            _bc7_interp(e0[3], e1[3], w),
        )
        for w in _BC7_WEIGHTS4
    ]

    indices: list[int] = []
    for pr, pg, pb, pa in pixels:
        best_j = 0
        p = pal[0]
        best_e = (pr - p[0]) ** 2 + (pg - p[1]) ** 2 + (pb - p[2]) ** 2 + (pa - p[3]) ** 2
        for j in range(1, 16):
            p = pal[j]
            e = (pr - p[0]) ** 2 + (pg - p[1]) ** 2 + (pb - p[2]) ** 2 + (pa - p[3]) ** 2
            if e < best_e:
                best_e = e
                best_j = j
                if e == 0:
                    break
        indices.append(best_j)

    # Anchor pixel 0 must have MSB=0 (index <= 7); swap endpoints & invert indices if >= 8
    if indices[0] >= 8:
        r0, r1 = r1, r0
        g0, g1 = g1, g0
        b0, b1 = b1, b0
        a0, a1 = a1, a0
        p0, p1 = p1, p0
        indices = [15 - j for j in indices]

    # Pack 128 bits: mode6 (0x40, 7 bits) | r0,r1,g0,g1,b0,b1,a0,a1 (7b each) | p0,p1 (1b each) | idx0 (3b), idx1..15 (4b)
    bits = 0x40
    pos = 7
    for field_val in (r0, r1, g0, g1, b0, b1, a0, a1):
        bits |= (field_val & 0x7F) << pos
        pos += 7
    bits |= (p0 & 1) << pos
    pos += 1
    bits |= (p1 & 1) << pos
    pos += 1
    bits |= (indices[0] & 0x07) << pos
    pos += 3
    for j in indices[1:]:
        bits |= (j & 0x0F) << pos
        pos += 4
    return bits.to_bytes(16, "little")


# ============================================================================
# Public surface-level decode / encode (pitch-linear blocks <-> RGBA8)
# ============================================================================


def decode_linear_surface(
    linear_data: bytes | bytearray,
    width: int,
    height: int,
    fmt_code: int,
    comp_sel: int = DEFAULT_COMP_SEL,
) -> bytes:
    """Decode pitch-linear surface bytes into top-down RGBA8 (`width * height * 4` bytes)."""
    spec = get_format_spec(fmt_code)
    out = bytearray(width * height * 4)

    if spec.kind == "rgba8":
        expected = width * height * 4
        if len(linear_data) < expected:
            raise ValueError(f"RGBA8 buffer too small: {len(linear_data)} < {expected}")
        out[:] = linear_data[:expected]
        apply_comp_sel_decode(out, comp_sel)
        return bytes(out)

    w_blk = div_round_up(width, 4)
    h_blk = div_round_up(height, 4)
    bpp = spec.bpp
    mv = memoryview(linear_data)
    row_stride = width * 4

    for by in range(h_blk):
        py_base = by * 4
        max_dy = min(4, height - py_base)
        for bx in range(w_blk):
            boff = (by * w_blk + bx) * bpp
            blk = mv[boff : boff + bpp]
            if spec.kind == "bc1":
                pixels = _decode_bc1_color(blk, four_color_always=False)
            elif spec.kind == "bc3":
                alphas = _decode_bc4_block(blk[:8])
                cols = _decode_bc1_color(blk[8:16], four_color_always=True)
                pixels = [(cols[i][0], cols[i][1], cols[i][2], alphas[i]) for i in range(16)]
            elif spec.kind == "bc4":
                rs = _decode_bc4_block(blk)
                pixels = [(rs[i], 0, 0, 255) for i in range(16)]
            elif spec.kind == "bc5":
                rs = _decode_bc4_block(blk[:8])
                gs = _decode_bc4_block(blk[8:16])
                pixels = [(rs[i], gs[i], 0, 255) for i in range(16)]
            elif spec.kind == "bc7":
                pixels = _decode_bc7_block(blk)
            else:
                raise ValueError(f"Unsupported codec kind: {spec.kind}")

            px_base = bx * 4
            max_dx = min(4, width - px_base)
            for dy in range(max_dy):
                dst = (py_base + dy) * row_stride + px_base * 4
                src_row = dy * 4
                for dx in range(max_dx):
                    r, g, b, a = pixels[src_row + dx]
                    out[dst] = r
                    out[dst + 1] = g
                    out[dst + 2] = b
                    out[dst + 3] = a
                    dst += 4

    apply_comp_sel_decode(out, comp_sel)
    return bytes(out)


def encode_linear_surface(
    rgba: bytes | bytearray,
    width: int,
    height: int,
    fmt_code: int,
    comp_sel: int = DEFAULT_COMP_SEL,
) -> bytes:
    """Encode top-down RGBA8 (`width * height * 4` bytes) into pitch-linear surface bytes."""
    spec = get_format_spec(fmt_code)
    if len(rgba) != width * height * 4:
        raise ValueError(f"RGBA length mismatch: {len(rgba)} != {width * height * 4}")

    mapped = map_rgba_for_encode(rgba, comp_sel)
    if spec.kind == "rgba8":
        return mapped

    w_blk = div_round_up(width, 4)
    h_blk = div_round_up(height, 4)
    bpp = spec.bpp
    out = bytearray(w_blk * h_blk * bpp)
    row_stride = width * 4

    for by in range(h_blk):
        py_base = by * 4
        for bx in range(w_blk):
            px_base = bx * 4
            pixels: list[tuple[int, int, int, int]] = []
            for dy in range(4):
                py = min(py_base + dy, height - 1)
                row_off = py * row_stride
                for dx in range(4):
                    px = min(px_base + dx, width - 1)
                    off = row_off + px * 4
                    pixels.append((mapped[off], mapped[off + 1], mapped[off + 2], mapped[off + 3]))

            if spec.kind == "bc1":
                blk = _encode_bc1_color(pixels, allow_punchthrough=True)
            elif spec.kind == "bc3":
                a_blk = _encode_bc4_block([p[3] for p in pixels])
                c_blk = _encode_bc1_color(pixels, allow_punchthrough=False)
                blk = a_blk + c_blk
            elif spec.kind == "bc4":
                blk = _encode_bc4_block([p[0] for p in pixels])
            elif spec.kind == "bc5":
                blk = _encode_bc4_block([p[0] for p in pixels]) + _encode_bc4_block([p[1] for p in pixels])
            elif spec.kind == "bc7":
                blk = _encode_bc7_mode6_block(pixels)
            else:
                raise ValueError(f"Unsupported codec kind: {spec.kind}")

            boff = (by * w_blk + bx) * bpp
            out[boff : boff + bpp] = blk

    return bytes(out)
