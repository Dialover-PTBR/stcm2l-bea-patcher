"""Reproducible SARC + BFLYT (v0x08060000) txt1 layout patcher for Switch BEA archives (T-0012).

Parses `.lyt` (SARC) containers inside `Archive/*.nxonnx32.bea`, expands `txt1.buf_sz`
(and optionally adjusts `font_size` / `char_space`) inside embedded `.bflyt` files,
updates `text_id_offset` (`+0x80` when present), `txt1.section_size`, `FLYT.file_size`,
and SARC SFAT offsets (preserving 4096-byte alignment for `.bntx` GPU textures and
16-byte alignment for layout/animation payloads), and recompresses the enclosing `.bea`
using `Zstandard window_log=21`.
"""
from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.extract.formats import extract_bea_entry_bytes, parse_bea, rebuild_bea

SARC_MAGIC = b"SARC"
SFAT_MAGIC = b"SFAT"
SFNT_MAGIC = b"SFNT"
FLYT_MAGIC = b"FLYT"
TXT1_MAGIC = b"txt1"

# NintendoWare BFLYT v0x08060000 txt1 fixed field offsets (relative to section start)
TXT1_OFF_SEC_SIZE = 0x04
TXT1_OFF_NAME = 0x0C       # 24-byte ASCII name
TXT1_OFF_SCALE_X = 0x44    # f32
TXT1_OFF_SCALE_Y = 0x48    # f32
TXT1_OFF_SIZE_X = 0x4C     # f32
TXT1_OFF_SIZE_Y = 0x50     # f32
TXT1_OFF_BUF_SZ = 0x54     # u16 (byte size of inline UTF-16LE buffer including NUL)
TXT1_OFF_STR_SZ = 0x56     # u16 (byte size of initial UTF-16LE string including NUL)
TXT1_OFF_TEXT_OFF = 0x64   # u32 (offset from section start to inline UTF-16LE buffer; 0xA8)
TXT1_OFF_FONT_W = 0x70     # f32
TXT1_OFF_FONT_H = 0x74     # f32
TXT1_OFF_CHAR_SPACE = 0x78 # f32
TXT1_OFF_LINE_SPACE = 0x7C # f32
TXT1_OFF_TEXT_ID_OFF = 0x80  # u32 (optional offset from section start to ASCII text_id; 0 if absent)


def _align_up(val: int, align: int) -> int:
    if align <= 1:
        return val
    return (val + align - 1) & ~(align - 1)


def _infer_entry_alignment(name: str, abs_start: int, prev_abs_end: int) -> int:
    """Determine safe SARC alignment for an entry (4096 for BNTX GPU textures, >=16 otherwise)."""
    if name.endswith(".bntx") or name.startswith("timg/"):
        return 0x1000
    # Preserve original higher power-of-2 alignment only if original actually padded for it;
    # standard BFLYT/BFLAN entries use 16-byte alignment (or 4-byte minimum).
    if abs_start == prev_abs_end:
        return 4
    if abs_start % 16 == 0:
        return 16
    return 4


# ============================================================================
# 1. SARC parser / rebuilder
# ============================================================================


@dataclass
class SarcEntry:
    name_hash: int
    name_flags: int
    name: str
    orig_rel_start: int
    orig_rel_end: int
    data: bytes
    alignment: int


@dataclass
class SarcArchive:
    header_prefix: bytes  # bytes [0..data_off) verbatim (SARC + SFAT + SFNT + pad)
    sfat_nodes_offset: int
    data_offset: int
    entries: list[SarcEntry]


def parse_sarc(data: bytes) -> SarcArchive:
    """Parse a little-endian Nintendo SARC archive (.lyt)."""
    if len(data) < 20 or data[:4] != SARC_MAGIC:
        raise ValueError(f"Expected SARC magic, got {data[:4]!r}")
    hdr_len, bom, file_size, data_off = struct.unpack_from("<HHII", data, 4)
    if bom != 0xFEFF:
        raise ValueError(f"Unsupported SARC BOM: {bom:#x}")
    if file_size != len(data):
        raise ValueError(f"SARC file_size mismatch: header={file_size} actual={len(data)}")

    sfat_off = hdr_len
    if data[sfat_off : sfat_off + 4] != SFAT_MAGIC:
        raise ValueError("Missing SFAT section in SARC")
    sfat_hdr_len, node_count, _hash_key = struct.unpack_from("<HHI", data, sfat_off + 4)
    nodes_off = sfat_off + sfat_hdr_len

    raw_nodes: list[tuple[int, int, int, int]] = []
    pos = nodes_off
    for _ in range(node_count):
        raw_nodes.append(struct.unpack_from("<IIII", data, pos))
        pos += 16

    sfnt_off = pos
    if data[sfnt_off : sfnt_off + 4] != SFNT_MAGIC:
        raise ValueError("Missing SFNT section in SARC")
    sfnt_hdr_len = struct.unpack_from("<H", data, sfnt_off + 4)[0]
    names_base = sfnt_off + sfnt_hdr_len

    entries: list[SarcEntry] = []
    prev_abs_end = data_off
    for name_hash, name_flags, rel_start, rel_end in raw_nodes:
        if name_flags & 0x01000000:
            name_off = (name_flags & 0x00FFFFFF) * 4
            nul = data.index(b"\x00", names_base + name_off)
            name = data[names_base + name_off : nul].decode("utf-8")
        else:
            name = f"0x{name_hash:08x}"
        abs_start = data_off + rel_start
        abs_end = data_off + rel_end
        align = _infer_entry_alignment(name, abs_start, prev_abs_end)
        entries.append(
            SarcEntry(
                name_hash=name_hash,
                name_flags=name_flags,
                name=name,
                orig_rel_start=rel_start,
                orig_rel_end=rel_end,
                data=data[abs_start:abs_end],
                alignment=align,
            )
        )
        prev_abs_end = abs_end

    return SarcArchive(
        header_prefix=data[:data_off],
        sfat_nodes_offset=nodes_off,
        data_offset=data_off,
        entries=entries,
    )


def rebuild_sarc(arc: SarcArchive, replacements: dict[str, bytes] | None = None) -> bytes:
    """Rebuild SARC archive applying optional payload replacements.

    When `replacements` is empty or matches all original bytes, the output is
    guaranteed to preserve original offsets (byte-identical roundtrip).
    """
    repls = replacements or {}
    changed = any(
        e.name in repls and repls[e.name] != e.data
        for e in arc.entries
    )

    hdr = bytearray(arc.header_prefix)
    body = bytearray()
    data_off = arc.data_offset

    for idx, entry in enumerate(arc.entries):
        payload = repls.get(entry.name, entry.data)
        if not changed:
            rel_start = entry.orig_rel_start
        else:
            abs_cur = data_off + len(body)
            abs_aligned = _align_up(abs_cur, entry.alignment)
            rel_start = abs_aligned - data_off
        if rel_start > len(body):
            body += b"\x00" * (rel_start - len(body))
        elif rel_start < len(body):
            raise ValueError(f"SARC overlap at entry {entry.name!r}")
        body += payload
        rel_end = rel_start + len(payload)
        node_off = arc.sfat_nodes_offset + idx * 16
        struct.pack_into("<IIII", hdr, node_off, entry.name_hash, entry.name_flags, rel_start, rel_end)

    total_size = data_off + len(body)
    struct.pack_into("<I", hdr, 0x08, total_size)
    return bytes(hdr) + bytes(body)


# ============================================================================
# 2. BFLYT (v0x08060000) txt1 parser / patcher
# ============================================================================


@dataclass
class Txt1PatchSpec:
    """Patch directive for a `txt1` pane inside a `.bflyt`."""

    min_buf_sz: int | None = None
    font_size: tuple[float, float] | None = None
    char_space: float | None = None
    scale: tuple[float, float] | None = None
    min_width: float | None = None
    text_replacements: dict[str, str] | None = None


@dataclass
class Txt1PatchRecord:
    bea_rel: str
    lyt_name: str
    bflyt_name: str
    pane_name: str
    old_buf_sz: int
    new_buf_sz: int
    old_font_size: tuple[float, float]
    new_font_size: tuple[float, float]
    old_char_space: float
    new_char_space: float
    text_id_shifted: bool


def parse_bflyt_sections(data: bytes) -> tuple[bytes, list[tuple[bytes, bytes]]]:
    """Parse a little-endian BFLYT file into `(header, [(magic4, section_bytes), ...])`."""
    if len(data) < 20 or data[:4] != FLYT_MAGIC:
        raise ValueError(f"Expected FLYT magic, got {data[:4]!r}")
    bom, hdr_size, _ver, file_size, num_sections = struct.unpack_from("<HHIIH", data, 4)
    if bom != 0xFEFF:
        raise ValueError(f"Unsupported FLYT BOM: {bom:#x}")
    if file_size != len(data):
        raise ValueError(f"FLYT file_size mismatch: header={file_size} actual={len(data)}")

    pos = hdr_size
    sections: list[tuple[bytes, bytes]] = []
    for _ in range(num_sections):
        magic = data[pos : pos + 4]
        sec_size = struct.unpack_from("<I", data, pos + 4)[0]
        if sec_size < 8 or pos + sec_size > len(data):
            raise ValueError(f"Invalid BFLYT section {magic!r} size={sec_size} at {pos:#x}")
        sections.append((magic, data[pos : pos + sec_size]))
        pos += sec_size
    if pos != len(data):
        raise ValueError(f"Trailing bytes in BFLYT: parsed {pos} != {len(data)}")
    return data[:hdr_size], sections


def rebuild_bflyt_sections(header: bytes, sections: list[tuple[bytes, bytes]]) -> bytes:
    """Serialize BFLYT header + sections, updating `file_size` and `num_sections`."""
    body = b"".join(sec for _, sec in sections)
    hdr = bytearray(header)
    struct.pack_into("<I", hdr, 0x0C, len(hdr) + len(body))
    struct.pack_into("<H", hdr, 0x10, len(sections))
    return bytes(hdr) + body


def read_txt1_info(sec: bytes) -> dict:
    """Read key fields from a BFLYT v0x08060000 `txt1` section."""
    if sec[:4] != TXT1_MAGIC or len(sec) < 0xA8:
        raise ValueError(f"Invalid txt1 section (len={len(sec)})")
    name = sec[TXT1_OFF_NAME : TXT1_OFF_NAME + 24].split(b"\x00", 1)[0].decode("ascii", errors="replace")
    sx, sy = struct.unpack_from("<ff", sec, TXT1_OFF_SCALE_X)
    w, h = struct.unpack_from("<ff", sec, TXT1_OFF_SIZE_X)
    buf_sz, str_sz = struct.unpack_from("<HH", sec, TXT1_OFF_BUF_SZ)
    text_off = struct.unpack_from("<I", sec, TXT1_OFF_TEXT_OFF)[0]
    fw, fh = struct.unpack_from("<ff", sec, TXT1_OFF_FONT_W)
    char_sp, line_sp = struct.unpack_from("<ff", sec, TXT1_OFF_CHAR_SPACE)
    text_id_off = struct.unpack_from("<I", sec, TXT1_OFF_TEXT_ID_OFF)[0]
    return {
        "name": name,
        "section_size": len(sec),
        "scale": (sx, sy),
        "size": (w, h),
        "buf_sz": buf_sz,
        "str_sz": str_sz,
        "text_off": text_off,
        "font_size": (fw, fh),
        "char_space": char_sp,
        "line_space": line_sp,
        "text_id_off": text_id_off,
    }


def patch_txt1_section(sec: bytes, spec: Txt1PatchSpec) -> tuple[bytes, dict]:
    """Patch a single BFLYT `txt1` section according to `spec`.

    Handles:
      - Expanding `buf_sz` (even byte count, UTF-16LE buffer padded to 4-byte boundary),
        inserting zero bytes after the original buffer while preserving `str_sz` and
        initial UTF-16LE text verbatim.
      - Shifting `text_id_offset` (`+0x80`) and preserving the trailing ASCII `text_id`
        block whenever `text_id_offset != 0`.
      - Updating `section_size` (`+0x04`).
      - Optional `font_size`, `char_space`, and `scale` adjustments.
    """
    info = read_txt1_info(sec)
    text_off = info["text_off"]
    old_buf_sz = info["buf_sz"]
    text_id_off = info["text_id_off"]

    if text_off < 0xA8 or text_off > len(sec):
        raise ValueError(f"Unexpected txt1 text_off={text_off:#x} in pane {info['name']!r}")

    # Determine end of inline text buffer (padded to 4-byte boundary; or text_id_off if set)
    if text_id_off:
        if text_id_off < text_off + old_buf_sz or text_id_off > len(sec):
            raise ValueError(
                f"Invalid text_id_off={text_id_off:#x} for text_off={text_off:#x}, buf_sz={old_buf_sz}"
            )
        old_buf_end = text_id_off
        tail_bytes = sec[text_id_off:]
    else:
        old_buf_end = len(sec)
        tail_bytes = b""

    buf_data = sec[text_off : text_off + old_buf_sz]
    new_str_sz = info["str_sz"]
    text_changed = False

    if spec.text_replacements and old_buf_sz >= 2:
        raw_str = buf_data[: info["str_sz"]] if 2 <= info["str_sz"] <= len(buf_data) else buf_data
        # Trim trailing UTF-16LE NUL terminator(s)
        cur_text = raw_str.decode("utf-16-le", errors="ignore").rstrip("\x00")
        if cur_text in spec.text_replacements:
            repl_text = spec.text_replacements[cur_text]
            encoded = (repl_text + "\x00").encode("utf-16-le")
            buf_data = encoded
            new_str_sz = len(encoded)
            text_changed = True

    new_buf_sz = max(old_buf_sz, len(buf_data))
    if spec.min_buf_sz is not None and spec.min_buf_sz > new_buf_sz:
        # UTF-16LE buffer must be an even number of bytes
        new_buf_sz = _align_up(spec.min_buf_sz, 2)
    else:
        new_buf_sz = _align_up(new_buf_sz, 2)

    out_hdr = bytearray(sec[:text_off])
    if spec.min_width is not None and info["size"][0] < spec.min_width:
        struct.pack_into("<f", out_hdr, TXT1_OFF_SIZE_X, spec.min_width)
    text_id_shifted = False

    if new_buf_sz != old_buf_sz or text_changed:
        new_buf_padded_len = _align_up(new_buf_sz, 4)
        old_buf_padded_len = old_buf_end - text_off
        delta = new_buf_padded_len - old_buf_padded_len
        new_buf_block = buf_data + b"\x00" * (new_buf_padded_len - len(buf_data))
        struct.pack_into("<HH", out_hdr, TXT1_OFF_BUF_SZ, new_buf_sz, new_str_sz)
        if text_id_off and delta != 0:
            struct.pack_into("<I", out_hdr, TXT1_OFF_TEXT_ID_OFF, text_id_off + delta)
            text_id_shifted = True
    else:
        new_buf_block = sec[text_off:old_buf_end]

    if spec.font_size is not None:
        struct.pack_into("<ff", out_hdr, TXT1_OFF_FONT_W, spec.font_size[0], spec.font_size[1])
    if spec.char_space is not None:
        struct.pack_into("<f", out_hdr, TXT1_OFF_CHAR_SPACE, spec.char_space)
    if spec.scale is not None:
        struct.pack_into("<ff", out_hdr, TXT1_OFF_SCALE_X, spec.scale[0], spec.scale[1])

    rebuilt = bytearray(out_hdr) + new_buf_block + tail_bytes
    struct.pack_into("<I", rebuilt, TXT1_OFF_SEC_SIZE, len(rebuilt))
    new_info = read_txt1_info(bytes(rebuilt))
    return bytes(rebuilt), {
        "old": info,
        "new": new_info,
        "text_id_shifted": text_id_shifted,
    }


# ============================================================================
# 3. Official PT-BR Layout Patch Rules (M2 / T-0012)
# ============================================================================

# Rules: bea_rel -> list of (bflyt_basename_or_None, pane_name_or_None, Txt1PatchSpec)
# - If pane_name is None, applies to every txt1 pane with buf_sz > 0 inside matching bflyts.
# - If bflyt_basename is None, applies across all .bflyt files in every .lyt inside that .bea.
DEFAULT_LAYOUT_RULES: dict[str, list[tuple[str | None, str | None, Txt1PatchSpec]]] = {
    "Archive/Backlog.nxonnx32.bea": [
        ("backlog_Parts_Main.bflyt", "Text", Txt1PatchSpec(min_buf_sz=360)),
        ("backlog_Parts_TextWindow_Name.bflyt", "Name", Txt1PatchSpec(min_buf_sz=64)),
    ],
    "Archive/advUI.nxonnx32.bea": [
        ("UI_Parts_SpeakerWnd.bflyt", "Name", Txt1PatchSpec(min_buf_sz=64)),
        ("UI_Parts_Choice_Text.bflyt", "choice_text", Txt1PatchSpec(min_buf_sz=160)),
        ("UI_Parts_Choice.bflyt", "choice_text", Txt1PatchSpec(min_buf_sz=160)),
        ("UI_Parts_MonologueSelection.bflyt", "selection", Txt1PatchSpec(min_buf_sz=64)),
        ("ve_advUI.bflyt", "text1", Txt1PatchSpec(min_buf_sz=64)),
        ("ve_advUI.bflyt", "text2", Txt1PatchSpec(min_buf_sz=64)),
        ("mb_advUI.bflyt", "text1", Txt1PatchSpec(min_buf_sz=64)),
        ("mb_advUI.bflyt", "text2", Txt1PatchSpec(min_buf_sz=64)),
        ("UI_Parts_PlaceFirst.bflyt", "Text", Txt1PatchSpec(min_buf_sz=160)),
        ("UI_Parts_Place.bflyt", "Text", Txt1PatchSpec(min_buf_sz=160)),
        ("UI_Parts_MonologueText.bflyt", "Text", Txt1PatchSpec(min_buf_sz=256)),
    ],
    # Option explanation box lives in opt_base.nxonnx32.bea (opt_system has 0 txt1 panes)
    "Archive/opt_base.nxonnx32.bea": [
        ("exp.bflyt", "text", Txt1PatchSpec(min_buf_sz=160)),
    ],
    "Archive/systemmenu.nxonnx32.bea": [
        ("exp.bflyt", "0", Txt1PatchSpec(min_buf_sz=160)),
    ],
    "Archive/sp_menu.nxonnx32.bea": [
        ("exp.bflyt", "0", Txt1PatchSpec(min_buf_sz=160)),
    ],
    "Archive/saveload.nxonnx32.bea": [
        (None, None, Txt1PatchSpec(min_buf_sz=96)),
    ],
    "Archive/familyselect.nxonnx32.bea": [
        ("text.bflyt", "textp", Txt1PatchSpec(min_buf_sz=96)),
    ],
    "Archive/familyselect_top.nxonnx32.bea": [
        ("text.bflyt", "textp", Txt1PatchSpec(min_buf_sz=96)),
    ],
    "Archive/keyhelp.nxonnx32.bea": [
        # Expand buf_sz (22 -> 64) + crisp 44x52 font_size & -3.0 char_space
        # Paired with lua/keyhelp.lua spacing adjustment (K[0]=72.0, K[2]=28.0) -> 0/25 collisions
        ("t.bflyt", "t", Txt1PatchSpec(min_buf_sz=64, font_size=(44.0, 52.0), char_space=-3.0)),
    ],
    "Archive/sp_sound.nxonnx32.bea": [
        # HDB (ve_sp_sound.lyt) stores its 10 Japanese BGM track names as hardcoded UTF-16LE txt1 panes
        (
            "on.bflyt",
            None,
            Txt1PatchSpec(
                text_replacements={
                    "DIABOLIK LOVERS ～序章～": "DIABOLIK LOVERS ~Joshou~",
                    "禁断幻想ゴシック劇場": "Kindan Gensou Gothic Gekijou",
                    "ある奇妙な一族の日常": "Aru Kimyou na Ichizoku no Nichijou",
                    "喪失トーナメント": "Soushitsu Tournament",
                    "悶絶カタストロフィ": "Monzetsu Catastrophe",
                    "悲劇的展開のためのバラッド": "Higekiteki Tenkai no Tame no Ballad",
                    "致死量クロノクラスム": "Chishiryou Chronoclasm",
                    "届ケタイ愛ト反比例シタ僕ノ吸欲": "Todoketai Ai to Hanpirei Shita Boku no Kyuuyoku",
                    "NEVER ENDING LOVERS ～終章の終わりに～": "NEVER ENDING LOVERS ~Shuushou no Owari ni~",
                    "吸血のための室内楽": "Kyuuketsu no Tame no Shitsunaigaku",
                    "迷宮ゲシュタルト": "Meikyuu Gestalt",
                }
            ),
        ),
        (
            "off.bflyt",
            None,
            Txt1PatchSpec(
                text_replacements={
                    "DIABOLIK LOVERS ～序章～": "DIABOLIK LOVERS ~Joshou~",
                    "禁断幻想ゴシック劇場": "Kindan Gensou Gothic Gekijou",
                    "ある奇妙な一族の日常": "Aru Kimyou na Ichizoku no Nichijou",
                    "喪失トーナメント": "Soushitsu Tournament",
                    "悶絶カタストロフィ": "Monzetsu Catastrophe",
                    "悲劇的展開のためのバラッド": "Higekiteki Tenkai no Tame no Ballad",
                    "致死量クロノクラスム": "Chishiryou Chronoclasm",
                    "届ケタイ愛ト反比例シタ僕ノ吸欲": "Todoketai Ai to Hanpirei Shita Boku no Kyuuyoku",
                    "NEVER ENDING LOVERS ～終章の終わりに～": "NEVER ENDING LOVERS ~Shuushou no Owari ni~",
                    "吸血のための室内楽": "Kyuuketsu no Tame no Shitsunaigaku",
                    "迷宮ゲシュタルト": "Meikyuu Gestalt",
                }
            ),
        ),
    ],
}


def patch_bflyt_bytes(
    bflyt_data: bytes,
    bflyt_name: str,
    rules: list[tuple[str | None, str | None, Txt1PatchSpec]],
    bea_rel: str = "",
    lyt_name: str = "",
) -> tuple[bytes, list[Txt1PatchRecord]]:
    """Apply matching `Txt1PatchSpec` rules to a single `.bflyt` payload."""
    base = bflyt_name.rsplit("/", 1)[-1]
    hdr, sections = parse_bflyt_sections(bflyt_data)
    new_sections: list[tuple[bytes, bytes]] = []
    records: list[Txt1PatchRecord] = []
    modified = False

    for magic, sec in sections:
        if magic == b"prt1":
            t_idx = sec.find(TXT1_MAGIC, 0x54)
            if t_idx >= 0x54 and t_idx + 8 <= len(sec):
                sub_sz = struct.unpack_from("<I", sec, t_idx + 4)[0]
                if t_idx + sub_sz == len(sec):
                    sub_sec = sec[t_idx:]
                    sub_info = read_txt1_info(sub_sec)
                    cur_sub = sub_sec
                    for rule_bf, rule_pane, spec in rules:
                        if rule_bf is not None and rule_bf != base:
                            continue
                        if rule_pane is not None and rule_pane != sub_info["name"]:
                            continue
                        if rule_pane is None and sub_info["buf_sz"] == 0:
                            continue
                        patched_sub, meta = patch_txt1_section(cur_sub, spec)
                        if patched_sub != cur_sub:
                            modified = True
                            old_i, new_i = meta["old"], meta["new"]
                            records.append(
                                Txt1PatchRecord(
                                    bea_rel=bea_rel,
                                    lyt_name=lyt_name,
                                    bflyt_name=bflyt_name,
                                    pane_name=f"prt1:{sub_info['name']}",
                                    old_buf_sz=old_i["buf_sz"],
                                    new_buf_sz=new_i["buf_sz"],
                                    old_font_size=old_i["font_size"],
                                    new_font_size=new_i["font_size"],
                                    old_char_space=old_i["char_space"],
                                    new_char_space=new_i["char_space"],
                                    text_id_shifted=meta["text_id_shifted"],
                                )
                            )
                            cur_sub = patched_sub
                    if cur_sub != sub_sec:
                        rebuilt_prt1 = bytearray(sec[:t_idx]) + cur_sub
                        struct.pack_into("<I", rebuilt_prt1, 4, len(rebuilt_prt1))
                        new_sections.append((magic, bytes(rebuilt_prt1)))
                        continue
            new_sections.append((magic, sec))
            continue

        if magic != TXT1_MAGIC:
            new_sections.append((magic, sec))
            continue

        info = read_txt1_info(sec)
        pane_name = info["name"]
        cur_sec = sec

        for rule_bflyt, rule_pane, spec in rules:
            if rule_bflyt is not None and rule_bflyt != base:
                continue
            if rule_pane is not None and rule_pane != pane_name:
                continue
            if rule_pane is None and info["buf_sz"] == 0:
                # Never mutate dynamically allocated (buf_sz==0) panes via wildcard rules
                continue
            patched_sec, meta = patch_txt1_section(cur_sec, spec)
            if patched_sec != cur_sec:
                modified = True
                old_i, new_i = meta["old"], meta["new"]
                records.append(
                    Txt1PatchRecord(
                        bea_rel=bea_rel,
                        lyt_name=lyt_name,
                        bflyt_name=bflyt_name,
                        pane_name=pane_name,
                        old_buf_sz=old_i["buf_sz"],
                        new_buf_sz=new_i["buf_sz"],
                        old_font_size=old_i["font_size"],
                        new_font_size=new_i["font_size"],
                        old_char_space=old_i["char_space"],
                        new_char_space=new_i["char_space"],
                        text_id_shifted=meta["text_id_shifted"],
                    )
                )
                cur_sec = patched_sec

        new_sections.append((magic, cur_sec))

    if not modified:
        return bflyt_data, records
    return rebuild_bflyt_sections(hdr, new_sections), records


def patch_lyt_sarc(
    lyt_data: bytes,
    rules: list[tuple[str | None, str | None, Txt1PatchSpec]],
    bea_rel: str = "",
    lyt_name: str = "",
) -> tuple[bytes, list[Txt1PatchRecord]]:
    """Patch all matching `.bflyt` files inside a `.lyt` SARC archive."""
    arc = parse_sarc(lyt_data)
    repls: dict[str, bytes] = {}
    records: list[Txt1PatchRecord] = []

    for entry in arc.entries:
        if not entry.name.endswith(".bflyt"):
            continue
        new_bf, recs = patch_bflyt_bytes(
            entry.data,
            entry.name,
            rules,
            bea_rel=bea_rel,
            lyt_name=lyt_name,
        )
        if new_bf != entry.data:
            repls[entry.name] = new_bf
            records.extend(recs)

    if not repls:
        return lyt_data, records
    return rebuild_sarc(arc, repls), records


def patch_layout_bea(
    orig_bea: bytes,
    bea_rel: str,
    rules: list[tuple[str | None, str | None, Txt1PatchSpec]],
    hdb_keywords: bool = False,
) -> tuple[bytes, list[Txt1PatchRecord]]:
    """Patch all `.lyt` entries inside a `.nxonnx32.bea` archive (Zstd window_log=21)."""
    entries = parse_bea(orig_bea)
    bea_repls: dict[str, bytes] = {}
    records: list[Txt1PatchRecord] = []

    for be in entries:
        if not be.name.endswith(".lyt"):
            continue
        raw_lyt = extract_bea_entry_bytes(orig_bea, be)
        active = rules
        if hdb_keywords and be.name == "layout/ve_advUI.lyt":
            active = rules + [
                ("UI_Parts_MonologueSelection.bflyt", "selection", Txt1PatchSpec(min_width=1080.0))
            ]
        patched_lyt, recs = patch_lyt_sarc(raw_lyt, active, bea_rel=bea_rel, lyt_name=be.name)
        if patched_lyt != raw_lyt:
            bea_repls[be.name] = patched_lyt
            records.extend(recs)

    if not bea_repls:
        return orig_bea, records
    return rebuild_bea(orig_bea, bea_repls), records


def patch_all_layouts(
    romfs: Path,
    out_build_romfs: Path,
    rules_by_bea: dict[str, list[tuple[str | None, str | None, Txt1PatchSpec]]] | None = None,
    skip_missing: bool = False,
    hdb_keywords: bool = False,
) -> tuple[list[str], list[Txt1PatchRecord]]:
    """Patch all configured layout `.bea` archives from `romfs` into `out_build_romfs`.

    Returns `(written_rel_paths, patch_records)`.
    """
    active_rules = DEFAULT_LAYOUT_RULES if rules_by_bea is None else rules_by_bea
    written: list[str] = []
    all_records: list[Txt1PatchRecord] = []

    for bea_rel, rules in active_rules.items():
        src_path = romfs / bea_rel
        if not src_path.exists():
            if skip_missing:
                continue
            raise FileNotFoundError(f"Layout archive not found: {src_path}")
        orig_bea = src_path.read_bytes()
        patched_bea, recs = patch_layout_bea(orig_bea, bea_rel, rules, hdb_keywords=hdb_keywords)
        if patched_bea != orig_bea:
            dest = out_build_romfs / bea_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(patched_bea)
            written.append(bea_rel)
            all_records.extend(recs)

    return written, all_records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Patch Switch .bea/.lyt (SARC+BFLYT txt1) layouts for PT-BR.")
    parser.add_argument("--romfs", type=Path, default=Path("work/dump/romfs"), help="Original extracted romfs/")
    parser.add_argument("--out-build", type=Path, default=Path("work/build/romfs"), help="Output build romfs/")
    args = parser.parse_args(argv)

    written, records = patch_all_layouts(args.romfs, args.out_build)
    print(f"Patched {len(records)} txt1 pane(s) across {len(written)} layout archive(s):")
    for r in records:
        extra = ""
        if r.old_font_size != r.new_font_size:
            extra += f" font={r.old_font_size[0]:.0f}x{r.old_font_size[1]:.0f}->{r.new_font_size[0]:.0f}x{r.new_font_size[1]:.0f}"
        if r.old_char_space != r.new_char_space:
            extra += f" char_sp={r.old_char_space:.1f}->{r.new_char_space:.1f}"
        if r.text_id_shifted:
            extra += " [text_id_off shifted]"
        print(
            f"  {r.bea_rel} :: {r.lyt_name} :: {r.bflyt_name} :: {r.pane_name:12s} "
            f"buf_sz {r.old_buf_sz:3d} -> {r.new_buf_sz:3d}{extra}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
