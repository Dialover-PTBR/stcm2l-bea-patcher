"""Reinserter, byte-identical roundtrip verifier, and LayeredFS smoke-test builder.

Rebuilds:
  - `script.cpk` (STCM2L + CRILAYLA + CPK)
  - `Archive/static~{select,speaker,bgm,bg}.bin.nxonnx32.bea` (BIN_ + Zstd window_log=21 + BEA)
  - `Archive/lua.nxonnx32.bea` (BZLA/LuaR + Zstd window_log=21 + BEA)

Assembles LayeredFS patches under:
  `work/patch/atmosphere/contents/0100BD700E648000/romfs/...`
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.extract.formats import (
    extract_bea_entry_bytes,
    extract_stcm2l_lines,
    iter_lua_string_constants,
    parse_bea,
    parse_bin_table,
    parse_cpk,
    parse_lua_bytecode,
    parse_stcm2l,
    read_cpk_entry,
    rebuild_bea,
    rebuild_bin_table,
    rebuild_cpk,
    rebuild_lua_bytecode,
    rebuild_stcm2l,
)
from tools.insert.ptbr_codec import DEFAULT_REMAP_PATH, PtbrCp932Codec
from tools.insert import keywords
from tools.layout.lua_patches import (
    patch_keyhelp_lua_spacing,
    patch_nameentry_default_given_name,
)
from tools.layout.patch_layouts import patch_all_layouts
from tools.textures.pipeline import apply_texture_overrides

TITLE_ID = "0100BD700E648000"
ACTIVE_STATUSES = {"draft", "translated", "reviewed", "approved"}

STATIC_BEAS = [
    "Archive/static~select.bin.nxonnx32.bea",
    "Archive/static~speaker.bin.nxonnx32.bea",
    "Archive/static~bgm.bin.nxonnx32.bea",
    "Archive/static~bg.bin.nxonnx32.bea",
]


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_active_translations(translation_dir: Path) -> dict[str, dict[str, str]]:
    """Load active translations (`target != ""` and active status) grouped by `source_file`.

    Returns `{source_file: {entry_id: target_text}}`.
    """
    grouped: dict[str, dict[str, str]] = defaultdict(dict)
    if not translation_dir.exists():
        return grouped
    for p in sorted(translation_dir.rglob("*.json")):
        if p.name.startswith("_"):
            continue
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
        src_file = doc.get("source_file", "")
        if not src_file:
            continue
        for entry in doc.get("entries", []):
            status = entry.get("status", "todo")
            target = entry.get("target", "")
            if status in ACTIVE_STATUSES and target != "":
                grouped[src_file][entry["id"]] = target
    return grouped


def apply_translations_to_romfs(
    romfs: Path,
    translations_by_source: dict[str, dict[str, str]],
    codec: PtbrCp932Codec,
    out_build_romfs: Path,
    out_patch_root: Path | None = None,
    font_bea_path: Path | None = None,
    rebuild_unchanged: bool = False,
    apply_layout_patches: bool = True,
    texture_overrides_dir: Path | None = None,
) -> list[str]:
    """Rebuild modified containers into `out_build_romfs` and optionally assemble LayeredFS patch.

    Returns list of relative romfs paths written.
    """
    # Group `container_rel -> inner_name -> {entry_id: target}`
    by_container: dict[str, dict[str, dict[str, str]]] = defaultdict(lambda: defaultdict(dict))
    for source_file, id_map in translations_by_source.items():
        if "::" not in source_file:
            continue
        container_rel, inner_name = source_file.split("::", 1)
        by_container[container_rel][inner_name].update(id_map)

    written: list[str] = []
    keyword_font = None
    keyword_scenes = 0

    # 1. script.cpk (STCM2L)
    if rebuild_unchanged or "script.cpk" in by_container:
        orig_cpk = (romfs / "script.cpk").read_bytes()
        arc = parse_cpk(orig_cpk)
        by_name = {e.path: e for e in arc.entries}
        cpk_replacements: dict[str, bytes] = {}
        for inner_dat, id_map in sorted(by_container.get("script.cpk", {}).items()):
            if inner_dat not in by_name:
                raise KeyError(f"Script {inner_dat!r} not found in script.cpk")
            raw_dat = read_cpk_entry(orig_cpk, by_name[inner_dat])
            stcm = parse_stcm2l(raw_dat)
            line_repls: dict[int, bytes] = {}
            for eid, target in id_map.items():
                line_idx = int(eid.split("#", 1)[1])
                line_repls[line_idx] = codec.encode(target)
            if inner_dat.startswith("ve_") and any(b"#KW_" in r for r in line_repls.values()):
                if keyword_font is None:
                    if font_bea_path is None or not font_bea_path.is_file():
                        raise FileNotFoundError("HDB keywords require the PT-BR font from tools/font/patch_bffnt.py")
                    if not apply_layout_patches or not (romfs / "Archive/advUI.nxonnx32.bea").is_file():
                        raise ValueError("HDB keywords require the advUI layout patch")
                    corpus_dir = REPO_ROOT / "translation"
                    keyword_font = keywords.create_font(
                        font_bea_path,
                        out_build_romfs,
                        corpus_dir if corpus_dir.is_dir() else None,
                        translations_by_source,
                    )
                keyword_scenes += keywords.prepare_scene(stcm, line_repls, keyword_font)
            cpk_replacements[inner_dat] = rebuild_stcm2l(stcm, line_repls)
        rebuilt_cpk = rebuild_cpk(orig_cpk, cpk_replacements)
        dest = out_build_romfs / "script.cpk"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(rebuilt_cpk)
        written.append("script.cpk")

    # 2. Archive/static~*.bin.nxonnx32.bea (BIN_)
    for bea_rel in STATIC_BEAS:
        if not rebuild_unchanged and bea_rel not in by_container:
            continue
        orig_bea = (romfs / bea_rel).read_bytes()
        bea_entries = parse_bea(orig_bea)
        bea_repls: dict[str, bytes] = {}
        for be in bea_entries:
            id_map = by_container.get(bea_rel, {}).get(be.name)
            if not id_map and not rebuild_unchanged:
                continue
            raw_bin = extract_bea_entry_bytes(orig_bea, be)
            table = parse_bin_table(raw_bin)
            str_repls: dict[int, bytes] = {}
            for eid, target in (id_map or {}).items():
                str_idx = int(eid.split("#", 1)[1])
                str_repls[str_idx] = codec.encode(target)
            bea_repls[be.name] = rebuild_bin_table(table, str_repls)
        rebuilt_bea = rebuild_bea(orig_bea, bea_repls)
        dest = out_build_romfs / bea_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(rebuilt_bea)
        written.append(bea_rel)

    # 3. Archive/lua.nxonnx32.bea (BZLA / LuaR)
    lua_rel = "Archive/lua.nxonnx32.bea"
    if rebuild_unchanged or lua_rel in by_container or apply_layout_patches:
        orig_bea = (romfs / lua_rel).read_bytes()
        bea_entries = parse_bea(orig_bea)
        bea_repls = {}
        for be in bea_entries:
            id_map = by_container.get(lua_rel, {}).get(be.name)
            needs_struct_patch = apply_layout_patches and be.name in {
                "lua/keyhelp.lua",
                "lua/nameentry.lua",
            }
            if not id_map and not rebuild_unchanged and not needs_struct_patch:
                continue
            raw_lua = extract_bea_entry_bytes(orig_bea, be)
            bc = parse_lua_bytecode(raw_lua)
            if apply_layout_patches and be.name == "lua/keyhelp.lua":
                patch_keyhelp_lua_spacing(bc)
            elif apply_layout_patches and be.name == "lua/nameentry.lua":
                patch_nameentry_default_given_name(bc)
            const_repls: dict[str, str] = {}
            for eid, target in (id_map or {}).items():
                const_path = eid.split("#", 1)[1]
                const_repls[const_path] = target
            bea_repls[be.name] = rebuild_lua_bytecode(bc, const_repls)
        rebuilt_bea = rebuild_bea(orig_bea, bea_repls)
        dest = out_build_romfs / lua_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(rebuilt_bea)
        written.append(lua_rel)

    # 4. Layout archives (Archive/*.nxonnx32.bea :: layout/*.lyt SARC+BFLYT txt1)
    if apply_layout_patches:
        layout_written, _layout_records = patch_all_layouts(
            romfs, out_build_romfs, skip_missing=True, hdb_keywords=bool(keyword_scenes)
        )
        written.extend(layout_written)

    # 4b. Optional BNTX texture overrides (composes on top of patched layout .bea files)
    if texture_overrides_dir is not None and texture_overrides_dir.exists():
        tex_written, _tex_replaced = apply_texture_overrides(
            romfs, out_build_romfs, texture_overrides_dir, skip_missing=True
        )
        for rel in tex_written:
            if rel not in written:
                written.append(rel)

    if keyword_font is not None:
        font_out = out_build_romfs / keywords.FONT
        font_out.parent.mkdir(parents=True, exist_ok=True)
        font_out.write_bytes(keyword_font.pack(font_bea_path))
        written.append(keywords.FONT)
        print(f"HDB keyword scenes: {keyword_scenes}, dedicated glyphs: {len(keyword_font.assigned)}")

    # Assemble LayeredFS patch tree if requested
    if out_patch_root is not None:
        layered_romfs = out_patch_root / "atmosphere" / "contents" / TITLE_ID / "romfs"
        for rel in written:
            src = out_build_romfs / rel
            dst = layered_romfs / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        if keyword_font is None and font_bea_path is not None and font_bea_path.exists():
            dst_font = layered_romfs / "Archive" / "font.nxonnx32.bea"
            dst_font.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(font_bea_path, dst_font)
            written.append("Archive/font.nxonnx32.bea")

    return written


def verify_roundtrip(
    romfs: Path,
    codec: PtbrCp932Codec,
    report_path: Path,
) -> tuple[bool, str]:
    """Run full 100% byte-identical roundtrip verification across ALL text containers & payloads.

    Also performs an in-memory PT-BR mutation + recompression + re-parse verification for
    STCM2L/CRILAYLA/CPK, BIN_/Zstd/BEA, and BZLA/LuaR/Zstd/BEA.
    """
    lines: list[str] = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines.append("# Evidência M1 — Roundtrip byte-idêntico (DIABOLIK LOVERS GRAND EDITION Switch)")
    lines.append(f"# Gerado em: {now}")
    lines.append(f"# Title ID: {TITLE_ID} (v0)")
    lines.append("")

    all_ok = True
    payload_total = 0
    payload_match = 0
    container_rows: list[tuple[str, int, str, str, bool]] = []
    payload_rows: list[tuple[str, int, str, str, bool]] = []

    # 1. script.cpk (706 STCM2L files + CPK container)
    cpk_orig = (romfs / "script.cpk").read_bytes()
    arc = parse_cpk(cpk_orig)
    stcm_rebuilt_map: dict[str, bytes] = {}
    stcm_match = 0
    for entry in arc.entries:
        orig_dat = read_cpk_entry(cpk_orig, entry)
        stcm = parse_stcm2l(orig_dat)
        # Re-encode every 0x04ba line back to bytes via extract -> rebuild (full roundtrip)
        text_lines = extract_stcm2l_lines(stcm)
        repls = {ln.line_index: ln.raw_bytes for ln in text_lines}
        rebuilt_dat = rebuild_stcm2l(stcm, repls)
        ok = rebuilt_dat == orig_dat
        payload_total += 1
        if ok:
            payload_match += 1
            stcm_match += 1
        else:
            all_ok = False
        stcm_rebuilt_map[entry.path] = rebuilt_dat
        payload_rows.append((f"script.cpk::{entry.path}", len(orig_dat), sha256_hex(orig_dat), sha256_hex(rebuilt_dat), ok))

    cpk_rebuilt = rebuild_cpk(cpk_orig, stcm_rebuilt_map)
    cpk_ok = cpk_rebuilt == cpk_orig
    if not cpk_ok:
        all_ok = False
    container_rows.append(("script.cpk", len(cpk_orig), sha256_hex(cpk_orig), sha256_hex(cpk_rebuilt), cpk_ok))

    # 2. static~{select,speaker,bgm,bg}.bin.nxonnx32.bea
    static_match = 0
    for bea_rel in STATIC_BEAS:
        bea_orig = (romfs / bea_rel).read_bytes()
        bea_entries = parse_bea(bea_orig)
        repls_bea: dict[str, bytes] = {}
        for be in bea_entries:
            orig_bin = extract_bea_entry_bytes(bea_orig, be)
            table = parse_bin_table(orig_bin)
            rebuilt_bin = rebuild_bin_table(table, {i: s for i, s in enumerate(table.raw_strings)})
            ok = rebuilt_bin == orig_bin
            payload_total += 1
            if ok:
                payload_match += 1
                static_match += 1
            else:
                all_ok = False
            repls_bea[be.name] = rebuilt_bin
            payload_rows.append((f"{bea_rel}::{be.name}", len(orig_bin), sha256_hex(orig_bin), sha256_hex(rebuilt_bin), ok))
        bea_rebuilt = rebuild_bea(bea_orig, repls_bea)
        bea_ok = bea_rebuilt == bea_orig
        if not bea_ok:
            all_ok = False
        container_rows.append((bea_rel, len(bea_orig), sha256_hex(bea_orig), sha256_hex(bea_rebuilt), bea_ok))

    # 3. Archive/lua.nxonnx32.bea (41 BZLA/LuaR files)
    lua_rel = "Archive/lua.nxonnx32.bea"
    lua_orig = (romfs / lua_rel).read_bytes()
    lua_entries = parse_bea(lua_orig)
    lua_repls: dict[str, bytes] = {}
    lua_match = 0
    for be in lua_entries:
        orig_lua = extract_bea_entry_bytes(lua_orig, be)
        bc = parse_lua_bytecode(orig_lua)
        consts = dict(iter_lua_string_constants(bc))
        rebuilt_lua = rebuild_lua_bytecode(bc, consts)
        ok = rebuilt_lua == orig_lua
        payload_total += 1
        if ok:
            payload_match += 1
            lua_match += 1
        else:
            all_ok = False
        lua_repls[be.name] = rebuilt_lua
        payload_rows.append((f"{lua_rel}::{be.name}", len(orig_lua), sha256_hex(orig_lua), sha256_hex(rebuilt_lua), ok))
    lua_rebuilt = rebuild_bea(lua_orig, lua_repls)
    lua_ok = lua_rebuilt == lua_orig
    if not lua_ok:
        all_ok = False
    container_rows.append((lua_rel, len(lua_orig), sha256_hex(lua_orig), sha256_hex(lua_rebuilt), lua_ok))

    # 4. Live mutation + recompression roundtrip check (in-memory, zero disk pollution)
    sample_ptbr = "ÁÉÍÓÚ âêô ãõ ç À ü … — “teste” nº 1ª"
    # 4a. STCM2L + CRILAYLA + CPK mutation
    pro_entry = next(e for e in arc.entries if e.path == "ve_prologue_00.dat")
    pro_stcm = parse_stcm2l(read_cpk_entry(cpk_orig, pro_entry))
    mut_dat = rebuild_stcm2l(pro_stcm, {0: codec.encode(sample_ptbr), 15: codec.encode(sample_ptbr * 2)})
    mut_cpk = rebuild_cpk(cpk_orig, {"ve_prologue_00.dat": mut_dat})
    mut_arc = parse_cpk(mut_cpk)
    mut_pro = next(e for e in mut_arc.entries if e.path == "ve_prologue_00.dat")
    mut_stcm_rt = parse_stcm2l(read_cpk_entry(mut_cpk, mut_pro))
    mut_lines = extract_stcm2l_lines(mut_stcm_rt)
    stcm_mut_ok = (
        codec.decode(mut_lines[0].raw_bytes) == sample_ptbr
        and codec.decode(mut_lines[15].raw_bytes) == sample_ptbr * 2
    )

    # 4b. BIN_ + Zstd (window_log=21) + BEA mutation
    sel_orig = (romfs / "Archive/static~select.bin.nxonnx32.bea").read_bytes()
    sel_be = parse_bea(sel_orig)[0]
    sel_tbl = parse_bin_table(extract_bea_entry_bytes(sel_orig, sel_be))
    idx_first_choice = sel_tbl.string_col_slice(1).start
    mut_sel_bin = rebuild_bin_table(sel_tbl, {idx_first_choice: codec.encode(sample_ptbr)})
    mut_sel_bea = rebuild_bea(sel_orig, {sel_be.name: mut_sel_bin})
    sel_be_rt = parse_bea(mut_sel_bea)[0]
    sel_tbl_rt = parse_bin_table(extract_bea_entry_bytes(mut_sel_bea, sel_be_rt))
    bin_mut_ok = codec.decode(sel_tbl_rt.raw_strings[idx_first_choice]) == sample_ptbr

    # 4c. BZLA/LuaR + Zstd (window_log=21) + BEA mutation
    dlg_be = next(e for e in lua_entries if e.name == "lua/dialog.lua")
    dlg_bc = parse_lua_bytecode(extract_bea_entry_bytes(lua_orig, dlg_be))
    mut_dlg = rebuild_lua_bytecode(dlg_bc, {"root.k[114]": f"\n{sample_ptbr}"})
    mut_lua_bea = rebuild_bea(lua_orig, {"lua/dialog.lua": mut_dlg})
    dlg_be_rt = next(e for e in parse_bea(mut_lua_bea) if e.name == "lua/dialog.lua")
    dlg_consts_rt = dict(iter_lua_string_constants(parse_lua_bytecode(extract_bea_entry_bytes(mut_lua_bea, dlg_be_rt))))
    lua_mut_ok = dlg_consts_rt.get("root.k[114]") == f"\n{sample_ptbr}"

    if not (stcm_mut_ok and bin_mut_ok and lua_mut_ok):
        all_ok = False

    # Format report
    lines.append("## Resumo")
    lines.append(f"- Contêineres byte-idênticos: {sum(1 for r in container_rows if r[4])}/{len(container_rows)}")
    lines.append(f"- Payloads internos byte-idênticos: {payload_match}/{payload_total}")
    lines.append(f"  - script.cpk (STCM2L): {stcm_match}/{len(arc.entries)}")
    lines.append(f"  - static~*.bin (BIN_): {static_match}/{len(STATIC_BEAS)}")
    lines.append(f"  - lua.nxonnx32.bea (BZLA/LuaR): {lua_match}/{len(lua_entries)}")
    lines.append(
        f"- Teste de reinserção com PT-BR (tamanho alterado + CP932 remap + CRILAYLA/Zstd window_log=21): "
        f"STCM2L={'OK' if stcm_mut_ok else 'FAIL'}, BIN_={'OK' if bin_mut_ok else 'FAIL'}, LuaR={'OK' if lua_mut_ok else 'FAIL'}"
    )
    lines.append(f"- Status geral: {'PASS (100% byte-idêntico)' if all_ok else 'FAIL'}")
    lines.append("")
    lines.append("## Contêineres (SHA-256 original == reconstruído)")
    for name, size, h_orig, h_reb, ok in container_rows:
        tag = "OK" if ok else "MISMATCH"
        lines.append(f"[{tag}] {name:46s} {size:10d} B  orig={h_orig}  rebuilt={h_reb}")
    lines.append("")
    lines.append("## Payloads internos (SHA-256 original == reconstruído)")
    for name, size, h_orig, h_reb, ok in payload_rows:
        tag = "OK" if ok else "MISMATCH"
        lines.append(f"[{tag}] {name:56s} {size:8d} B  orig={h_orig}  rebuilt={h_reb}")

    report_text = "\n".join(lines) + "\n"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(report_text)
    return all_ok, report_text


def build_smoke_test_patch(
    romfs: Path,
    codec: PtbrCp932Codec,
    out_build_romfs: Path,
    out_patch_root: Path,
    font_bea_path: Path,
) -> list[str]:
    """Generate a ready-to-boot LayeredFS smoke-test patch for Ryujinx / Switch.

    Patches:
      - `Archive/font.nxonnx32.bea` (30 PT-BR glyphs + dual CMAP)
      - `script.cpk` (`ve_prologue_00.dat` boxes 31, 40, 41 + `mb_prologue_00.dat` line 0)
        with mandatory accent phrase (`ÁÉÍÓÚ âêô ãõ ç À ü …`) and calibration rulers
        (`W`, `i`, `a`, numbered ruler 1..50, 3-line height & Backlog 1188x192 px check)
      - `Archive/lua.nxonnx32.bea` (`lua/dialog.lua` & `lua/option.lua` UTF-8 accent checks)
    """
    if not font_bea_path.exists():
        raise FileNotFoundError(
            f"Patched font not found at {font_bea_path}. Run `python tools/font/patch_bffnt.py` first."
        )

    smoke_translations: dict[str, dict[str, str]] = {
        "script.cpk::ve_prologue_00.dat": {
            # Box 31 (opening NVL screen immediately on New Game -> Haunted dark Bridal)
            "ve_prologue_00#0000": "TESTE PT-BR: ÁÉÍÓÚ âêô ãõ ç À ü …",
            "ve_prologue_00#0001": "áàâãéêíóôõúüç ÁÀÂÃÉÊÍÓÔÕÚÜÇ —– “” ‘’ ºª",
            # Box 40 (first ADV dialogue box: MainText 1278x299 px, Backlog 1188x192 px)
            "ve_prologue_00#0015": "ÁÉÍÓÚ âêô ãõ ç À ü … — “teste” nº 1ª",
            "ve_prologue_00#0016": "12345678901234567890123456789012345678901234567890",
            "ve_prologue_00#0017": "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWW",
            # Box 41 (second ADV dialogue box: narrow/medium width + 3-line Backlog check)
            "ve_prologue_00#0018": "iiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiii",
            "ve_prologue_00#0019": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "ve_prologue_00#0020": "Linha 3: conferir quebra, altura e Backlog (1188x192).",
        },
        "script.cpk::mb_prologue_00.dat": {
            "mb_prologue_00#0000": "TESTE PT-BR (MB): ÁÉÍÓÚ âêô ãõ ç À ü …",
            "mb_prologue_00#0002": "12345678901234567890123456789012345678901234567890",
            "mb_prologue_00#0003": "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWW",
        },
        "Archive/lua.nxonnx32.bea::lua/dialog.lua": {
            "lua_dialog#root.k[75]": "「#s0 #s1」\nÁÉÍÓÚ âêô ãõ ç À ü …\nConfirmar este nome?",
            "lua_dialog#root.k[114]": "\nAssistir ao prólogo?\nÁÉÍÓÚ âêô ãõ ç À ü …",
        },
        "Archive/lua.nxonnx32.bea::lua/option.lua": {
            "lua_option#root.k[97]": "Velocidade do texto — ÁÉÍÓÚ âêô ãõ ç À ü …",
        },
    }

    written = apply_translations_to_romfs(
        romfs=romfs,
        translations_by_source=smoke_translations,
        codec=codec,
        out_build_romfs=out_build_romfs,
        out_patch_root=out_patch_root,
        font_bea_path=font_bea_path,
        rebuild_unchanged=False,
    )

    # Self-verify generated LayeredFS files
    layered_romfs = out_patch_root / "atmosphere" / "contents" / TITLE_ID / "romfs"
    cpk_bytes = (layered_romfs / "script.cpk").read_bytes()
    arc = parse_cpk(cpk_bytes)
    ve_entry = next(e for e in arc.entries if e.path == "ve_prologue_00.dat")
    ve_lines = extract_stcm2l_lines(parse_stcm2l(read_cpk_entry(cpk_bytes, ve_entry)))
    if codec.decode(ve_lines[15].raw_bytes) != smoke_translations["script.cpk::ve_prologue_00.dat"]["ve_prologue_00#0015"]:
        raise RuntimeError("Smoke-test self-verification failed on script.cpk")

    lua_bytes = (layered_romfs / "Archive" / "lua.nxonnx32.bea").read_bytes()
    dlg_entry = next(e for e in parse_bea(lua_bytes) if e.name == "lua/dialog.lua")
    dlg_consts = dict(iter_lua_string_constants(parse_lua_bytecode(extract_bea_entry_bytes(lua_bytes, dlg_entry))))
    if dlg_consts["root.k[114]"] != smoke_translations["Archive/lua.nxonnx32.bea::lua/dialog.lua"]["lua_dialog#root.k[114]"]:
        raise RuntimeError("Smoke-test self-verification failed on lua.nxonnx32.bea")

    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reinsert translations, verify roundtrip, or build smoke-test patch.")
    parser.add_argument("--romfs", type=Path, default=Path("work/dump/romfs"), help="Original extracted romfs/")
    parser.add_argument("--translation-dir", type=Path, default=Path("work/extracted"), help="Directory with translation JSONs")
    parser.add_argument("--out-build", type=Path, default=Path("work/build/romfs"), help="Output directory for rebuilt romfs files")
    parser.add_argument("--out-patch", type=Path, default=Path("work/patch"), help="Output root for LayeredFS atmosphere/ tree")
    parser.add_argument("--font-bea", type=Path, default=Path("work/build/romfs/Archive/font.nxonnx32.bea"), help="Patched font.nxonnx32.bea")
    parser.add_argument("--texture-overrides", type=Path, default=None, help="Optional directory with PNG texture overrides for BNTX reinsertion")
    parser.add_argument("--remap-json", type=Path, default=DEFAULT_REMAP_PATH, help="PT-BR -> CP932 remap table")
    parser.add_argument("--verify-roundtrip", action="store_true", help="Verify 100%% byte-identical roundtrip and write report")
    parser.add_argument("--roundtrip-report", type=Path, default=Path("work/build/M1-roundtrip.txt"), help="Roundtrip report path")
    parser.add_argument("--smoke-test", action="store_true", help="Generate Ryujinx/Switch smoke-test LayeredFS patch")
    args = parser.parse_args(argv)

    codec = PtbrCp932Codec(args.remap_json)

    if args.verify_roundtrip:
        ok, report = verify_roundtrip(args.romfs, codec, args.roundtrip_report)
        # Print summary header (first 25 lines)
        for ln in report.splitlines()[:25]:
            print(ln)
        print(f"\nFull report written to: {args.roundtrip_report}")
        return 0 if ok else 1

    if args.smoke_test:
        written = build_smoke_test_patch(args.romfs, codec, args.out_build, args.out_patch, args.font_bea)
        layered = args.out_patch / "atmosphere" / "contents" / TITLE_ID / "romfs"
        print(f"Smoke-test LayeredFS patch ready at: {layered}")
        for rel in written:
            p = layered / rel
            print(f"  - {rel} ({p.stat().st_size:,} bytes)")
        return 0

    translations = load_active_translations(args.translation_dir)
    if not translations:
        print(f"No active translations found in {args.translation_dir}. Use --verify-roundtrip or --smoke-test.")
        return 0
    written = apply_translations_to_romfs(
        romfs=args.romfs,
        translations_by_source=translations,
        codec=codec,
        out_build_romfs=args.out_build,
        out_patch_root=args.out_patch,
        font_bea_path=args.font_bea if args.font_bea.exists() else None,
        rebuild_unchanged=False,
        texture_overrides_dir=args.texture_overrides,
    )
    print(f"Reinserted {sum(len(v) for v in translations.values())} entries across {len(written)} container(s):")
    for rel in written:
        print(f"  - {rel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
