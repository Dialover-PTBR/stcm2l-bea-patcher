"""Public standalone LayeredFS patch builder (`dialover-ptbr/patcher`, ADR-0004).

Builds the complete PT-BR LayeredFS mod for *DIABOLIK LOVERS GRAND EDITION*
(Nintendo Switch, Title ID `0100BD700E648000`, v0) operating **exclusively** on:
  1. A user-supplied, already-extracted `romfs/` directory (zero keys, zero decryption).
  2. Public translation data from `dialover-ptbr/traducao` (`manifest.json`,
     `text/**/*.csv` without Japanese `source`, `textures/erase_patches/`, and
     `fonts/ManufacturingConsent-Regular.ttf` + `OFL.txt`).

Pipeline executed locally on the user's machine:
  1. Validate `romfs/` and load public CSVs (`id,source_hash,target`) with SHA-256 check.
  2. Patch the user's `Archive/font.nxonnx32.bea` -> PT-BR `main.bffnt` + `font.nxonnx32.bea`.
  3. Extract the 20 localized UI/HUD/Gallery `.bea` archives from `romfs/` and generate
     all 389 texture overrides using `erase_patches/` + local font rendering.
  4. Reinsert all texts (`script.cpk`, `static~*.bea`, `lua.nxonnx32.bea`), apply BFLYT
     layout patches (including the 22 `ve_sp_sound.lyt` `prt1` romaji panes), pack the
     389 texture overrides, and assemble `atmosphere/contents/0100BD700E648000/romfs/`.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.insert.insert_all import TITLE_ID, apply_translations_to_romfs
from tools.insert.ptbr_codec import DEFAULT_REMAP_PATH, PtbrCp932Codec
from tools.release.csv_codec import load_public_translations
from tools.textures.localize_ui import LOCALIZERS, generate_ui_overrides
from tools.textures.pipeline import extract_ui_textures

REQUIRED_ROMFS_FILES = (
    "script.cpk",
    "Archive/font.nxonnx32.bea",
    "Archive/lua.nxonnx32.bea",
)


def validate_romfs_dir(romfs_dir: Path) -> None:
    """Verify that `romfs_dir` looks like a valid extracted Switch `romfs/`."""
    if not romfs_dir.is_dir():
        raise FileNotFoundError(f"Diretório romfs não encontrado: {romfs_dir}")
    missing = [rel for rel in REQUIRED_ROMFS_FILES if not (romfs_dir / rel).is_file()]
    if missing:
        raise FileNotFoundError(
            f"Arquivos obrigatórios ausentes em {romfs_dir}: {', '.join(missing)}. "
            "Certifique-se de apontar --romfs para a pasta romfs/ extraída do seu dump legal."
        )


def build_layeredfs_patch(
    romfs_dir: Path,
    traducao_dir: Path,
    out_dir: Path,
    *,
    work_dir: Path | None = None,
    skip_textures: bool = False,
    verify_manifest: bool = True,
    remap_json: Path = DEFAULT_REMAP_PATH,
) -> dict[str, Any]:
    """Build a complete LayeredFS patch from user `romfs/` + public `traducao/`."""
    validate_romfs_dir(romfs_dir)
    if not (traducao_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"manifest.json não encontrado em {traducao_dir}")

    # 1. Load public CSVs (with SHA-256 verification against manifest.json)
    translations_by_source = load_public_translations(
        traducao_dir,
        strict=True,
        verify_manifest=verify_manifest,
    )
    total_entries = sum(len(v) for v in translations_by_source.values())
    if total_entries == 0:
        raise ValueError(f"Nenhuma entrada traduzida encontrada nos CSVs de {traducao_dir}")

    codec = PtbrCp932Codec(remap_json)

    def _run_in_workspace(ws: Path) -> dict[str, Any]:
        font_build_dir = ws / "font-build"
        build_romfs_dir = ws / "build-romfs"
        textures_dir = ws / "textures"
        overrides_dir = ws / "texture-overrides"

        # 2. Build PT-BR font from the user's own Archive/font.nxonnx32.bea
        orig_font_bea = romfs_dir / "Archive" / "font.nxonnx32.bea"
        patch_bffnt_script = REPO_ROOT / "tools" / "font" / "patch_bffnt.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(patch_bffnt_script),
                "--input-bea",
                str(orig_font_bea),
                "--remap-json",
                str(remap_json),
                "--out-dir",
                str(font_build_dir),
            ],
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Falha ao gerar fonte PT-BR (patch_bffnt retornou {proc.returncode})")

        built_bffnt = font_build_dir / "font" / "main.bffnt"
        built_font_bea = font_build_dir / "romfs" / "Archive" / "font.nxonnx32.bea"

        # 3. Extract & localize UI/HUD/Gallery textures (20 BEAs, 389 overrides)
        texture_stats: dict[str, Any] = {"total_overrides": 0, "by_bea": {}}
        active_overrides_dir: Path | None = None
        if not skip_textures:
            bea_names = [f"{stem}.nxonnx32.bea" for stem in LOCALIZERS.keys()]
            present_beas = [b for b in bea_names if (romfs_dir / "Archive" / b).is_file()]
            if present_beas:
                extract_ui_textures(romfs_dir, textures_dir, bea_names=present_beas)
                erase_patches_dir = traducao_dir / "textures" / "erase_patches"
                texture_stats = generate_ui_overrides(
                    src_textures_dir=textures_dir,
                    out_overrides_dir=overrides_dir,
                    font_path=built_bffnt,
                    only_beas=[b.removesuffix(".nxonnx32.bea") for b in present_beas],
                    erase_patches_dir=erase_patches_dir if erase_patches_dir.is_dir() else None,
                )
                active_overrides_dir = overrides_dir

        # 4. Reinsert texts, layout patches (incl. ve_sp_sound prt1), textures, and font
        written_containers = apply_translations_to_romfs(
            romfs=romfs_dir,
            translations_by_source=translations_by_source,
            codec=codec,
            out_build_romfs=build_romfs_dir,
            out_patch_root=out_dir,
            font_bea_path=built_font_bea,
            apply_layout_patches=True,
            texture_overrides_dir=active_overrides_dir,
        )

        patch_romfs = out_dir / "atmosphere" / "contents" / TITLE_ID / "romfs"
        return {
            "title_id": TITLE_ID,
            "entries_reinserted": total_entries,
            "containers_written": len(written_containers),
            "containers": written_containers,
            "texture_overrides": texture_stats["total_overrides"],
            "texture_by_bea": texture_stats["by_bea"],
            "output_romfs": str(patch_romfs),
        }

    if work_dir is not None:
        work_dir.mkdir(parents=True, exist_ok=True)
        return _run_in_workspace(work_dir)

    with tempfile.TemporaryDirectory(prefix="dialover_ptbr_build_") as tmp:
        return _run_in_workspace(Path(tmp))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Construtor público de mod LayeredFS PT-BR para DIABOLIK LOVERS GRAND EDITION "
            "(opera exclusivamente sobre romfs/ extraído pelo usuário + dados de dialover-ptbr/traducao)."
        )
    )
    parser.add_argument(
        "--romfs",
        type=Path,
        required=True,
        help="Diretório romfs/ extraído legalmente do seu jogo (contendo script.cpk e Archive/)",
    )
    parser.add_argument(
        "--traducao",
        type=Path,
        required=True,
        help="Diretório do repositório público dialover-ptbr/traducao (contendo manifest.json, text/, textures/)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Diretório de saída onde será criada a estrutura atmosphere/contents/0100BD700E648000/romfs/",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Diretório temporário opcional para manter arquivos intermediários (padrão: temporário automático)",
    )
    parser.add_argument(
        "--skip-textures",
        action="store_true",
        help="Pula localização gráfica de texturas (útil para testes rápidos só de texto)",
    )
    parser.add_argument(
        "--no-verify-manifest",
        action="store_true",
        help="Desativa verificação SHA-256 do manifest.json (útil ao testar edições locais nos CSVs)",
    )
    args = parser.parse_args(argv)

    result = build_layeredfs_patch(
        romfs_dir=args.romfs,
        traducao_dir=args.traducao,
        out_dir=args.out,
        work_dir=args.work_dir,
        skip_textures=args.skip_textures,
        verify_manifest=not args.no_verify_manifest,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
