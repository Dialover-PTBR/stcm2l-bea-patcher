"""Nintendo Switch BNTX (`NX  ` / `BRTI` / `BRTD`) parser, decoder, and rebuilder.

Supports:
  - Full inspection of BNTX v0.4.0.0 containers (`timg/__Combined.bntx` inside `.lyt` SARC).
  - Decoding Tegra X1 block-linear (`tile_mode=0`) and pitch-linear (`tile_mode=1`)
    2D textures in RGBA8, BC1, BC3, BC4, BC5, and BC7 into top-down RGBA8 buffers.
  - Byte-identical roundtrip when no textures are replaced.
  - Format-preserving in-place texture replacement (keeping exact `BRTI` headers,
    `BRTD` offsets, `RLT` relocation table, and 0x1000 GPU alignment intact).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from tools.textures.bc_codecs import (
    decode_linear_surface,
    encode_linear_surface,
    get_format_spec,
)
from tools.textures.swizzle import (
    calc_block_linear_size,
    deswizzle_block_linear,
    div_round_up,
    swizzle_block_linear,
)

BNTX_MAGIC = b"BNTX\x00\x00\x00\x00"
NX_MAGIC = b"NX  "
BRTI_MAGIC = b"BRTI"
BRTD_MAGIC = b"BRTD"


@dataclass
class BntxTextureInfo:
    index: int
    name: str
    brti_offset: int
    flags: int
    dim: int
    tile_mode: int
    swizzle: int
    mip_count: int
    num_samples: int
    fmt: int
    fmt_name: str
    access_flags: int
    width: int
    height: int
    depth: int
    array_length: int
    block_height_log2: int
    image_size: int
    alignment: int
    comp_sel: int
    texture_type: int
    data_offset: int  # mip 0 offset within the BNTX file


@dataclass
class BntxArchive:
    raw_data: bytes
    version: int
    target: str
    data_block_offset: int
    reloc_table_offset: int
    file_size: int
    textures: list[BntxTextureInfo]

    def get(self, name: str) -> BntxTextureInfo | None:
        for tex in self.textures:
            if tex.name == name:
                return tex
        return None


def _read_bntx_string(data: bytes, offset: int) -> str:
    if offset < 0 or offset + 2 > len(data):
        raise ValueError(f"Invalid BNTX string offset: {offset:#x}")
    slen = struct.unpack_from("<H", data, offset)[0]
    return data[offset + 2 : offset + 2 + slen].decode("utf-8", errors="replace")


def parse_bntx(data: bytes) -> BntxArchive:
    """Parse a Nintendo Switch BNTX container into a `BntxArchive`."""
    if len(data) < 0x48 or data[:8] != BNTX_MAGIC:
        raise ValueError(f"Not a BNTX file: {data[:8]!r}")
    version = struct.unpack_from("<I", data, 0x08)[0]
    bom = struct.unpack_from("<H", data, 0x0C)[0]
    if bom != 0xFEFF:
        raise ValueError(f"Unsupported BNTX BOM: {bom:#x}")
    reloc_off, file_size = struct.unpack_from("<II", data, 0x18)

    target = data[0x20:0x24]
    if target != NX_MAGIC:
        raise ValueError(f"Unsupported BNTX target platform: {target!r} (expected b'NX  ')")

    tex_count, info_ptrs_off, data_blk_off = struct.unpack_from("<IQQ", data, 0x24)
    textures: list[BntxTextureInfo] = []

    for idx in range(tex_count):
        brti_off = struct.unpack_from("<Q", data, info_ptrs_off + idx * 8)[0]
        if data[brti_off : brti_off + 4] != BRTI_MAGIC:
            raise ValueError(f"Expected BRTI at {brti_off:#x}, got {data[brti_off:brti_off+4]!r}")

        flags, dim, tile_mode, swizzle, mip_count = struct.unpack_from("<BBHHH", data, brti_off + 0x10)
        num_samples, fmt, access_flags = struct.unpack_from("<III", data, brti_off + 0x18)
        width, height, depth, array_len, bh_log2 = struct.unpack_from("<IIIII", data, brti_off + 0x24)
        image_size, alignment, comp_sel, tex_type = struct.unpack_from("<IIII", data, brti_off + 0x50)
        name_off, _parent_off, ptrs_off = struct.unpack_from("<QQQ", data, brti_off + 0x60)

        name = _read_bntx_string(data, name_off)
        mip0_off = struct.unpack_from("<Q", data, ptrs_off)[0]
        if mip0_off + image_size > len(data):
            raise ValueError(
                f"Texture {name!r} data range [{mip0_off:#x}..{mip0_off + image_size:#x}) exceeds BNTX size {len(data):#x}"
            )
        try:
            fmt_name = get_format_spec(fmt).name
        except ValueError:
            fmt_name = f"UNKNOWN_{fmt:#06x}"

        textures.append(
            BntxTextureInfo(
                index=idx,
                name=name,
                brti_offset=brti_off,
                flags=flags,
                dim=dim,
                tile_mode=tile_mode,
                swizzle=swizzle,
                mip_count=mip_count,
                num_samples=num_samples,
                fmt=fmt,
                fmt_name=fmt_name,
                access_flags=access_flags,
                width=width,
                height=height,
                depth=depth,
                array_length=array_len,
                block_height_log2=bh_log2,
                image_size=image_size,
                alignment=alignment,
                comp_sel=comp_sel,
                texture_type=tex_type,
                data_offset=mip0_off,
            )
        )

    return BntxArchive(
        raw_data=data,
        version=version,
        target=target.decode("ascii"),
        data_block_offset=data_blk_off,
        reloc_table_offset=reloc_off,
        file_size=file_size,
        textures=textures,
    )


def get_texture_raw_bytes(arc: BntxArchive, tex: BntxTextureInfo) -> bytes:
    """Return the raw (swizzled) mip-0 payload bytes for `tex`."""
    return arc.raw_data[tex.data_offset : tex.data_offset + tex.image_size]


def decode_bntx_texture(arc: BntxArchive, tex: BntxTextureInfo) -> bytes:
    """Decode a BNTX texture entry into top-down RGBA8 bytes (`width * height * 4`)."""
    spec = get_format_spec(tex.fmt)
    w_blk = div_round_up(tex.width, spec.block_w)
    h_blk = div_round_up(tex.height, spec.block_h)
    raw = get_texture_raw_bytes(arc, tex)

    if tex.tile_mode == 0:
        linear = deswizzle_block_linear(raw, w_blk, h_blk, spec.bpp, tex.block_height_log2)
    elif tex.tile_mode == 1:
        linear = raw
    else:
        raise ValueError(f"Unsupported BNTX tile_mode {tex.tile_mode} in texture {tex.name!r}")

    return decode_linear_surface(linear, tex.width, tex.height, tex.fmt, comp_sel=tex.comp_sel)


def encode_bntx_texture(tex: BntxTextureInfo, rgba: bytes | bytearray) -> bytes:
    """Encode top-down RGBA8 bytes into the exact swizzled payload expected by `tex`."""
    spec = get_format_spec(tex.fmt)
    w_blk = div_round_up(tex.width, spec.block_w)
    h_blk = div_round_up(tex.height, spec.block_h)
    linear = encode_linear_surface(rgba, tex.width, tex.height, tex.fmt, comp_sel=tex.comp_sel)

    if tex.tile_mode == 0:
        expected_sz = calc_block_linear_size(w_blk, h_blk, spec.bpp, tex.block_height_log2)
        if expected_sz != tex.image_size:
            raise ValueError(
                f"Block-linear size mismatch for {tex.name!r}: calc={expected_sz} != BRTI.image_size={tex.image_size}"
            )
        return swizzle_block_linear(linear, w_blk, h_blk, spec.bpp, tex.block_height_log2)
    if tex.tile_mode == 1:
        if len(linear) > tex.image_size:
            raise ValueError(
                f"Linear payload exceeds BRTI.image_size for {tex.name!r}: {len(linear)} > {tex.image_size}"
            )
        if len(linear) < tex.image_size:
            return linear + b"\x00" * (tex.image_size - len(linear))
        return linear
    raise ValueError(f"Unsupported BNTX tile_mode {tex.tile_mode} in texture {tex.name!r}")


def rebuild_bntx(
    arc: BntxArchive,
    rgba_replacements: dict[str, bytes] | None = None,
    raw_replacements: dict[str, bytes] | None = None,
) -> bytes:
    """Rebuild a BNTX container applying optional texture replacements.

    When `rgba_replacements` and `raw_replacements` are empty (or match existing
    raw bytes), returns `arc.raw_data` byte-identically.
    """
    rgba_map = rgba_replacements or {}
    raw_map = raw_replacements or {}
    if not rgba_map and not raw_map:
        return arc.raw_data

    by_name = {t.name: t for t in arc.textures}
    unknown = (set(rgba_map) | set(raw_map)) - set(by_name)
    if unknown:
        raise KeyError(f"Unknown BNTX texture name(s): {sorted(unknown)}")

    buf: bytearray | None = None
    for name, raw_bytes in raw_map.items():
        tex = by_name[name]
        if len(raw_bytes) != tex.image_size:
            raise ValueError(
                f"Raw replacement size mismatch for {name!r}: {len(raw_bytes)} != {tex.image_size}"
            )
        if raw_bytes != get_texture_raw_bytes(arc, tex):
            if buf is None:
                buf = bytearray(arc.raw_data)
            buf[tex.data_offset : tex.data_offset + tex.image_size] = raw_bytes

    for name, rgba_bytes in rgba_map.items():
        if name in raw_map:
            continue
        tex = by_name[name]
        encoded = encode_bntx_texture(tex, rgba_bytes)
        if encoded != get_texture_raw_bytes(arc, tex):
            if buf is None:
                buf = bytearray(arc.raw_data)
            buf[tex.data_offset : tex.data_offset + tex.image_size] = encoded

    return arc.raw_data if buf is None else bytes(buf)
