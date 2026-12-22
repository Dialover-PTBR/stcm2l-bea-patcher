"""Nintendo Switch BFFNT v4.1 inspector for DIABOLIK LOVERS GRAND EDITION (T-0004)."""

from __future__ import annotations

import struct
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import zstandard as zstd

PTBR_CHECK_CHARS = "áàâãéêíóôõúüçÁÀÂÃÉÊÍÓÔÕÚÜÇ…“”—–‘’ºª"
PTBR_REQUIRED_CHARS = "áàâãéêíóôõúüçÁÀÂÃÉÊÍÓÔÕÚÜÇ…“”—"


def extract_bffnt_from_bea(bea_path: Path) -> bytes:
    """Read and Zstd-decompress font/main.bffnt from Archive/font.nxonnx32.bea."""
    data = bea_path.read_bytes()
    if data[:4] != b"SCNE":
        raise ValueError(f"Expected SCNE magic in {bea_path}, got {data[:4]!r}")
    asset_count, asset_array_off, _ = struct.unpack_from("<QQQ", data, 0x20)
    for i in range(asset_count):
        asst_off = struct.unpack_from("<Q", data, asset_array_off + i * 8)[0]
        if data[asst_off : asst_off + 4] != b"ASST":
            raise ValueError(f"Expected ASST at {asst_off:#x}")
        _comp_flag, _align, comp_size = struct.unpack_from("<HHI", data, asst_off + 0x10)
        uncomp_size, data_off, name_off = struct.unpack_from("<QQQ", data, asst_off + 0x18)
        name_len = struct.unpack_from("<H", data, name_off)[0]
        name = data[name_off + 2 : name_off + 2 + name_len].decode("utf-8", errors="replace")
        if name.endswith(".bffnt"):
            raw = data[data_off : data_off + comp_size]
            if raw[:4] == b"\x28\xb5\x2f\xfd":
                return zstd.ZstdDecompressor().decompress(raw, max_output_size=uncomp_size)
            return raw
    raise FileNotFoundError(f"No .bffnt asset found in {bea_path}")


@dataclass
class BffntInfo:
    version: int
    file_size: int
    block_count: int
    finf: dict[str, Any]
    tglp: dict[str, Any]
    cwdh: dict[int, tuple[int, int, int]]  # glyph_idx -> (left, glyph_width, char_width)
    cmap: dict[int, int]  # codepoint -> glyph_idx
    cmap_blocks: list[dict[str, Any]]
    bntx_info: dict[str, Any]


def parse_bntx_summary(bntx: bytes) -> dict[str, Any]:
    """Extract basic BNTX header & BRTI texture format info."""
    if bntx[:4] != b"BNTX":
        return {"present": False}
    # Find BRTI block
    brti_off = bntx.find(b"BRTI")
    info: dict[str, Any] = {"present": True, "platform": bntx[0x20:0x24].decode("ascii", "replace")}
    if brti_off != -1:
        # BRTI layout (Switch BNTX):
        # +0x00: "BRTI" (4), +0x04: size (4), +0x08: size64 (8)
        # +0x10: flags(1), dim(1), tile_mode(2), swizzle(2), mip_count(2)
        # +0x18: multisample(4), format(4), gpu_access(4), width(4), height(4), depth(4), array_len(4)
        flags, dim, tile_mode, swizzle, mip_count = struct.unpack_from("<BBHHH", bntx, brti_off + 0x10)
        _ms, fmt, _access, width, height, depth, array_len = struct.unpack_from("<IIIIIII", bntx, brti_off + 0x18)
        info.update(
            {
                "brti_offset": brti_off,
                "dim": dim,
                "tile_mode": tile_mode,
                "mip_count": mip_count,
                "format_hex": f"0x{fmt:08x}",
                "width": width,
                "height": height,
                "depth": depth,
                "array_len": array_len,
            }
        )
    return info


def parse_bffnt(data: bytes) -> BffntInfo:
    """Parse Nintendo Switch BFFNT v4.1 (FFNT/FINF/TGLP/CWDH/CMAP)."""
    if data[:4] != b"FFNT":
        raise ValueError(f"Expected FFNT magic, got {data[:4]!r}")
    bom, header_size, version, file_size, block_count, _pad = struct.unpack_from("<HHIIHH", data, 4)
    if bom != 0xFEFF:
        raise ValueError(f"Unsupported BOM: {bom:#x}")

    # FINF
    finf_off = header_size
    if data[finf_off : finf_off + 4] != b"FINF":
        raise ValueError(f"Expected FINF at {finf_off:#x}")
    (
        finf_size,
        font_type,
        height,
        width,
        ascent,
        line_feed,
        alter_char_index,
        default_left,
        default_glyph_width,
        default_char_width,
        encoding,
        tglp_body_off,
        cwdh_body_off,
        cmap_body_off,
    ) = struct.unpack_from("<IBBBBHHbBBBIII", data, finf_off + 4)

    finf = {
        "font_type": font_type,
        "height": height,
        "width": width,
        "ascent": ascent,
        "line_feed": line_feed,
        "alter_char_index": alter_char_index,
        "default_left": default_left,
        "default_glyph_width": default_glyph_width,
        "default_char_width": default_char_width,
        "encoding": encoding,  # 0=UTF8, 1=UTF16, 2=SJIS, 3=CP1252
        "tglp_body_off": tglp_body_off,
        "cwdh_body_off": cwdh_body_off,
        "cmap_body_off": cmap_body_off,
    }

    # TGLP
    tglp_hdr = tglp_body_off - 8
    if data[tglp_hdr : tglp_hdr + 4] != b"TGLP":
        raise ValueError(f"Expected TGLP at {tglp_hdr:#x}")
    tglp_size = struct.unpack_from("<I", data, tglp_hdr + 4)[0]
    (
        cell_width,
        cell_height,
        sheet_count,
        max_char_width,
        sheet_size,
        baseline_pos,
        sheet_format,
        cells_per_row,
        cells_per_col,
        sheet_width,
        sheet_height,
        sheet_data_off,
    ) = struct.unpack_from("<BBBBIHHHHHHI", data, tglp_body_off)
    tglp = {
        "size": tglp_size,
        "cell_width": cell_width,
        "cell_height": cell_height,
        "sheet_count": sheet_count,
        "max_char_width": max_char_width,
        "sheet_size": sheet_size,
        "baseline_pos": baseline_pos,
        "sheet_format": sheet_format,
        "cells_per_row": cells_per_row,
        "cells_per_col": cells_per_col,
        "sheet_width": sheet_width,
        "sheet_height": sheet_height,
        "sheet_data_off": sheet_data_off,
        "max_glyph_slots": sheet_count * cells_per_row * cells_per_col,
    }
    bntx_info = parse_bntx_summary(data[sheet_data_off : tglp_hdr + tglp_size])

    # CWDH linked list
    cwdh: dict[int, tuple[int, int, int]] = {}
    cur = cwdh_body_off
    while cur:
        hdr = cur - 8
        if data[hdr : hdr + 4] != b"CWDH":
            raise ValueError(f"Expected CWDH at {hdr:#x}")
        start_idx, end_idx, next_off = struct.unpack_from("<HHI", data, cur)
        pos = cur + 8
        for idx in range(start_idx, end_idx + 1):
            left, gw, cw = struct.unpack_from("<bBB", data, pos)
            cwdh[idx] = (left, gw, cw)
            pos += 3
        cur = next_off

    # CMAP linked list
    cmap: dict[int, int] = {}
    cmap_blocks: list[dict[str, Any]] = []
    cur = cmap_body_off
    while cur:
        hdr = cur - 8
        if data[hdr : hdr + 4] != b"CMAP":
            raise ValueError(f"Expected CMAP at {hdr:#x}")
        # BFFNT v4.1 uses uint32 code_begin, uint32 code_end, uint16 mapping_method, uint16 pad, uint32 next_off
        code_begin, code_end, method, _pad, next_off = struct.unpack_from("<IIHHI", data, cur)
        body = cur + 16
        count = 0
        if method == 0:  # Direct
            base_idx = struct.unpack_from("<H", data, body)[0]
            for cp in range(code_begin, code_end + 1):
                cmap[cp] = base_idx + (cp - code_begin)
                count += 1
        elif method == 1:  # Table
            n = code_end - code_begin + 1
            for i in range(n):
                gidx = struct.unpack_from("<H", data, body + i * 2)[0]
                if gidx != 0xFFFF:
                    cmap[code_begin + i] = gidx
                    count += 1
        elif method == 2:  # Scan (BFFNT v4.1: uint32 count + (uint32 codepoint, uint16 glyph_idx, uint16 pad))
            n = struct.unpack_from("<I", data, body)[0]
            pos = body + 4
            for _ in range(n):
                cp, gidx, _gpad = struct.unpack_from("<IHH", data, pos)
                cmap[cp] = gidx
                count += 1
                pos += 8
        else:
            raise ValueError(f"Unknown CMAP mapping method {method} at {hdr:#x}")
        cmap_blocks.append(
            {
                "offset": hdr,
                "code_begin": code_begin,
                "code_end": code_end,
                "method": method,
                "mapped_count": count,
            }
        )
        cur = next_off

    return BffntInfo(
        version=version,
        file_size=file_size,
        block_count=block_count,
        finf=finf,
        tglp=tglp,
        cwdh=cwdh,
        cmap=cmap,
        cmap_blocks=cmap_blocks,
        bntx_info=bntx_info,
    )


def main() -> int:
    bea_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("work/dump/romfs/Archive/font.nxonnx32.bea")
    raw = extract_bffnt_from_bea(bea_path)
    info = parse_bffnt(raw)

    enc_names = {0: "UTF-8", 1: "UTF-16 (Unicode)", 2: "Shift-JIS", 3: "CP1252"}
    print(f"=== font/main.bffnt ({info.file_size:,} bytes, version=0x{info.version:08x}, blocks={info.block_count}) ===")
    print("FINF:", info.finf)
    print(f"  Encoding: {info.finf['encoding']} ({enc_names.get(info.finf['encoding'], 'unknown')})")
    print("TGLP:", info.tglp)
    print("BNTX:", info.bntx_info)
    print(f"CWDH: {len(info.cwdh)} glyphs (max_glyph_slots={info.tglp['max_glyph_slots']})")
    cw_vals = Counter(v[2] for v in info.cwdh.values())
    is_prop = len(cw_vals) > 1
    print(f"  Proportional: {is_prop} | Distinct char_widths: {len(cw_vals)} | Top widths: {cw_vals.most_common(8)}")

    print(f"\nCMAP: {len(info.cmap_blocks)} blocks, {len(info.cmap)} mapped codepoints")
    for b in info.cmap_blocks:
        print(
            f"  @{b['offset']:#08x} method={b['method']} "
            f"U+{b['code_begin']:04X}..U+{b['code_end']:04X} ({b['mapped_count']} mapped)"
        )

    print("\n=== Width samples (ASCII / JP / PT-BR) ===")
    for ch in ["W", "M", "A", "a", "i", "l", " ", "あ", "漢", "…", "—", "“", "”", "á", "é", "ç", "ã", "Á", "É"]:
        cp = ord(ch)
        if cp in info.cmap:
            gidx = info.cmap[cp]
            w = info.cwdh.get(gidx)
            print(f"  U+{cp:04X} {ch!r:4s} -> glyph={gidx:4d} cwdh(left,gw,cw)={w}")
        else:
            print(f"  U+{cp:04X} {ch!r:4s} -> AUSENTE")

    print("\n=== PT-BR character coverage ===")
    present = []
    missing = []
    for ch in PTBR_CHECK_CHARS:
        cp = ord(ch)
        if cp in info.cmap:
            gidx = info.cmap[cp]
            present.append((ch, cp, gidx, info.cwdh.get(gidx)))
        else:
            missing.append((ch, cp))
    print(f"Checked {len(PTBR_CHECK_CHARS)} chars | Present: {len(present)} | Missing: {len(missing)}")
    print("  Present:", "".join(x[0] for x in present))
    print("  Missing:", "".join(x[0] for x in missing))
    for ch, cp, gidx, w in present:
        print(f"    OK  U+{cp:04X} {ch!r} glyph={gidx} cwdh={w}")
    for ch, cp in missing:
        print(f"    NO  U+{cp:04X} {ch!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
