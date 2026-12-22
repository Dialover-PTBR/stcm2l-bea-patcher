"""Tegra X1 (Nintendo Switch) block-linear texture swizzling / deswizzling.

Implements the exact GOB (64 bytes x 8 rows = 512 bytes) address calculation
used by Nintendo Switch BNTX (`tile_mode = 0`, `block_height_log2` in `0..4`).
"""
from __future__ import annotations


def div_round_up(n: int, d: int) -> int:
    return (n + d - 1) // d


def calc_block_linear_size(
    width_blocks: int,
    height_blocks: int,
    bpp: int,
    block_height_log2: int,
) -> int:
    """Return the exact Tegra X1 block-linear surface byte size for a 2D mip level."""
    w_gobs = div_round_up(width_blocks * bpp, 64)
    bh_gobs = 1 << block_height_log2
    h_gobs = div_round_up(height_blocks, 8 * bh_gobs) * bh_gobs
    return w_gobs * h_gobs * 512


def get_block_linear_offset(
    x_blk: int,
    y_blk: int,
    width_blocks: int,
    bpp: int,
    block_height_log2: int,
) -> int:
    """Compute byte offset of element `(x_blk, y_blk)` in Tegra X1 block-linear memory."""
    w_gobs = div_round_up(width_blocks * bpp, 64)
    bh_rows = 8 << block_height_log2
    gob_block_bytes = 512 << block_height_log2
    x_bytes = x_blk * bpp
    gob_addr = (
        (y_blk // bh_rows) * gob_block_bytes * w_gobs
        + (x_bytes // 64) * gob_block_bytes
        + ((y_blk % bh_rows) // 8) * 512
    )
    x_in_gob = x_bytes & 63
    y_in_gob = y_blk & 7
    in_gob = (
        ((x_in_gob & 0x20) << 3)
        | ((y_in_gob & 0x06) << 5)
        | ((x_in_gob & 0x10) << 1)
        | ((y_in_gob & 0x01) << 4)
        | (x_in_gob & 0x0F)
    )
    return gob_addr + in_gob


def _swizzle_impl(
    src: bytes | bytearray,
    width_blocks: int,
    height_blocks: int,
    bpp: int,
    block_height_log2: int,
    to_swizzled: bool,
) -> bytes:
    """Convert between pitch-linear (`width_blocks * height_blocks * bpp`) and Tegra block-linear."""
    lin_size = width_blocks * height_blocks * bpp
    swz_size = calc_block_linear_size(width_blocks, height_blocks, bpp, block_height_log2)
    if to_swizzled:
        if len(src) < lin_size:
            raise ValueError(f"Linear buffer too small: {len(src)} < {lin_size}")
        out = bytearray(swz_size)
    else:
        if len(src) < swz_size:
            raise ValueError(f"Swizzled buffer too small: {len(src)} < {swz_size}")
        out = bytearray(lin_size)

    w_gobs = div_round_up(width_blocks * bpp, 64)
    bh_rows = 8 << block_height_log2
    bh_rows_mask = bh_rows - 1
    gob_block_bytes = 512 << block_height_log2
    row_stride = width_blocks * bpp

    # Precompute x-dependent terms per x_blk for speed
    x_gob_off = [(x * bpp // 64) * gob_block_bytes for x in range(width_blocks)]
    x_in_gob = [
        (((x * bpp) & 0x20) << 3) | (((x * bpp) & 0x10) << 1) | ((x * bpp) & 0x0F)
        for x in range(width_blocks)
    ]

    src_mv = memoryview(src)
    out_mv = memoryview(out)

    for y in range(height_blocks):
        y_gob_base = (y // bh_rows) * gob_block_bytes * w_gobs + ((y & bh_rows_mask) >> 3) * 512
        y_in_gob = (((y & 0x06) << 5) | ((y & 0x01) << 4))
        y_base = y_gob_base + y_in_gob
        lin_row = y * row_stride
        if to_swizzled:
            for x in range(width_blocks):
                swz_off = y_base + x_gob_off[x] + x_in_gob[x]
                lin_off = lin_row + x * bpp
                out_mv[swz_off : swz_off + bpp] = src_mv[lin_off : lin_off + bpp]
        else:
            for x in range(width_blocks):
                swz_off = y_base + x_gob_off[x] + x_in_gob[x]
                lin_off = lin_row + x * bpp
                out_mv[lin_off : lin_off + bpp] = src_mv[swz_off : swz_off + bpp]

    return bytes(out)


def deswizzle_block_linear(
    swizzled: bytes | bytearray,
    width_blocks: int,
    height_blocks: int,
    bpp: int,
    block_height_log2: int,
) -> bytes:
    """Deswizzle a Tegra X1 block-linear surface into pitch-linear block/pixel bytes."""
    return _swizzle_impl(swizzled, width_blocks, height_blocks, bpp, block_height_log2, to_swizzled=False)


def swizzle_block_linear(
    linear: bytes | bytearray,
    width_blocks: int,
    height_blocks: int,
    bpp: int,
    block_height_log2: int,
) -> bytes:
    """Swizzle pitch-linear block/pixel bytes into a Tegra X1 block-linear surface."""
    return _swizzle_impl(linear, width_blocks, height_blocks, bpp, block_height_log2, to_swizzled=True)
