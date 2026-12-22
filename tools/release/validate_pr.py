"""PR/CI validator for the public `dialover-ptbr/traducao` repository.

Validates:
  - Strict UTF-8 (no BOM), exact columns `id,source_hash,target`, 1 entry = 1 line,
    protection against Excel/formula corruption (`=`, `+`, `-`, `@`)
  - No Japanese/CJK residue, valid PT-BR font charset, forbidden grammar patterns
  - Control codes (`#Name[...]`, `#s0`, `{...}`) syntax and preservation vs baseline
  - Box line limits (`max_chars_per_line=42`, `max_lines_per_box=3`)
  - Anti-leak audit (forbidden binaries, keys, images outside `erase_patches/`,
    full plates, and `manifest.json` SHA-256 integrity)
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.release.audit import CJK_RE, audit_public_export
from tools.release.csv_codec import CsvFormatError, read_translation_csv

ASCII_PRINTABLE = {chr(c) for c in range(0x20, 0x7F)}
DEFAULT_ALLOWED_EXTRA = "áàâãéêíóôõúüçÁÀÂÃÉÊÍÓÔÕÚÜÇ…—–“”‘’ºª"
DEFAULT_MAX_CHARS = 42
DEFAULT_MAX_LINES = 3

CONTROL_CODE_RE = re.compile(r"#[A-Za-z_][A-Za-z0-9_]*\[[^\]]*\]|#s[0-9]+|\{[^{}]+\}")
FORBIDDEN_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(tu|vós|vossa|vosso|vossas|vossos|convosco)\b", re.IGNORECASE), "Tratamento é 'você'"),
    (re.compile(r"\w+-[mts]e-ei\b|\w+-[mts]e-ia\b", re.IGNORECASE), "Sem mesóclise"),
)


@dataclass(frozen=True)
class ValidationFinding:
    code: str
    path: str
    message: str

    def format(self) -> str:
        return f"[{self.code}] {self.path}: {self.message}"


def extract_control_codes(text: str) -> Counter[str]:
    return Counter(m.group(0) for m in CONTROL_CODE_RE.finditer(text))


def visible_text(text: str) -> str:
    return CONTROL_CODE_RE.sub("", text)


def _has_unbalanced_braces(text: str) -> bool:
    depth = 0
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return True
    return depth != 0


def validate_csv_file(
    csv_path: Path,
    *,
    rel_label: str | None = None,
    baseline_path: Path | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_lines: int = DEFAULT_MAX_LINES,
    allowed_extra: str = DEFAULT_ALLOWED_EXTRA,
) -> list[ValidationFinding]:
    """Validate a single public CSV file against format, QA, and optional baseline rules."""
    label = rel_label or csv_path.as_posix()
    findings: list[ValidationFinding] = []
    charset = ASCII_PRINTABLE | set(allowed_extra) | {"\n"}

    try:
        rows = read_translation_csv(csv_path, strict=True)
    except CsvFormatError as exc:
        findings.append(ValidationFinding("E_CSV_FORMAT", label, str(exc)))
        return findings

    baseline_rows: list[dict[str, str]] | None = None
    if baseline_path is not None and baseline_path.is_file():
        try:
            baseline_rows = read_translation_csv(baseline_path, strict=True)
        except CsvFormatError as exc:
            findings.append(ValidationFinding("E_BASELINE_CSV", label, str(exc)))
            baseline_rows = None

    if baseline_rows is not None:
        base_ids = [r["id"] for r in baseline_rows]
        curr_ids = [r["id"] for r in rows]
        if base_ids != curr_ids:
            findings.append(
                ValidationFinding(
                    "E_ENTRY_STRUCTURE",
                    label,
                    f"entry ids/order changed relative to baseline ({len(curr_ids)} vs {len(base_ids)})",
                )
            )
        base_by_id = {r["id"]: r for r in baseline_rows}
    else:
        base_by_id = {}

    for row in rows:
        eid = row["id"]
        target = row["target"]
        where = f"{label}#{eid}"

        if base_by_id and eid in base_by_id:
            base_row = base_by_id[eid]
            if row["source_hash"] != base_row["source_hash"]:
                findings.append(
                    ValidationFinding(
                        "E_SOURCE_HASH_MODIFIED",
                        where,
                        f"source_hash changed ({base_row['source_hash']} -> {row['source_hash']})",
                    )
                )
            base_codes = extract_control_codes(base_row["target"])
            curr_codes = extract_control_codes(target)
            if base_codes != curr_codes:
                findings.append(
                    ValidationFinding(
                        "E_CONTROL_CODES",
                        where,
                        f"control codes mismatch vs baseline (expected {dict(base_codes)}, got {dict(curr_codes)})",
                    )
                )

        if not target.strip():
            continue

        if _has_unbalanced_braces(target):
            findings.append(
                ValidationFinding("E_CONTROL_CODES", where, "unbalanced '{' / '}' in target")
            )

        vis = visible_text(target)

        if CJK_RE.search(vis):
            findings.append(
                ValidationFinding("E_JAPANESE_RESIDUE", where, "Japanese/CJK characters in target")
            )

        lines = vis.split("\n")
        if max_lines and len(lines) > max_lines:
            findings.append(
                ValidationFinding("E_LINE_LENGTH", where, f"{len(lines)} lines (max {max_lines})")
            )
        if max_chars:
            for idx, line in enumerate(lines, start=1):
                if len(line) > max_chars:
                    findings.append(
                        ValidationFinding(
                            "E_LINE_LENGTH",
                            where,
                            f"line {idx} has {len(line)} chars (max {max_chars})",
                        )
                    )

        bad_chars = sorted({c for c in vis if c not in charset})
        if bad_chars:
            findings.append(
                ValidationFinding(
                    "E_CHARSET",
                    where,
                    "unsupported font characters: " + " ".join(repr(c) for c in bad_chars),
                )
            )

        for rx, reason in FORBIDDEN_TEXT_PATTERNS:
            m = rx.search(vis)
            if m:
                findings.append(
                    ValidationFinding("E_FORBIDDEN", where, f"{m.group(0)!r}: {reason}")
                )

    return findings


def validate_public_repo(
    traducao_dir: Path,
    *,
    baseline_dir: Path | None = None,
    check_manifest: bool = True,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_lines: int = DEFAULT_MAX_LINES,
) -> list[ValidationFinding]:
    """Validate an entire `dialover-ptbr/traducao` checkout or PR."""
    findings: list[ValidationFinding] = []

    for v in audit_public_export(traducao_dir, check_manifest=check_manifest):
        findings.append(ValidationFinding(v.code, v.path, v.message))

    csv_files = sorted(traducao_dir.rglob("*.csv"))
    for csv_path in csv_files:
        rel = csv_path.relative_to(traducao_dir).as_posix()
        base_csv = (baseline_dir / rel) if baseline_dir is not None else None
        findings.extend(
            validate_csv_file(
                csv_path,
                rel_label=rel,
                baseline_path=base_csv,
                max_chars=max_chars,
                max_lines=max_lines,
            )
        )

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a public dialover-ptbr/traducao checkout or PR."
    )
    parser.add_argument("traducao_dir", type=Path, help="Path to public traducao directory")
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Optional baseline directory (e.g. main branch) to check ID/source_hash/control-code immutability",
    )
    parser.add_argument(
        "--skip-manifest",
        action="store_true",
        help="Skip root manifest.json SHA-256 verification (useful for un-regenerated PR branches)",
    )
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    parser.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES)
    args = parser.parse_args(argv)

    findings = validate_public_repo(
        args.traducao_dir,
        baseline_dir=args.baseline,
        check_manifest=not args.skip_manifest,
        max_chars=args.max_chars,
        max_lines=args.max_lines,
    )
    if findings:
        for f in findings[:50]:
            print(f.format(), file=sys.stderr)
        if len(findings) > 50:
            print(f"... (+{len(findings) - 50} more findings)", file=sys.stderr)
        print(f"FAILED: {len(findings)} finding(s).", file=sys.stderr)
        return 1

    csv_count = len(list(args.traducao_dir.rglob("*.csv")))
    print(f"OK: {csv_count} CSV file(s) and anti-leak audit passed with 0 errors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
