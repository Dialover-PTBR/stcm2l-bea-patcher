"""Binary format codecs (read + rebuild) for DIABOLIK LOVERS GRAND EDITION (Switch).

Covers:
  - CRIWare CRILAYLA compression / decompression
  - CRIWare CPK container (@UTF header/TOC/ETOC)
  - Nintendo Bezel Engine Archive (.nxonnx32.bea: SCNE / ASST / Zstd)
  - Idea Factory / Otomate STCM2L script binaries (with full pointer relocation)
  - Bezel Engine static/*.bin (BIN_ columnar CP932 string tables)
  - Bezel Engine Lua 5.2 bytecode (BZLA / LuaR constant pool)

All functions operate on bytes/Paths and contain zero copyrighted game data.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import zstandard as zstd

# ============================================================================
# 1. CRIWare CRILAYLA compression / decompression
# ============================================================================

CRILAYLA_MAGIC = b"CRILAYLA"
CRILAYLA_RAW_HEADER = 0x100
_VLE_BITS = (2, 3, 5, 8)
_VLE_MAX = tuple((1 << b) - 1 for b in _VLE_BITS)


def decompress_crilayla(data: bytes) -> bytes:
    """Decompress a CRIWare CRILAYLA payload."""
    if data[:8] != CRILAYLA_MAGIC:
        return data
    uncomp_size, header_offset = struct.unpack_from("<II", data, 8)
    raw_header = data[16 + header_offset : 16 + header_offset + CRILAYLA_RAW_HEADER]
    if len(raw_header) != CRILAYLA_RAW_HEADER:
        raise ValueError("Truncated CRILAYLA raw header")

    out = bytearray(uncomp_size + CRILAYLA_RAW_HEADER)
    out[:CRILAYLA_RAW_HEADER] = raw_header

    in_end = 16 + header_offset - 1
    bit_pool = 0
    bits_left = 0

    def get_bits(n: int) -> int:
        nonlocal in_end, bit_pool, bits_left
        res = 0
        while n > 0:
            if bits_left == 0:
                bit_pool = data[in_end]
                in_end -= 1
                bits_left = 8
            take = n if n < bits_left else bits_left
            res = (res << take) | ((bit_pool >> (bits_left - take)) & ((1 << take) - 1))
            bits_left -= take
            n -= take
        return res

    written = 0
    base = CRILAYLA_RAW_HEADER + uncomp_size - 1
    while written < uncomp_size:
        if get_bits(1) == 1:
            back_off = get_bits(13) + 3
            length = 3
            for blen, bmax in zip(_VLE_BITS, _VLE_MAX):
                v = get_bits(blen)
                length += v
                if v != bmax:
                    break
            else:
                while True:
                    v = get_bits(8)
                    length += v
                    if v != 255:
                        break
            for _ in range(length):
                dst_idx = base - written
                out[dst_idx] = out[dst_idx + back_off]
                written += 1
        else:
            out[base - written] = get_bits(8)
            written += 1
    return bytes(out)


def compress_crilayla(data: bytes) -> bytes:
    """Compress raw bytes into CRIWare CRILAYLA format.

    If `len(data) <= 0x100`, returns `data` unchanged (CPK stores small entries raw).
    Uses a hash-chain LZ77 matcher over the reversed payload so decompression is
    guaranteed exact (`decompress_crilayla(compress_crilayla(x)) == x`).
    """
    if len(data) <= CRILAYLA_RAW_HEADER:
        return data

    raw_header = data[:CRILAYLA_RAW_HEADER]
    rev = data[CRILAYLA_RAW_HEADER:][::-1]
    n = len(rev)

    out_bytes = bytearray()
    bit_buf = 0
    bit_cnt = 0

    def put_bits(val: int, count: int) -> None:
        nonlocal bit_buf, bit_cnt
        bit_buf = (bit_buf << count) | (val & ((1 << count) - 1))
        bit_cnt += count
        while bit_cnt >= 8:
            bit_cnt -= 8
            out_bytes.append((bit_buf >> bit_cnt) & 0xFF)
            bit_buf &= (1 << bit_cnt) - 1

    # Hash table mapping 3-byte key -> list of recent positions (up to window 8194)
    buckets: dict[bytes, list[int]] = {}
    max_window = 8194  # 3 + 0x1FFF
    max_chain = 24
    p = 0
    while p < n:
        best_len = 0
        best_off = 0
        if p >= 3 and p + 3 <= n:
            key = rev[p : p + 3]
            cand_list = buckets.get(key)
            if cand_list:
                # Search from most recent backwards
                min_pos = p - max_window
                max_pos = p - 3
                checked = 0
                for prev in reversed(cand_list):
                    if prev < min_pos:
                        break
                    if prev > max_pos:
                        continue
                    checked += 1
                    if checked > max_chain:
                        break
                    # Quick check on best_len byte first
                    if best_len >= 3 and p + best_len < n and rev[prev + best_len] != rev[p + best_len]:
                        continue
                    mlen = 3
                    limit = min(n - p, 4096)
                    # Note: self-overlapping matches (prev + mlen >= p) are valid in CRILAYLA!
                    while mlen < limit and rev[prev + mlen] == rev[p + mlen]:
                        mlen += 1
                    if mlen > best_len:
                        best_len = mlen
                        best_off = p - prev
                        if best_len >= 256:
                            break
        if best_len >= 3:
            put_bits(1, 1)
            put_bits(best_off - 3, 13)
            rem = best_len - 3
            for blen, bmax in zip(_VLE_BITS, _VLE_MAX):
                if rem >= bmax:
                    put_bits(bmax, blen)
                    rem -= bmax
                else:
                    put_bits(rem, blen)
                    rem = -1
                    break
            if rem >= 0:
                while rem >= 255:
                    put_bits(255, 8)
                    rem -= 255
                put_bits(rem, 8)
            # Update hash buckets for skipped positions (sample first few for speed)
            end_upd = min(p + best_len, n - 2)
            for q in range(p, min(end_upd, p + 8)):
                k = rev[q : q + 3]
                lst = buckets.get(k)
                if lst is None:
                    buckets[k] = [q]
                else:
                    lst.append(q)
                    if len(lst) > 64:
                        del lst[:32]
            p += best_len
        else:
            put_bits(0, 1)
            put_bits(rev[p], 8)
            if p + 3 <= n:
                k = rev[p : p + 3]
                lst = buckets.get(k)
                if lst is None:
                    buckets[k] = [p]
                else:
                    lst.append(p)
                    if len(lst) > 64:
                        del lst[:32]
            p += 1

    if bit_cnt > 0:
        out_bytes.append((bit_buf << (8 - bit_cnt)) & 0xFF)

    comp_body = bytes(out_bytes[::-1])
    header_offset = len(comp_body)
    return CRILAYLA_MAGIC + struct.pack("<II", n, header_offset) + comp_body + raw_header


# ============================================================================
# 2. CRIWare @UTF table & CPK container (read + byte-identical rebuild)
# ============================================================================

_UTF_TYPE_FMT: dict[int, tuple[str, int]] = {
    0: (">B", 1),
    1: (">b", 1),
    2: (">H", 2),
    3: (">h", 2),
    4: (">I", 4),
    5: (">i", 4),
    6: (">Q", 8),
    7: (">q", 8),
    8: (">f", 4),
    9: (">d", 8),
}


def _xor_utf(buf: bytes) -> bytes:
    m = 0x655F
    out = bytearray(len(buf))
    for i, b in enumerate(buf):
        out[i] = b ^ (m & 0xFF)
        m = (m * 0x4115) & 0xFFFFFFFF
    return bytes(out)


@dataclass
class UtfColumn:
    name: str
    storage: int
    dtype: int
    const_val: Any
    const_pos: int  # offset in decrypted table if storage == 0x30
    row_rel_off: int  # offset within row if storage == 0x50


class UtfTable:
    """Mutable CRI @UTF table supporting exact in-place numeric patching."""

    def __init__(self, raw: bytes) -> None:
        self.encrypted = raw[:4] != b"@UTF"
        self.buf = bytearray(_xor_utf(raw) if self.encrypted else raw)
        if self.buf[:4] != b"@UTF":
            raise ValueError(f"Expected @UTF magic, got {bytes(self.buf[:4])!r}")

        self.table_size = struct.unpack_from(">I", self.buf, 4)[0]
        (
            rows_offset,
            strings_offset,
            data_offset,
            _table_name_off,
            num_columns,
            self.row_length,
            self.num_rows,
        ) = struct.unpack_from(">IIIIHHI", self.buf, 8)
        self.rows_base = 8 + rows_offset
        self.strings_base = 8 + strings_offset
        self.data_base = 8 + data_offset

        self.columns: list[UtfColumn] = []
        self.col_by_name: dict[str, UtfColumn] = {}
        pos = 32
        row_rel = 0
        for _ in range(num_columns):
            flags = self.buf[pos]
            pos += 1
            name_off = struct.unpack_from(">I", self.buf, pos)[0]
            pos += 4
            name = self._read_cstr(name_off)
            storage = flags & 0xF0
            dtype = flags & 0x0F
            const_val = None
            const_pos = -1
            col_row_off = -1
            if storage == 0x30:
                const_pos = pos
                const_val, pos = self._read_typed(dtype, pos)
            elif storage == 0x50:
                col_row_off = row_rel
                row_rel += self._type_size(dtype)
            col = UtfColumn(name, storage, dtype, const_val, const_pos, col_row_off)
            self.columns.append(col)
            self.col_by_name[name] = col

    def _read_cstr(self, off: int) -> str:
        end = self.buf.index(b"\x00", self.strings_base + off)
        return bytes(self.buf[self.strings_base + off : end]).decode("shift_jis", errors="replace")

    @staticmethod
    def _type_size(dtype: int) -> int:
        if dtype in _UTF_TYPE_FMT:
            return _UTF_TYPE_FMT[dtype][1]
        if dtype == 10:
            return 4
        if dtype == 11:
            return 8
        raise ValueError(f"Unknown @UTF dtype {dtype}")

    def _read_typed(self, dtype: int, pos: int) -> tuple[Any, int]:
        if dtype in _UTF_TYPE_FMT:
            fmt, sz = _UTF_TYPE_FMT[dtype]
            return struct.unpack_from(fmt, self.buf, pos)[0], pos + sz
        if dtype == 10:
            soff = struct.unpack_from(">I", self.buf, pos)[0]
            return self._read_cstr(soff), pos + 4
        if dtype == 11:
            doff, dlen = struct.unpack_from(">II", self.buf, pos)
            return bytes(self.buf[self.data_base + doff : self.data_base + doff + dlen]), pos + 8
        raise ValueError(f"Unknown @UTF dtype {dtype}")

    def rows(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in range(self.num_rows):
            row: dict[str, Any] = {}
            rbase = self.rows_base + r * self.row_length
            for col in self.columns:
                if col.storage == 0x10:
                    row[col.name] = None
                elif col.storage == 0x30:
                    row[col.name] = col.const_val
                elif col.storage == 0x50:
                    val, _ = self._read_typed(col.dtype, rbase + col.row_rel_off)
                    row[col.name] = val
                else:
                    row[col.name] = None
            out.append(row)
        return out

    def set_value(self, row_idx: int, col_name: str, value: int) -> None:
        col = self.col_by_name.get(col_name)
        if col is None or col.storage == 0x10:
            return
        if col.dtype not in _UTF_TYPE_FMT:
            raise ValueError(f"Column {col_name!r} is not numeric (dtype={col.dtype})")
        fmt, _ = _UTF_TYPE_FMT[col.dtype]
        if col.storage == 0x30:
            struct.pack_into(fmt, self.buf, col.const_pos, value)
            col.const_val = value
        elif col.storage == 0x50:
            pos = self.rows_base + row_idx * self.row_length + col.row_rel_off
            struct.pack_into(fmt, self.buf, pos, value)

    def to_bytes(self) -> bytes:
        raw = bytes(self.buf)
        return _xor_utf(raw) if self.encrypted else raw


@dataclass
class CpkEntry:
    index: int
    path: str
    offset: int
    file_size: int
    extract_size: int
    file_id: int | None


@dataclass
class CpkArchive:
    raw_header_prefix: bytes  # 0..0x10
    header_table: UtfTable
    header_trailing: bytes  # after CPK header @UTF up to TocOffset
    toc_prefix: bytes  # 16 bytes ("TOC " + unk + size)
    toc_table: UtfTable
    between_toc_and_content: bytes
    etoc_bytes: bytes  # raw ETOC chunk (starting with b"ETOC") or b""
    content_offset: int
    base_offset: int
    align: int
    entries: list[CpkEntry]


def parse_cpk(data: bytes) -> CpkArchive:
    """Parse a CPK archive into a mutable representation for extraction and byte-identical rebuild."""
    if data[:4] != b"CPK ":
        raise ValueError(f"Not a CPK file: {data[:4]!r}")
    _unk, hdr_size = struct.unpack_from("<IQ", data, 4)
    hdr_table = UtfTable(data[16 : 16 + hdr_size])
    hdr = hdr_table.rows()[0]

    toc_offset = hdr.get("TocOffset") or 0
    toc_size = hdr.get("TocSize") or 0
    content_offset = hdr.get("ContentOffset") or 0
    etoc_offset = hdr.get("EtocOffset") or 0
    etoc_size = hdr.get("EtocSize") or 0
    align = hdr.get("Align") or 2048
    base_offset = min(content_offset, toc_offset) if toc_offset else content_offset

    if not toc_offset or not toc_size:
        raise ValueError("CPK has no TOC section")
    if data[toc_offset : toc_offset + 4] != b"TOC ":
        raise ValueError(f"Expected TOC magic at {toc_offset:#x}")
    _tu, tsz = struct.unpack_from("<IQ", data, toc_offset + 4)
    toc_table = UtfTable(data[toc_offset + 16 : toc_offset + 16 + tsz])

    entries: list[CpkEntry] = []
    for idx, row in enumerate(toc_table.rows()):
        dir_name = row.get("DirName") or ""
        file_name = row.get("FileName") or ""
        full_name = f"{dir_name}/{file_name}" if dir_name else file_name
        entries.append(
            CpkEntry(
                index=idx,
                path=full_name,
                offset=base_offset + (row.get("FileOffset") or 0),
                file_size=row.get("FileSize") or 0,
                extract_size=row.get("ExtractSize") or 0,
                file_id=row.get("ID"),
            )
        )

    header_trailing = data[16 + hdr_size : toc_offset]
    between = data[toc_offset + 16 + tsz : content_offset]
    etoc_bytes = data[etoc_offset:] if etoc_offset else b""
    return CpkArchive(
        raw_header_prefix=data[:16],
        header_table=hdr_table,
        header_trailing=header_trailing,
        toc_prefix=data[toc_offset : toc_offset + 16],
        toc_table=toc_table,
        between_toc_and_content=between,
        etoc_bytes=etoc_bytes,
        content_offset=content_offset,
        base_offset=base_offset,
        align=align,
        entries=entries,
    )


def read_cpk_entry_raw(cpk_data: bytes, entry: CpkEntry) -> bytes:
    return cpk_data[entry.offset : entry.offset + entry.file_size]


def read_cpk_entry(cpk_data: bytes, entry: CpkEntry) -> bytes:
    raw = read_cpk_entry_raw(cpk_data, entry)
    if raw[:8] == CRILAYLA_MAGIC:
        return decompress_crilayla(raw)
    return raw


def _align_up(val: int, align: int) -> int:
    if align <= 1:
        return val
    rem = val % align
    return val if rem == 0 else val + (align - rem)


def rebuild_cpk(
    orig_cpk_data: bytes,
    replacements: dict[str, bytes] | None = None,
    compress_modified: bool = True,
) -> bytes:
    """Rebuild a CPK archive with optional uncompressed payload replacements.

    Entries not present in `replacements` (or whose replacement bytes equal the
    original decompressed bytes) reuse their exact original compressed stream,
    guaranteeing 100% byte-identical output when nothing changes.
    """
    replacements = replacements or {}
    arc = parse_cpk(orig_cpk_data)

    # Preserve exact physical layout order (sorted by original offset)
    ordered = sorted(arc.entries, key=lambda e: e.offset)
    content_buf = bytearray()
    cur_off = arc.content_offset
    sum_file_size = 0
    sum_extract_size = 0

    for entry in ordered:
        orig_raw = read_cpk_entry_raw(orig_cpk_data, entry)
        new_uncomp = replacements.get(entry.path)
        if new_uncomp is not None:
            orig_uncomp = decompress_crilayla(orig_raw) if orig_raw[:8] == CRILAYLA_MAGIC else orig_raw
            if new_uncomp == orig_uncomp:
                stored = orig_raw
                ext_size = entry.extract_size
            else:
                if compress_modified and len(new_uncomp) > CRILAYLA_RAW_HEADER:
                    comp = compress_crilayla(new_uncomp)
                    stored = comp if len(comp) < len(new_uncomp) else new_uncomp
                else:
                    stored = new_uncomp
                ext_size = len(new_uncomp)
        else:
            stored = orig_raw
            ext_size = entry.extract_size

        file_size = len(stored)
        arc.toc_table.set_value(entry.index, "FileOffset", cur_off - arc.base_offset)
        arc.toc_table.set_value(entry.index, "FileSize", file_size)
        arc.toc_table.set_value(entry.index, "ExtractSize", ext_size)

        content_buf += stored
        cur_off += file_size
        next_off = _align_up(cur_off, arc.align)
        if next_off > cur_off:
            content_buf += b"\x00" * (next_off - cur_off)
            cur_off = next_off

        sum_file_size += file_size
        sum_extract_size += ext_size

    content_size = cur_off - arc.content_offset
    arc.header_table.set_value(0, "ContentSize", content_size)
    if arc.etoc_bytes:
        arc.header_table.set_value(0, "EtocOffset", cur_off)
    arc.header_table.set_value(0, "EnabledDataSize", sum_file_size + sum_extract_size)
    arc.header_table.set_value(0, "EnabledPackedSize", 2 * sum_extract_size)

    return (
        arc.raw_header_prefix
        + arc.header_table.to_bytes()
        + arc.header_trailing
        + arc.toc_prefix
        + arc.toc_table.to_bytes()
        + arc.between_toc_and_content
        + bytes(content_buf)
        + arc.etoc_bytes
    )


# ============================================================================
# 3. Bezel Engine Archive (.nxonnx32.bea: SCNE / ASST / Zstd)
# ============================================================================

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


@dataclass
class BeaEntry:
    index: int
    asst_off: int
    name: str
    comp_flag: int
    align: int
    comp_size: int
    uncomp_size: int
    data_off: int


def parse_bea(data: bytes) -> list[BeaEntry]:
    """Parse SCNE/ASST entries from a Bezel Engine .bea archive."""
    if data[:4] != b"SCNE":
        raise ValueError(f"Not a SCNE/BEA file: {data[:4]!r}")
    asset_count, asset_array_off, _dict_off = struct.unpack_from("<QQQ", data, 0x20)
    entries: list[BeaEntry] = []
    pos = asset_array_off
    for idx in range(asset_count):
        asst_off = struct.unpack_from("<Q", data, pos)[0]
        pos += 8
        if data[asst_off : asst_off + 4] != b"ASST":
            raise ValueError(f"Expected ASST at {asst_off:#x}, got {data[asst_off:asst_off+4]!r}")
        comp_flag, align, comp_size = struct.unpack_from("<HHI", data, asst_off + 0x10)
        uncomp_size, data_off, name_off = struct.unpack_from("<QQQ", data, asst_off + 0x18)
        name_len = struct.unpack_from("<H", data, name_off)[0]
        name = data[name_off + 2 : name_off + 2 + name_len].decode("utf-8", errors="replace")
        entries.append(
            BeaEntry(
                index=idx,
                asst_off=asst_off,
                name=name,
                comp_flag=comp_flag,
                align=align,
                comp_size=comp_size,
                uncomp_size=uncomp_size,
                data_off=data_off,
            )
        )
    return entries


def extract_bea_entry_bytes(bea_data: bytes, entry: BeaEntry) -> bytes:
    raw = bea_data[entry.data_off : entry.data_off + entry.comp_size]
    if raw[:4] == ZSTD_MAGIC:
        dctx = zstd.ZstdDecompressor()
        return dctx.decompress(raw, max_output_size=entry.uncomp_size or 64 * 1024 * 1024)
    return raw


def rebuild_bea(
    orig_bea_data: bytes,
    replacements: dict[str, bytes] | None = None,
    zstd_level: int = 9,
    zstd_window_log: int = 21,
) -> bytes:
    """Rebuild a Bezel Engine .bea archive with optional uncompressed asset replacements.

    Unchanged assets preserve their exact original compressed stream (100% byte-identical).
    Modified assets are compressed with Zstandard (`window_log=21` matching Switch Bezel
    Engine's `0x58` 2 MiB Window Descriptor) and packed with the engine's exact 1-null-byte
    + 16-byte alignment rule while updating `ASST.{comp_size, uncomp_size, data_off}`.
    """
    replacements = replacements or {}
    entries = parse_bea(orig_bea_data)
    if not entries:
        return orig_bea_data

    ordered = sorted(entries, key=lambda e: e.data_off)
    first_data_off = ordered[0].data_off
    header_part = bytearray(orig_bea_data[:first_data_off])

    cparams = zstd.ZstdCompressionParameters.from_level(zstd_level, window_log=zstd_window_log)
    cctx = zstd.ZstdCompressor(compression_params=cparams)

    data_part = bytearray()
    cur_off = first_data_off

    for idx, entry in enumerate(ordered):
        orig_comp = orig_bea_data[entry.data_off : entry.data_off + entry.comp_size]
        new_uncomp = replacements.get(entry.name)
        if new_uncomp is not None:
            orig_uncomp = extract_bea_entry_bytes(orig_bea_data, entry)
            if new_uncomp == orig_uncomp:
                stored = orig_comp
                uncomp_size = entry.uncomp_size
            else:
                if entry.comp_flag == 2 or orig_comp[:4] == ZSTD_MAGIC:
                    stored = cctx.compress(new_uncomp)
                else:
                    stored = new_uncomp
                uncomp_size = len(new_uncomp)
        else:
            stored = orig_comp
            uncomp_size = entry.uncomp_size

        struct.pack_into("<I", header_part, entry.asst_off + 0x14, len(stored))
        struct.pack_into("<Q", header_part, entry.asst_off + 0x18, uncomp_size)
        struct.pack_into("<Q", header_part, entry.asst_off + 0x20, cur_off)

        data_part += stored
        cur_off += len(stored)
        # Bezel Engine places 1 trailing null byte after each asset; subsequent assets align to 16 bytes
        data_part += b"\x00"
        cur_off += 1
        if idx + 1 < len(ordered):
            aligned = _align_up(cur_off, 16)
            if aligned > cur_off:
                data_part += b"\x00" * (aligned - cur_off)
                cur_off = aligned

    return bytes(header_part) + bytes(data_part)


# ============================================================================
# 4. STCM2L script binaries (parse + extract + rebuild with full relocation)
# ============================================================================

STCM2L_CODE_MARKER = b"CODE_START_\x00"
STCM2L_EXPORT_MARKER = b"EXPORT_DATA\x00"
STCM2L_COLL_MARKER = b"COLLECTION_LINK\x00"

OP_TEXT_LINE = 0x04BA
OP_TEXT_FLUSH = 0x04BB
OP_SET_SPEAKER = 0x04BC
OP_JUMP_COND = 0x0003
OP_JUMP_UNCOND = 0x0006
PARAM_ADDR_TAG = 0xFFFFFF41


@dataclass
class Stcm2lInstruction:
    old_offset: int
    is_call: int
    opcode: int
    params: list[tuple[int, int, int]]
    raw_data: bytes  # inline data block after header+params
    block_size: int


@dataclass
class Stcm2lTextLine:
    line_index: int  # 0-based index across ALL 0x04ba instructions in the file
    insn_index: int
    box_index: int
    line_in_box: int
    lines_in_box: int
    speaker_id: int | None
    raw_bytes: bytes  # CP932 bytes stripped of trailing \x00


@dataclass
class Stcm2lFile:
    header: bytes  # 0x00..0x50
    global_section: bytes  # 0x50..code_start+12 (includes CODE_START_\0)
    instructions: list[Stcm2lInstruction]
    export_entries: list[tuple[int, bytes, int]]  # (u0, name32, target_addr)
    post_export_marker: bytes  # COLLECTION_LINK\0
    collection_tail: bytes  # 64 bytes (u32[1] == total file size)


def parse_stcm2l(data: bytes) -> Stcm2lFile:
    """Parse an STCM2L binary completely, verifying all section boundaries."""
    if not data.startswith(b"STCM2L"):
        raise ValueError("Not an STCM2L binary")
    cs_idx = data.find(STCM2L_CODE_MARKER)
    ed_idx = data.find(STCM2L_EXPORT_MARKER)
    if cs_idx == -1 or ed_idx == -1 or ed_idx <= cs_idx:
        raise ValueError("Missing CODE_START_ or EXPORT_DATA markers in STCM2L")

    export_off, export_cnt, _field28, coll_off = struct.unpack_from("<IIII", data, 0x20)
    if export_off != ed_idx + len(STCM2L_EXPORT_MARKER):
        raise ValueError(f"Unexpected STCM2L export_off {export_off:#x} != {ed_idx + 12:#x}")

    pos = cs_idx + len(STCM2L_CODE_MARKER)
    insns: list[Stcm2lInstruction] = []
    while pos < ed_idx:
        is_call, opcode, pcount, bsize = struct.unpack_from("<IIII", data, pos)
        if bsize < 16 + pcount * 12 or pos + bsize > ed_idx:
            raise ValueError(f"Invalid STCM2L instruction at {pos:#x} (bsize={bsize}, pcount={pcount})")
        params = [struct.unpack_from("<III", data, pos + 16 + i * 12) for i in range(pcount)]
        raw_data = data[pos + 16 + pcount * 12 : pos + bsize]
        insns.append(Stcm2lInstruction(pos, is_call, opcode, params, raw_data, bsize))
        pos += bsize

    exports: list[tuple[int, bytes, int]] = []
    for i in range(export_cnt):
        eoff = export_off + i * 40
        u0 = struct.unpack_from("<I", data, eoff)[0]
        name32 = data[eoff + 4 : eoff + 36]
        addr = struct.unpack_from("<I", data, eoff + 36)[0]
        exports.append((u0, name32, addr))

    exp_end = export_off + export_cnt * 40
    post_export_marker = data[exp_end:coll_off]
    collection_tail = data[coll_off:]

    return Stcm2lFile(
        header=data[:0x50],
        global_section=data[0x50 : cs_idx + len(STCM2L_CODE_MARKER)],
        instructions=insns,
        export_entries=exports,
        post_export_marker=post_export_marker,
        collection_tail=collection_tail,
    )


def _decode_stcm2l_chunk_bytes(raw_data: bytes) -> bytes:
    if len(raw_data) < 16:
        return b""
    _dtype, nwords, _one, _blen = struct.unpack_from("<IIII", raw_data, 0)
    return raw_data[16 : 16 + nwords * 4].rstrip(b"\x00")


def _encode_stcm2l_string_chunk(sbytes: bytes) -> bytes:
    """Encode CP932 bytes into an STCM2L inline string data chunk (4-byte padded, >=1 NUL)."""
    nwords = (len(sbytes) + 4) // 4
    blen = nwords * 4
    padded = sbytes + b"\x00" * (blen - len(sbytes))
    return struct.pack("<IIII", 0, nwords, 1, blen) + padded


def extract_stcm2l_lines(stcm: Stcm2lFile) -> list[Stcm2lTextLine]:
    """Extract all 0x04ba text lines with their speaker ID and dialogue box grouping."""
    raw_lines: list[tuple[int, int, int, int | None, bytes]] = []
    cur_speaker_id: int | None = None
    box_idx = 0
    line_idx = 0

    for insn_idx, ins in enumerate(stcm.instructions):
        if ins.is_call == 0 and ins.opcode == OP_SET_SPEAKER and ins.params:
            a = ins.params[0][0]
            data_start = ins.old_offset + 16 + len(ins.params) * 12
            if data_start <= a < ins.old_offset + ins.block_size:
                rel = a - data_start
                if rel + 20 <= len(ins.raw_data):
                    cur_speaker_id = struct.unpack_from("<I", ins.raw_data, rel + 16)[0]
        elif ins.is_call == 0 and ins.opcode == OP_TEXT_LINE:
            sbytes = _decode_stcm2l_chunk_bytes(ins.raw_data)
            raw_lines.append((line_idx, insn_idx, box_idx, cur_speaker_id, sbytes))
            line_idx += 1
        elif ins.is_call == 0 and ins.opcode == OP_TEXT_FLUSH:
            box_idx += 1

    # Count lines per box for translator context
    box_counts: dict[int, int] = {}
    for _, _, bidx, _, _ in raw_lines:
        box_counts[bidx] = box_counts.get(bidx, 0) + 1
    box_seen: dict[int, int] = {}

    out: list[Stcm2lTextLine] = []
    for lidx, insn_idx, bidx, sp_id, sbytes in raw_lines:
        box_seen[bidx] = box_seen.get(bidx, 0) + 1
        out.append(
            Stcm2lTextLine(
                line_index=lidx,
                insn_index=insn_idx,
                box_index=bidx,
                line_in_box=box_seen[bidx],
                lines_in_box=box_counts[bidx],
                speaker_id=sp_id,
                raw_bytes=sbytes,
            )
        )
    return out


def rebuild_stcm2l(
    stcm: Stcm2lFile,
    line_replacements: dict[int, bytes] | None = None,
) -> bytes:
    """Rebuild an STCM2L binary with optional CP932 byte replacements keyed by 0x04ba line_index.

    Relocates all instruction targets (call=1 opcodes, conditional/unconditional jumps,
    inline data pointers, EXPORT_DATA targets, header offsets, and COLLECTION_LINK file size).
    Produces 100% byte-identical output when `line_replacements` is empty or unchanged.
    """
    line_replacements = line_replacements or {}
    code_base = len(stcm.header) + len(stcm.global_section)

    # Pass 1: build new raw_data & block sizes, and compute old_offset -> new_offset map
    new_datas: list[bytes] = []
    new_offsets: list[int] = []
    addr_map: dict[int, int] = {}

    cur = code_base
    text_idx = 0
    for ins in stcm.instructions:
        addr_map[ins.old_offset] = cur
        new_offsets.append(cur)
        if ins.is_call == 0 and ins.opcode == OP_TEXT_LINE:
            if text_idx in line_replacements:
                ndata = _encode_stcm2l_string_chunk(line_replacements[text_idx])
            else:
                ndata = ins.raw_data
            text_idx += 1
        else:
            ndata = ins.raw_data
        new_datas.append(ndata)
        cur += 16 + len(ins.params) * 12 + len(ndata)

    new_ed_idx = cur
    new_export_off = new_ed_idx + len(STCM2L_EXPORT_MARKER)
    new_coll_off = new_export_off + len(stcm.export_entries) * 40 + len(stcm.post_export_marker)
    new_file_size = new_coll_off + len(stcm.collection_tail)

    # Pass 2: serialize relocated instructions
    code_buf = bytearray()
    for ins, new_off, ndata in zip(stcm.instructions, new_offsets, new_datas):
        new_op = ins.opcode
        if ins.is_call == 1:
            if new_op not in addr_map:
                raise ValueError(f"Unmapped STCM2L call target {new_op:#x} at {ins.old_offset:#x}")
            new_op = addr_map[new_op]

        pcount = len(ins.params)
        new_bsize = 16 + pcount * 12 + len(ndata)
        code_buf += struct.pack("<IIII", ins.is_call, new_op, pcount, new_bsize)

        old_data_start = ins.old_offset + 16 + pcount * 12
        old_data_end = ins.old_offset + ins.block_size
        new_data_start = new_off + 16 + pcount * 12

        for a, b, c in ins.params:
            na, nb, nc = a, b, c
            if old_data_start <= a < old_data_end:
                na = new_data_start + (a - old_data_start)
            elif ins.is_call == 0 and ins.opcode in (OP_JUMP_COND, OP_JUMP_UNCOND) and a == PARAM_ADDR_TAG:
                if b not in addr_map:
                    raise ValueError(f"Unmapped STCM2L jump target {b:#x} at {ins.old_offset:#x}")
                nb = addr_map[b]
            code_buf += struct.pack("<III", na, nb, nc)
        code_buf += ndata

    # Pass 3: header, EXPORT_DATA, COLLECTION_LINK
    hdr = bytearray(stcm.header)
    struct.pack_into("<I", hdr, 0x20, new_export_off)
    struct.pack_into("<I", hdr, 0x2C, new_coll_off)

    export_buf = bytearray(STCM2L_EXPORT_MARKER)
    for u0, name32, old_addr in stcm.export_entries:
        if old_addr not in addr_map:
            raise ValueError(f"Unmapped STCM2L export target {old_addr:#x}")
        export_buf += struct.pack("<I", u0) + name32 + struct.pack("<I", addr_map[old_addr])

    coll_tail = bytearray(stcm.collection_tail)
    if len(coll_tail) >= 8:
        struct.pack_into("<I", coll_tail, 4, new_file_size)

    return (
        bytes(hdr)
        + stcm.global_section
        + bytes(code_buf)
        + bytes(export_buf)
        + stcm.post_export_marker
        + bytes(coll_tail)
    )


# ============================================================================
# 5. Bezel Engine BIN_ static tables (speaker.bin, select.bin, bgm.bin, bg.bin)
# ============================================================================


@dataclass
class BinTable:
    unk1: int
    n_rows: int
    n_u16: int
    off1: int
    off2: int
    pool_off: int
    u16_values: tuple[int, ...]
    raw_strings: list[bytes]  # exact CP932 bytes (without trailing \x00), index 0 is schema

    @property
    def schema(self) -> str:
        return self.raw_strings[0].decode("ascii", errors="replace") if self.raw_strings else ""

    def string_col_slice(self, col_index: int) -> range:
        """Return string-table indices for the given 0-based 's' column."""
        start = 1 + col_index * self.n_rows
        return range(start, min(start + self.n_rows, len(self.raw_strings)))


def parse_bin_table(data: bytes) -> BinTable:
    """Parse a Bezel Engine BIN_ columnar string table."""
    if data[:4] != b"BIN_":
        raise ValueError(f"Not a BIN_ file: {data[:4]!r}")
    _magic, unk1, n_rows, n_u16, n_strs, off1, off2, pool_off = struct.unpack_from("<4sHHIIIII", data, 0)
    u16_values = struct.unpack_from(f"<{n_u16}H", data, off1)
    sec2 = struct.unpack_from(f"<{n_strs}I", data, off2)
    pool = data[pool_off:]
    raw_strings: list[bytes] = []
    for off in sec2:
        end = pool.index(b"\x00", off)
        raw_strings.append(pool[off:end])
    return BinTable(
        unk1=unk1,
        n_rows=n_rows,
        n_u16=n_u16,
        off1=off1,
        off2=off2,
        pool_off=pool_off,
        u16_values=u16_values,
        raw_strings=raw_strings,
    )


def rebuild_bin_table(
    table: BinTable,
    replacements: dict[int, bytes] | None = None,
) -> bytes:
    """Rebuild a BIN_ table with optional CP932 byte replacements keyed by string index."""
    replacements = replacements or {}
    n_strs = len(table.raw_strings)

    pool = bytearray()
    offsets: list[int] = []
    for idx, orig in enumerate(table.raw_strings):
        val = replacements.get(idx, orig)
        offsets.append(len(pool))
        pool += val + b"\x00"

    sec1_bytes = struct.pack(f"<{table.n_u16}H", *table.u16_values)
    # Preserve exact off2 alignment (28 + len(sec1) padded to off2)
    pad1 = b"\x00" * (table.off2 - (table.off1 + len(sec1_bytes)))
    sec2_bytes = struct.pack(f"<{n_strs}I", *offsets)
    pad2 = b"\x00" * (table.pool_off - (table.off2 + len(sec2_bytes)))

    header = struct.pack(
        "<4sHHIIIII",
        b"BIN_",
        table.unk1,
        table.n_rows,
        table.n_u16,
        n_strs,
        table.off1,
        table.off2,
        table.pool_off,
    )
    return header + sec1_bytes + pad1 + sec2_bytes + pad2 + bytes(pool)


# ============================================================================
# 6. Bezel Engine Lua 5.2 bytecode (BZLA / LuaR)
# ============================================================================

BZLA_MAGIC = b"BZLA"
LUAR_HEADER = b"\x1bLuaR\x00\x01\x04\x08\x04\x08\x00\x19\x93\r\n\x1a\n"


@dataclass
class LuaProto:
    linedefined: int
    lastlinedefined: int
    numparams: int
    is_vararg: int
    maxstacksize: int
    code_bytes: bytes  # ncode * 4
    constants: list[tuple[int, Any]]  # (type_tag, raw_val); tag 4 -> bytes | None (includes trailing \x00)
    protos: list[LuaProto] = field(default_factory=list)
    upvalues_bytes: bytes = b""  # nupval * 2
    source_str: bytes | None = None
    lineinfo_bytes: bytes = b""  # nline * 4
    locvars: list[tuple[bytes | None, int, int]] = field(default_factory=list)
    upvalue_names: list[bytes | None] = field(default_factory=list)


@dataclass
class LuaBytecode:
    bzla_prefix: bytes  # 20 bytes: b"BZLA" + 16-byte tag
    luar_header: bytes  # 18 bytes
    root: LuaProto


def _lua_read_str(buf: bytes, pos: int) -> tuple[bytes | None, int]:
    n = struct.unpack_from("<Q", buf, pos)[0]
    pos += 8
    if n == 0:
        return None, pos
    return buf[pos : pos + n], pos + n


def _lua_write_str(val: bytes | None) -> bytes:
    if val is None:
        return struct.pack("<Q", 0)
    return struct.pack("<Q", len(val)) + val


def _parse_lua_proto(buf: bytes, pos: int) -> tuple[LuaProto, int]:
    linedef, lastline = struct.unpack_from("<II", buf, pos)
    pos += 8
    numparams, is_vararg, maxstack = buf[pos], buf[pos + 1], buf[pos + 2]
    pos += 3

    ncode = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    code_bytes = buf[pos : pos + ncode * 4]
    pos += ncode * 4

    nconst = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    constants: list[tuple[int, Any]] = []
    for _ in range(nconst):
        tag = buf[pos]
        pos += 1
        if tag == 0:
            constants.append((0, None))
        elif tag == 1:
            constants.append((1, buf[pos]))
            pos += 1
        elif tag == 3:
            constants.append((3, buf[pos : pos + 8]))
            pos += 8
        elif tag == 4:
            sraw, pos = _lua_read_str(buf, pos)
            constants.append((4, sraw))
        else:
            raise ValueError(f"Unknown Lua 5.2 constant type {tag} at {pos - 1:#x}")

    nproto = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    protos: list[LuaProto] = []
    for _ in range(nproto):
        child, pos = _parse_lua_proto(buf, pos)
        protos.append(child)

    nupval = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    upvalues_bytes = buf[pos : pos + nupval * 2]
    pos += nupval * 2

    source_str, pos = _lua_read_str(buf, pos)

    nline = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    lineinfo_bytes = buf[pos : pos + nline * 4]
    pos += nline * 4

    nloc = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    locvars: list[tuple[bytes | None, int, int]] = []
    for _ in range(nloc):
        vname, pos = _lua_read_str(buf, pos)
        startpc, endpc = struct.unpack_from("<II", buf, pos)
        pos += 8
        locvars.append((vname, startpc, endpc))

    nupname = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    upvalue_names: list[bytes | None] = []
    for _ in range(nupname):
        uname, pos = _lua_read_str(buf, pos)
        upvalue_names.append(uname)

    return (
        LuaProto(
            linedefined=linedef,
            lastlinedefined=lastline,
            numparams=numparams,
            is_vararg=is_vararg,
            maxstacksize=maxstack,
            code_bytes=code_bytes,
            constants=constants,
            protos=protos,
            upvalues_bytes=upvalues_bytes,
            source_str=source_str,
            lineinfo_bytes=lineinfo_bytes,
            locvars=locvars,
            upvalue_names=upvalue_names,
        ),
        pos,
    )


def parse_lua_bytecode(data: bytes) -> LuaBytecode:
    """Parse a Bezel Engine BZLA + Lua 5.2 (LuaR) bytecode blob."""
    if data[:4] != BZLA_MAGIC:
        raise ValueError(f"Expected BZLA magic, got {data[:4]!r}")
    if data[20:38] != LUAR_HEADER:
        raise ValueError(f"Unexpected LuaR header: {data[20:38].hex()}")
    root, end_pos = _parse_lua_proto(data, 38)
    if end_pos != len(data):
        raise ValueError(f"Trailing bytes in LuaR bytecode: parsed {end_pos} != {len(data)}")
    return LuaBytecode(bzla_prefix=data[:20], luar_header=data[20:38], root=root)


def iter_lua_string_constants(bc: LuaBytecode) -> list[tuple[str, str]]:
    """Return list of `(const_path, utf8_text)` for all string constants in the bytecode."""
    out: list[tuple[str, str]] = []

    def walk(proto: LuaProto, pfx: str) -> None:
        for ci, (tag, val) in enumerate(proto.constants):
            if tag == 4 and val is not None:
                sb = val[:-1] if val.endswith(b"\x00") else val
                out.append((f"{pfx}.k[{ci}]", sb.decode("utf-8", errors="surrogateescape")))
        for pi, child in enumerate(proto.protos):
            walk(child, f"{pfx}.p[{pi}]")

    walk(bc.root, "root")
    return out


def rebuild_lua_bytecode(
    bc: LuaBytecode,
    replacements: dict[str, str] | None = None,
) -> bytes:
    """Rebuild BZLA + LuaR bytecode, replacing UTF-8 string constants keyed by const_path."""
    replacements = replacements or {}

    def serialize_proto(proto: LuaProto, pfx: str) -> bytes:
        out = bytearray()
        out += struct.pack(
            "<IIBBB",
            proto.linedefined,
            proto.lastlinedefined,
            proto.numparams,
            proto.is_vararg,
            proto.maxstacksize,
        )
        out += struct.pack("<I", len(proto.code_bytes) // 4)
        out += proto.code_bytes

        out += struct.pack("<I", len(proto.constants))
        for ci, (tag, val) in enumerate(proto.constants):
            out.append(tag)
            if tag == 0:
                pass
            elif tag == 1:
                out.append(val)
            elif tag == 3:
                out += val
            elif tag == 4:
                key = f"{pfx}.k[{ci}]"
                if key in replacements:
                    encoded = replacements[key].encode("utf-8") + b"\x00"
                    out += _lua_write_str(encoded)
                else:
                    out += _lua_write_str(val)
            else:
                raise ValueError(f"Unknown Lua constant tag {tag}")

        out += struct.pack("<I", len(proto.protos))
        for pi, child in enumerate(proto.protos):
            out += serialize_proto(child, f"{pfx}.p[{pi}]")

        out += struct.pack("<I", len(proto.upvalues_bytes) // 2)
        out += proto.upvalues_bytes
        out += _lua_write_str(proto.source_str)
        out += struct.pack("<I", len(proto.lineinfo_bytes) // 4)
        out += proto.lineinfo_bytes

        out += struct.pack("<I", len(proto.locvars))
        for vname, startpc, endpc in proto.locvars:
            out += _lua_write_str(vname)
            out += struct.pack("<II", startpc, endpc)

        out += struct.pack("<I", len(proto.upvalue_names))
        for uname in proto.upvalue_names:
            out += _lua_write_str(uname)
        return bytes(out)

    return bc.bzla_prefix + bc.luar_header + serialize_proto(bc.root, "root")
