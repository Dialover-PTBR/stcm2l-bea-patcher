"""Reproducible BNTX texture extraction, reinsertion, and roundtrip pipeline (M4.5 / T-0126).

Pipeline:
  Extract:  `Archive/*.nxonnx32.bea` -> `.lyt` (SARC) -> `timg/__Combined.bntx` -> PNGs + `manifest.json`
  Reinsert: PNG overrides -> BNTX -> `.lyt` (SARC, preserving 0x1000 alignment on `.bntx`)
            -> `.nxonnx32.bea` (Zstandard `window_log=21`)

Composes cleanly with `tools/layout/patch_layouts.py`: when applying texture overrides
to an `out_build_romfs` directory where `patch_all_layouts` already wrote expanded
`.bflyt` files, the pipeline reads the already-patched `.bea` from `out_build_romfs`
as its base so `txt1.buf_sz` expansions are never overwritten.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.extract.formats import extract_bea_entry_bytes, parse_bea, rebuild_bea
from tools.layout.patch_layouts import parse_sarc, rebuild_sarc
from tools.textures.bntx import (
    decode_bntx_texture,
    get_texture_raw_bytes,
    parse_bntx,
    rebuild_bntx,
)
from tools.textures.png_io import decode_png_rgba, encode_png_rgba

# Canonical ~37 UI/HUD/Menus/Chapter-Select archives in Archive/*.nxonnx32.bea
UI_TEXTURE_BEAS: tuple[str, ...] = (
    "advTouch.nxonnx32.bea",
    "advUI.nxonnx32.bea",
    "Backlog.nxonnx32.bea",
    "chapterselect.nxonnx32.bea",
    "chaptertitle.nxonnx32.bea",
    "chara_common.nxonnx32.bea",
    "charasel_back.nxonnx32.bea",
    "charasel_front.nxonnx32.bea",
    "dialog.nxonnx32.bea",
    "eyecatch.nxonnx32.bea",
    "familyselect.nxonnx32.bea",
    "familyselect_bg.nxonnx32.bea",
    "familyselect_top.nxonnx32.bea",
    "keyhelp.nxonnx32.bea",
    "nameentry.nxonnx32.bea",
    "opt_base.nxonnx32.bea",
    "opt_cursor.nxonnx32.bea",
    "opt_help.nxonnx32.bea",
    "opt_key.nxonnx32.bea",
    "opt_system.nxonnx32.bea",
    "opt_voice.nxonnx32.bea",
    "opt_volume.nxonnx32.bea",
    "rights.nxonnx32.bea",
    "saveload.nxonnx32.bea",
    "sp_back.nxonnx32.bea",
    "sp_event.nxonnx32.bea",
    "sp_heaven.nxonnx32.bea",
    "sp_heaven_front.nxonnx32.bea",
    "sp_menu.nxonnx32.bea",
    "sp_movie.nxonnx32.bea",
    "sp_profile.nxonnx32.bea",
    "sp_profile_front.nxonnx32.bea",
    "sp_sound.nxonnx32.bea",
    "status.nxonnx32.bea",
    "systemmenu.nxonnx32.bea",
    "title.nxonnx32.bea",
    "titleselect.nxonnx32.bea",
)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _bea_stem(bea_name: str) -> str:
    base = bea_name.rsplit("/", 1)[-1]
    if base.endswith(".nxonnx32.bea"):
        return base[: -len(".nxonnx32.bea")]
    if base.endswith(".bea"):
        return base[:-4]
    return base


def _lyt_stem(lyt_name: str) -> str:
    base = lyt_name.rsplit("/", 1)[-1]
    return base[:-4] if base.endswith(".lyt") else base


def _safe_tex_filename(tex_name: str) -> str:
    # Replace only characters invalid on Windows/POSIX paths
    safe = tex_name.replace("/", "_").replace("\\", "_").replace(":", "_")
    return f"{safe}.png"


def inspect_bea_textures(bea_bytes: bytes, bea_rel: str = "") -> list[dict[str, Any]]:
    """Inspect all `.lyt` -> `.bntx` subtextures in a `.bea` archive without decoding pixels."""
    records: list[dict[str, Any]] = []
    for be in parse_bea(bea_bytes):
        if not be.name.endswith(".lyt"):
            continue
        sarc = parse_sarc(extract_bea_entry_bytes(bea_bytes, be))
        for se in sarc.entries:
            if not se.name.endswith(".bntx"):
                continue
            bntx = parse_bntx(se.data)
            for tex in bntx.textures:
                raw = get_texture_raw_bytes(bntx, tex)
                records.append(
                    {
                        "bea_rel": bea_rel,
                        "lyt_name": be.name,
                        "bntx_name": se.name,
                        "tex_name": tex.name,
                        "format_code": f"{tex.fmt:#06x}",
                        "format": tex.fmt_name,
                        "width": tex.width,
                        "height": tex.height,
                        "mip_count": tex.mip_count,
                        "tile_mode": tex.tile_mode,
                        "block_height_log2": tex.block_height_log2,
                        "comp_sel": f"{tex.comp_sel:#010x}",
                        "image_size": tex.image_size,
                        "sha256_raw": _sha256_hex(raw),
                    }
                )
    return records


def extract_bea_textures(
    bea_path: Path,
    out_dir: Path,
    bea_rel: str | None = None,
) -> list[dict[str, Any]]:
    """Extract all BNTX subtextures from a `.bea` archive to PNGs under `out_dir`."""
    rel = bea_rel or f"Archive/{bea_path.name}"
    stem = _bea_stem(bea_path.name)
    bea_bytes = bea_path.read_bytes()
    manifest_entries: list[dict[str, Any]] = []

    for be in parse_bea(bea_bytes):
        if not be.name.endswith(".lyt"):
            continue
        lyt_dir = out_dir / stem / _lyt_stem(be.name)
        sarc = parse_sarc(extract_bea_entry_bytes(bea_bytes, be))
        for se in sarc.entries:
            if not se.name.endswith(".bntx"):
                continue
            bntx = parse_bntx(se.data)
            for tex in bntx.textures:
                rgba = decode_bntx_texture(bntx, tex)
                png_bytes = encode_png_rgba(tex.width, tex.height, rgba)
                lyt_dir.mkdir(parents=True, exist_ok=True)
                fname = _safe_tex_filename(tex.name)
                png_path = lyt_dir / fname
                png_path.write_bytes(png_bytes)
                raw = get_texture_raw_bytes(bntx, tex)
                manifest_entries.append(
                    {
                        "bea_rel": rel,
                        "lyt_name": be.name,
                        "bntx_name": se.name,
                        "tex_name": tex.name,
                        "png_rel": str(png_path.relative_to(out_dir)).replace("\\", "/"),
                        "format_code": f"{tex.fmt:#06x}",
                        "format": tex.fmt_name,
                        "width": tex.width,
                        "height": tex.height,
                        "mip_count": tex.mip_count,
                        "block_height_log2": tex.block_height_log2,
                        "comp_sel": f"{tex.comp_sel:#010x}",
                        "image_size": tex.image_size,
                        "sha256_raw": _sha256_hex(raw),
                        "sha256_rgba": _sha256_hex(rgba),
                    }
                )
    return manifest_entries


def extract_ui_textures(
    romfs: Path,
    out_dir: Path,
    bea_names: list[str] | None = None,
) -> dict[str, Any]:
    """Extract UI `.bea` BNTX textures to `out_dir` and write `out_dir/manifest.json`."""
    names = bea_names if bea_names is not None else list(UI_TEXTURE_BEAS)
    all_entries: list[dict[str, Any]] = []
    for name in names:
        bea_rel = name if "/" in name else f"Archive/{name}"
        bea_path = romfs / bea_rel
        if not bea_path.exists():
            raise FileNotFoundError(f"BEA archive not found: {bea_path}")
        all_entries.extend(extract_bea_textures(bea_path, out_dir, bea_rel=bea_rel))

    manifest = {
        "schema_version": 1,
        "romfs": str(romfs).replace("\\", "/"),
        "texture_count": len(all_entries),
        "textures": all_entries,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


def patch_lyt_textures(
    lyt_bytes: bytes,
    tex_png_overrides: dict[str, bytes],
) -> tuple[bytes, int]:
    """Patch BNTX subtextures inside a `.lyt` SARC using `{tex_name: png_bytes}`.

    Preserves 0x1000 alignment on `.bntx` entries via `rebuild_sarc`.
    Returns `(patched_lyt_bytes, num_replaced)`.
    """
    if not tex_png_overrides:
        return lyt_bytes, 0

    sarc = parse_sarc(lyt_bytes)
    sarc_repls: dict[str, bytes] = {}
    replaced = 0

    for se in sarc.entries:
        if not se.name.endswith(".bntx"):
            continue
        bntx = parse_bntx(se.data)
        present = {t.name: t for t in bntx.textures}
        rgba_repls: dict[str, bytes] = {}
        for tex_name, png_bytes in tex_png_overrides.items():
            if tex_name not in present:
                continue
            tex = present[tex_name]
            w, h, rgba = decode_png_rgba(png_bytes)
            if (w, h) != (tex.width, tex.height):
                raise ValueError(
                    f"PNG dimensions {w}x{h} do not match BNTX texture {tex_name!r} ({tex.width}x{tex.height})"
                )
            rgba_repls[tex_name] = rgba

        if rgba_repls:
            new_bntx = rebuild_bntx(bntx, rgba_replacements=rgba_repls)
            if new_bntx != se.data:
                sarc_repls[se.name] = new_bntx
                replaced += len(rgba_repls)

    if not sarc_repls:
        return lyt_bytes, 0
    return rebuild_sarc(sarc, sarc_repls), replaced


def patch_bea_textures(
    orig_bea: bytes,
    lyt_overrides: dict[str, dict[str, bytes]],
) -> tuple[bytes, int]:
    """Patch BNTX subtextures across `.lyt` entries inside a `.bea` archive.

    `lyt_overrides` maps either full entry name (`"layout/ve_advUI.lyt"`) or stem
    (`"ve_advUI"`) -> `{tex_name: png_bytes}`.
    Returns `(patched_bea_bytes, total_textures_replaced)`.
    """
    if not lyt_overrides:
        return orig_bea, 0

    bea_repls: dict[str, bytes] = {}
    total_replaced = 0
    for be in parse_bea(orig_bea):
        if not be.name.endswith(".lyt"):
            continue
        overrides = lyt_overrides.get(be.name) or lyt_overrides.get(_lyt_stem(be.name))
        if not overrides:
            continue
        raw_lyt = extract_bea_entry_bytes(orig_bea, be)
        patched_lyt, count = patch_lyt_textures(raw_lyt, overrides)
        if patched_lyt != raw_lyt:
            bea_repls[be.name] = patched_lyt
            total_replaced += count

    if not bea_repls:
        return orig_bea, 0
    return rebuild_bea(orig_bea, bea_repls), total_replaced


def load_texture_overrides(overrides_dir: Path) -> dict[str, dict[str, dict[str, bytes]]]:
    """Load PNG overrides from `overrides_dir`.

    Supports two conventions:
      1. Explicit `overrides.json` mapping:
         `{"Archive/advUI.nxonnx32.bea": {"layout/ve_advUI.lyt": {"UI_06_1^u": "rel/path.png"}}}`
      2. Directory convention matching `extract` output:
         `<overrides_dir>/<bea_stem>/<lyt_stem>/<tex_name>.png`
         (e.g. `advUI/ve_advUI/UI_06_1^u.png` -> `Archive/advUI.nxonnx32.bea`, `ve_advUI`, `UI_06_1^u`).
    """
    if not overrides_dir.exists():
        return {}

    result: dict[str, dict[str, dict[str, bytes]]] = {}
    manifest_path = overrides_dir / "overrides.json"
    if manifest_path.is_file():
        spec = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        for bea_rel, lyt_map in spec.items():
            for lyt_key, tex_map in lyt_map.items():
                for tex_name, rel_png in tex_map.items():
                    png_path = overrides_dir / rel_png
                    if not png_path.is_file():
                        raise FileNotFoundError(f"Override PNG not found: {png_path}")
                    result.setdefault(bea_rel, {}).setdefault(lyt_key, {})[tex_name] = png_path.read_bytes()
        return result

    for png_path in sorted(overrides_dir.rglob("*.png")):
        rel_parts = png_path.relative_to(overrides_dir).parts
        if len(rel_parts) != 3:
            continue
        bea_stem, lyt_stem, fname = rel_parts
        bea_rel = f"Archive/{bea_stem}.nxonnx32.bea"
        tex_name = fname[:-4]  # strip .png
        result.setdefault(bea_rel, {}).setdefault(lyt_stem, {})[tex_name] = png_path.read_bytes()
    return result


def apply_texture_overrides(
    romfs: Path,
    out_build_romfs: Path,
    overrides_dir: Path,
    skip_missing: bool = False,
) -> tuple[list[str], int]:
    """Apply PNG texture overrides from `overrides_dir` into `out_build_romfs`.

    Crucially, if `out_build_romfs / bea_rel` already exists (e.g. written earlier
    by `tools/layout/patch_layouts.py`), it patches that file in place so layout
    `txt1.buf_sz` expansions and texture overrides compose cleanly.
    """
    overrides_by_bea = load_texture_overrides(overrides_dir)
    if not overrides_by_bea:
        return [], 0

    written: list[str] = []
    total_replaced = 0

    for bea_rel, lyt_map in sorted(overrides_by_bea.items()):
        existing_build = out_build_romfs / bea_rel
        src_path = existing_build if existing_build.is_file() else (romfs / bea_rel)
        if not src_path.is_file():
            if skip_missing:
                continue
            raise FileNotFoundError(f"Source BEA archive not found for texture override: {src_path}")

        orig_bea = src_path.read_bytes()
        patched_bea, count = patch_bea_textures(orig_bea, lyt_map)
        if count > 0:
            dest = out_build_romfs / bea_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(patched_bea)
            written.append(bea_rel)
            total_replaced += count

    return written, total_replaced


def verify_texture_roundtrip(
    romfs: Path,
    bea_names: list[str] | None = None,
    test_mutation: bool = True,
) -> dict[str, Any]:
    """Verify 100% byte-identical roundtrip (BEA -> LYT/SARC -> BNTX -> rebuild) across UI archives.

    When `test_mutation=True`, also performs an in-memory PNG decode -> pixel edit ->
    re-encode -> BNTX -> SARC (checking 0x1000 `.bntx` alignment) -> BEA -> re-extract
    check on the first available texture.
    """
    names = bea_names if bea_names is not None else list(UI_TEXTURE_BEAS)
    beas_checked = 0
    beas_ok = 0
    lyts_checked = 0
    lyts_ok = 0
    bntx_checked = 0
    bntx_ok = 0
    textures_checked = 0
    mismatches: list[str] = []
    mutation_ok: bool | None = None
    mutation_target: str | None = None

    for name in names:
        bea_rel = name if "/" in name else f"Archive/{name}"
        bea_path = romfs / bea_rel
        if not bea_path.is_file():
            mismatches.append(f"MISSING: {bea_rel}")
            continue
        orig_bea = bea_path.read_bytes()
        beas_checked += 1
        bea_repls: dict[str, bytes] = {}

        for be in parse_bea(orig_bea):
            if not be.name.endswith(".lyt"):
                continue
            lyts_checked += 1
            orig_lyt = extract_bea_entry_bytes(orig_bea, be)
            sarc = parse_sarc(orig_lyt)
            sarc_repls: dict[str, bytes] = {}
            for se in sarc.entries:
                if not se.name.endswith(".bntx"):
                    continue
                bntx_checked += 1
                bntx = parse_bntx(se.data)
                textures_checked += len(bntx.textures)
                raw_same = {t.name: get_texture_raw_bytes(bntx, t) for t in bntx.textures}
                rebuilt_bntx = rebuild_bntx(bntx, raw_replacements=raw_same)
                if rebuilt_bntx == se.data:
                    bntx_ok += 1
                else:
                    mismatches.append(f"BNTX mismatch: {bea_rel}::{be.name}::{se.name}")
                sarc_repls[se.name] = rebuilt_bntx

                # Run one live in-memory mutation roundtrip check
                if test_mutation and mutation_ok is None and bntx.textures:
                    t0 = bntx.textures[0]
                    mutation_target = f"{bea_rel}::{be.name}::{t0.name} ({t0.fmt_name} {t0.width}x{t0.height})"
                    rgba0 = bytearray(decode_bntx_texture(bntx, t0))
                    # Flip top-left 4x4 block pixels to high-contrast color
                    for py in range(min(4, t0.height)):
                        for px in range(min(4, t0.width)):
                            off = (py * t0.width + px) * 4
                            rgba0[off] = 255 - rgba0[off]
                            rgba0[off + 1] = 255 - rgba0[off + 1]
                            rgba0[off + 2] = 255 - rgba0[off + 2]
                            rgba0[off + 3] = 255
                    png_mut = encode_png_rgba(t0.width, t0.height, rgba0)
                    mut_bea, rep_cnt = patch_bea_textures(orig_bea, {be.name: {t0.name: png_mut}})
                    # Verify SARC .bntx alignment 0x1000 & decoded pixel change
                    be_rt = next(e for e in parse_bea(mut_bea) if e.name == be.name)
                    sarc_rt = parse_sarc(extract_bea_entry_bytes(mut_bea, be_rt))
                    se_rt = next(e for e in sarc_rt.entries if e.name == se.name)
                    aligned_ok = ((sarc_rt.data_offset + se_rt.orig_rel_start) % 0x1000) == 0
                    bntx_rt = parse_bntx(se_rt.data)
                    t0_rt = bntx_rt.get(t0.name)
                    rgba_rt = decode_bntx_texture(bntx_rt, t0_rt) if t0_rt else b""
                    mutation_ok = (
                        rep_cnt == 1
                        and aligned_ok
                        and len(rgba_rt) == len(rgba0)
                        and rgba_rt != decode_bntx_texture(bntx, t0)
                    )

            rebuilt_lyt = rebuild_sarc(sarc, sarc_repls)
            if rebuilt_lyt == orig_lyt:
                lyts_ok += 1
            else:
                mismatches.append(f"LYT/SARC mismatch: {bea_rel}::{be.name}")
            bea_repls[be.name] = rebuilt_lyt

        rebuilt_bea = rebuild_bea(orig_bea, bea_repls)
        if rebuilt_bea == orig_bea:
            beas_ok += 1
        else:
            mismatches.append(f"BEA mismatch: {bea_rel}")

    return {
        "ok": (len(mismatches) == 0) and (mutation_ok is not False),
        "beas_checked": beas_checked,
        "beas_ok": beas_ok,
        "lyts_checked": lyts_checked,
        "lyts_ok": lyts_ok,
        "bntx_checked": bntx_checked,
        "bntx_ok": bntx_ok,
        "textures_checked": textures_checked,
        "mutation_ok": mutation_ok,
        "mutation_target": mutation_target,
        "mismatches": mismatches,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Switch BNTX texture extraction, reinsertion & roundtrip CLI.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect BNTX metadata in UI .bea archives")
    p_ins.add_argument("--romfs", type=Path, default=Path("work/dump/romfs"))
    p_ins.add_argument("--bea", nargs="*", default=None, help="Specific .bea filenames (default: all UI BEAs)")

    p_ext = sub.add_parser("extract", help="Extract BNTX subtextures to PNGs + manifest.json")
    p_ext.add_argument("--romfs", type=Path, default=Path("work/dump/romfs"))
    p_ext.add_argument("--out", type=Path, default=Path("work/textures"))
    p_ext.add_argument("--bea", nargs="*", default=None, help="Specific .bea filenames (default: all UI BEAs)")

    p_app = sub.add_parser("apply", help="Apply PNG texture overrides into build romfs")
    p_app.add_argument("--romfs", type=Path, default=Path("work/dump/romfs"))
    p_app.add_argument("--overrides", type=Path, required=True)
    p_app.add_argument("--out-build", type=Path, default=Path("work/build/romfs"))

    p_ver = sub.add_parser("verify", help="Verify 100%% byte-identical roundtrip + live mutation check")
    p_ver.add_argument("--romfs", type=Path, default=Path("work/dump/romfs"))
    p_ver.add_argument("--bea", nargs="*", default=None)

    args = parser.parse_args(argv)

    if args.cmd == "inspect":
        names = args.bea if args.bea else list(UI_TEXTURE_BEAS)
        total = 0
        for name in names:
            bea_rel = name if "/" in name else f"Archive/{name}"
            recs = inspect_bea_textures((args.romfs / bea_rel).read_bytes(), bea_rel=bea_rel)
            total += len(recs)
            print(f"{bea_rel}: {len(recs)} textures")
        print(f"Total: {total} textures across {len(names)} archives")
        return 0

    if args.cmd == "extract":
        manifest = extract_ui_textures(args.romfs, args.out, bea_names=args.bea)
        print(f"Extracted {manifest['texture_count']} textures to {args.out} (manifest.json written)")
        return 0

    if args.cmd == "apply":
        written, count = apply_texture_overrides(args.romfs, args.out_build, args.overrides)
        print(f"Replaced {count} texture(s) across {len(written)} archive(s):")
        for rel in written:
            print(f"  - {rel}")
        return 0

    if args.cmd == "verify":
        res = verify_texture_roundtrip(args.romfs, bea_names=args.bea, test_mutation=True)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["ok"] else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
