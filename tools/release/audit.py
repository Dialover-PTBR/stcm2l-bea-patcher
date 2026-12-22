"""Automatic anti-leak auditor for public release exports (ADR-0003 / ADR-0004).

Blocks export with an explicit list of `AuditViolation` entries if it detects:
  - Japanese/CJK residue in any text/CSV/JSON/Markdown file
  - Forbidden CSV columns (`source`, `notes`, `context`, ...) or BOM/formula corruption
  - Switch encryption keys (`prod.keys`, `title.keys`, key material patterns)
  - Proprietary game binaries (`.nsp`, `.xci`, `.nca`, `.nso`, `.bea`, `.cpk`, `.bffnt`, ...)
  - Images outside `textures/erase_patches/`
  - Full-plate / non-CIELAB images or unlisted PNGs inside `textures/erase_patches/`
  - `manifest.json` SHA-256 mismatch or unlisted files
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from pathlib import Path

from tools.release.csv_codec import CsvFormatError, read_translation_csv
from tools.textures.png_io import decode_png_rgba

CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

FORBIDDEN_EXTENSIONS: frozenset[str] = frozenset({
    ".nsp",
    ".xci",
    ".nca",
    ".nso",
    ".nro",
    ".kip",
    ".bea",
    ".cpk",
    ".bffnt",
    ".bntx",
    ".lyt",
    ".bin",
    ".lua",
    ".keys",
    ".key",
    ".tik",
    ".cert",
})

IMAGE_EXTENSIONS: frozenset[str] = frozenset({
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tga",
    ".dds",
    ".gif",
})

TEXT_SCAN_EXTENSIONS: frozenset[str] = frozenset({
    ".csv",
    ".json",
    ".md",
    ".txt",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".py",
    ".keys",
    ".key",
})

FORBIDDEN_PATH_TOKENS: tuple[str, ...] = (
    "prod.keys",
    "title.keys",
    "console.keys",
    "romfs",
    "exefs",
    "nb-edits",
    "nb_edits",
    "texture-overrides",
    "texture_overrides",
    "clean-plates",
    "clean_plates",
    "full_plate",
)

KEY_MATERIAL_RE = re.compile(
    r"(?i)\b(?:master_key_[0-9a-f]{2}|header_key|titlekek_[0-9a-f]{2}|"
    r"aes_kek_generation_source|key_area_key_application_[0-9a-f]{2})\s*="
)

ERASE_PATCHES_PREFIX = "textures/erase_patches/"


@dataclass(frozen=True)
class AuditViolation:
    code: str
    path: str
    message: str

    def format(self) -> str:
        return f"[{self.code}] {self.path}: {self.message}"


class AntiLeakError(RuntimeError):
    """Raised when the anti-leak auditor detects one or more violations."""

    def __init__(self, violations: list[AuditViolation]):
        self.violations = violations
        summary = "\n".join(v.format() for v in violations[:20])
        if len(violations) > 20:
            summary += f"\n... (+{len(violations) - 20} more violations)"
        super().__init__(f"Anti-leak audit failed with {len(violations)} violation(s):\n{summary}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def audit_public_export(
    export_dir: Path,
    *,
    max_erase_coverage_pct: float = 95.0,
    check_manifest: bool = True,
) -> list[AuditViolation]:
    """Audit a public export directory and return all anti-leak violations."""
    violations: list[AuditViolation] = []
    if not export_dir.is_dir():
        violations.append(AuditViolation("E_MISSING_DIR", str(export_dir), "export directory does not exist"))
        return violations

    all_files = sorted(p for p in export_dir.rglob("*") if p.is_file())
    rel_map = {p.relative_to(export_dir).as_posix(): p for p in all_files}

    # 1. File extension, forbidden path tokens, and image placement checks
    erase_pngs_on_disk: set[str] = set()
    for rel, path in rel_map.items():
        low_rel = rel.lower()
        parts = set(low_rel.split("/"))
        ext = path.suffix.lower()

        if ext in FORBIDDEN_EXTENSIONS:
            violations.append(
                AuditViolation("E_FORBIDDEN_BINARY", rel, f"forbidden file extension {ext!r}")
            )

        for token in FORBIDDEN_PATH_TOKENS:
            if token in parts or token in path.name.lower():
                violations.append(
                    AuditViolation("E_FORBIDDEN_PATH", rel, f"forbidden path/filename token {token!r}")
                )

        if ext in IMAGE_EXTENSIONS:
            if not rel.startswith(ERASE_PATCHES_PREFIX):
                violations.append(
                    AuditViolation(
                        "E_IMAGE_OUTSIDE_ERASE_PATCHES",
                        rel,
                        f"image file outside '{ERASE_PATCHES_PREFIX}' is forbidden",
                    )
                )
            elif ext != ".png":
                violations.append(
                    AuditViolation(
                        "E_IMAGE_FORMAT",
                        rel,
                        f"erase_patches only permits PNG cutouts, found {ext!r}",
                    )
                )
            else:
                erase_pngs_on_disk.add(rel[len(ERASE_PATCHES_PREFIX):])

        # 2. CSV strict validation
        if ext == ".csv":
            try:
                rows = read_translation_csv(path, strict=True)
            except CsvFormatError as exc:
                violations.append(AuditViolation("E_CSV_FORMAT", rel, str(exc)))
                rows = []
            for row in rows:
                if CJK_RE.search(row["target"]):
                    violations.append(
                        AuditViolation(
                            "E_JAPANESE_LEAK",
                            f"{rel}#{row['id']}",
                            "Japanese/CJK characters detected in public CSV target",
                        )
                    )

        # 3. Text scan for CJK residue and Switch key material
        if ext in TEXT_SCAN_EXTENSIONS:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                violations.append(AuditViolation("E_ENCODING", rel, f"non-UTF-8 text file ({exc})"))
                continue
            if ext != ".csv" and CJK_RE.search(text):
                violations.append(
                    AuditViolation(
                        "E_JAPANESE_LEAK",
                        rel,
                        "Japanese/CJK characters detected in public text file",
                    )
                )
            if KEY_MATERIAL_RE.search(text):
                violations.append(
                    AuditViolation(
                        "E_KEY_MATERIAL",
                        rel,
                        "Switch key material pattern detected",
                    )
                )

    # 4. Validate textures/erase_patches/manifest.json and every cutout
    ep_manifest_rel = f"{ERASE_PATCHES_PREFIX}manifest.json"
    ep_manifest_path = export_dir / ep_manifest_rel
    if erase_pngs_on_disk or ep_manifest_path.is_file():
        if not ep_manifest_path.is_file():
            violations.append(
                AuditViolation("E_ERASE_MANIFEST", ep_manifest_rel, "erase_patches/manifest.json missing")
            )
        else:
            try:
                ep_manifest = json.loads(ep_manifest_path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                violations.append(
                    AuditViolation("E_ERASE_MANIFEST", ep_manifest_rel, f"invalid JSON: {exc}")
                )
                ep_manifest = {}

            if not isinstance(ep_manifest, dict):
                violations.append(
                    AuditViolation("E_ERASE_MANIFEST", ep_manifest_rel, "manifest root must be an object")
                )
                ep_manifest = {}

            manifest_keys = set(ep_manifest.keys())
            for stray in sorted(erase_pngs_on_disk - manifest_keys):
                violations.append(
                    AuditViolation(
                        "E_UNLISTED_ERASE_PATCH",
                        f"{ERASE_PATCHES_PREFIX}{stray}",
                        "PNG in erase_patches is not listed in erase_patches/manifest.json",
                    )
                )
            for key, meta in sorted(ep_manifest.items()):
                ep_rel = f"{ERASE_PATCHES_PREFIX}{key}"
                if not isinstance(meta, dict):
                    violations.append(AuditViolation("E_ERASE_MANIFEST", ep_rel, "manifest entry must be an object"))
                    continue
                if meta.get("mode") == "full_plate":
                    violations.append(
                        AuditViolation("E_FULL_PLATE_FORBIDDEN", ep_rel, "full_plate entry is forbidden in public release")
                    )
                if "delta_e" not in meta or "coverage_pct" not in meta:
                    violations.append(
                        AuditViolation(
                            "E_ERASE_NOT_CIELAB",
                            ep_rel,
                            "erase_patch entry missing CIELAB metadata ('delta_e' / 'coverage_pct')",
                        )
                    )
                else:
                    cov = float(meta["coverage_pct"])
                    if cov <= 0.0 or cov > max_erase_coverage_pct:
                        violations.append(
                            AuditViolation(
                                "E_ERASE_COVERAGE",
                                ep_rel,
                                f"coverage_pct={cov:.2f}% outside allowed (0, {max_erase_coverage_pct:.1f}%]",
                            )
                        )
                png_path = export_dir / ep_rel
                if not png_path.is_file():
                    violations.append(
                        AuditViolation("E_MISSING_ERASE_PATCH", ep_rel, "PNG listed in erase_patches/manifest.json is missing")
                    )
                else:
                    try:
                        w, h, _ = decode_png_rgba(png_path.read_bytes())
                        mw, mh = int(meta.get("w", -1)), int(meta.get("h", -1))
                        if (w, h) != (mw, mh):
                            violations.append(
                                AuditViolation(
                                    "E_ERASE_DIMS",
                                    ep_rel,
                                    f"PNG dimensions ({w}x{h}) do not match manifest ({mw}x{mh})",
                                )
                            )
                    except Exception as exc:  # noqa: BLE001
                        violations.append(
                            AuditViolation("E_ERASE_PNG", ep_rel, f"invalid PNG: {exc}")
                        )

    # 5. Root manifest.json SHA-256 verification
    if check_manifest:
        root_manifest_path = export_dir / "manifest.json"
        if not root_manifest_path.is_file():
            violations.append(AuditViolation("E_MANIFEST", "manifest.json", "root manifest.json missing"))
        else:
            try:
                root_manifest = json.loads(root_manifest_path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                violations.append(AuditViolation("E_MANIFEST", "manifest.json", f"invalid JSON: {exc}"))
                root_manifest = {}

            listed = root_manifest.get("files", {})
            if not isinstance(listed, dict):
                violations.append(AuditViolation("E_MANIFEST", "manifest.json", "'files' must be an object"))
                listed = {}

            actual_non_manifest = {r for r in rel_map if r != "manifest.json"}
            for extra in sorted(actual_non_manifest - set(listed.keys())):
                violations.append(
                    AuditViolation("E_MANIFEST_UNLISTED", extra, "file present in export but missing from manifest.json")
                )
            for rel, meta in sorted(listed.items()):
                fpath = export_dir / rel
                if not fpath.is_file():
                    violations.append(
                        AuditViolation("E_MANIFEST_MISSING", rel, "file listed in manifest.json is missing on disk")
                    )
                    continue
                actual_sha = _sha256_bytes(fpath.read_bytes())
                expected_sha = meta.get("sha256", "") if isinstance(meta, dict) else ""
                if actual_sha != expected_sha:
                    violations.append(
                        AuditViolation(
                            "E_MANIFEST_SHA256",
                            rel,
                            f"SHA-256 mismatch (expected {expected_sha}, got {actual_sha})",
                        )
                    )

    return violations
