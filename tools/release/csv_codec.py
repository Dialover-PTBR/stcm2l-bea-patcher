"""Public CSV codec (`id,source_hash,target`) for `dialover-ptbr/traducao`.

Design rules (ADR-0004):
  - UTF-8 WITHOUT BOM, LF line endings.
  - Exact 3 columns: `id,source_hash,target` (never `source`, `notes`, `context`).
  - 1 entry = 1 physical line: `\\`, `\\n`, `\\r` are escaped on write and
    losslessly unescaped on read.
  - Protects against Excel corruption (UTF-8 BOM, non-UTF-8 encoding,
    semicolon delimiter, formula prefixes `=`, `+`, `-`, `@`).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any, Sequence

CSV_COLUMNS: tuple[str, str, str] = ("id", "source_hash", "target")
FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@")
SOURCE_HASH_RE = re.compile(r"^[0-9a-f]{16}$")
UTF8_BOM = b"\xef\xbb\xbf"


class CsvFormatError(ValueError):
    """Raised when a public translation CSV violates format or safety rules."""


def escape_target(text: str) -> str:
    """Escape backslashes and line breaks so every entry occupies one CSV line."""
    return (
        text.replace("\\", "\\\\")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )


def unescape_target(text: str) -> str:
    """Inverse of `escape_target` (lossless roundtrip for any string)."""
    if "\\" not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt == "r":
                out.append("\r")
                i += 2
                continue
            if nxt == "\\":
                out.append("\\")
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def has_formula_prefix(value: str) -> bool:
    """Return True if a cell starts with a spreadsheet formula prefix."""
    return bool(value) and value[0] in FORMULA_PREFIXES


def _validate_row_fields(
    entry_id: str,
    src_hash: str,
    target_escaped: str,
    *,
    row_num: int,
    label: str,
) -> None:
    if not entry_id or entry_id.strip() != entry_id:
        raise CsvFormatError(f"{label}:{row_num}: invalid or empty id {entry_id!r}")
    if not SOURCE_HASH_RE.match(src_hash):
        raise CsvFormatError(
            f"{label}:{row_num}: invalid source_hash {src_hash!r} (expected 16 lowercase hex chars)"
        )
    for col_name, val in (("id", entry_id), ("source_hash", src_hash), ("target", target_escaped)):
        if has_formula_prefix(val):
            raise CsvFormatError(
                f"{label}:{row_num}: column {col_name!r} starts with forbidden formula prefix {val[0]!r}"
            )
        if "\n" in val or "\r" in val:
            raise CsvFormatError(
                f"{label}:{row_num}: column {col_name!r} contains raw line break (must use literal \\n)"
            )


def write_translation_csv(entries: Sequence[dict[str, Any]], dest: Path) -> int:
    """Export translation entries to a clean UTF-8 (no BOM) CSV with exact columns.

    Only `id`, `source_hash`, and `target` are written. `source`, `notes`,
    `context`, `speaker`, and `status` are NEVER written.
    """
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=",", quotechar='"', quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)

    seen_ids: set[str] = set()
    count = 0
    for idx, entry in enumerate(entries, start=2):
        entry_id = str(entry.get("id", ""))
        src_hash = str(entry.get("source_hash", ""))
        raw_target = str(entry.get("target", ""))
        escaped = escape_target(raw_target)

        _validate_row_fields(entry_id, src_hash, escaped, row_num=idx, label=str(dest))
        if entry_id in seen_ids:
            raise CsvFormatError(f"{dest}:{idx}: duplicate id {entry_id!r}")
        seen_ids.add(entry_id)

        writer.writerow((entry_id, src_hash, escaped))
        count += 1

    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(buf.getvalue().encode("utf-8"))
    return count


def read_translation_csv(path: Path, *, strict: bool = True) -> list[dict[str, str]]:
    """Read and validate a public translation CSV.

    In `strict=True` mode (default), rejects UTF-8 BOM, non-UTF-8 encoding,
    semicolon-delimited Excel exports, extra/missing columns, duplicate IDs,
    raw multiline cells, invalid `source_hash`, and formula prefixes (`=`, `+`, `-`, `@`).
    """
    raw = path.read_bytes()
    if raw.startswith(UTF8_BOM):
        if strict:
            raise CsvFormatError(f"{path}: UTF-8 BOM detected (save as UTF-8 without BOM)")
        raw = raw[len(UTF8_BOM):]

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CsvFormatError(f"{path}: file is not valid UTF-8 ({exc})") from exc

    # Normalize CRLF to LF for parsing; raw newlines inside quoted cells are still caught below.
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        raise CsvFormatError(f"{path}: stray CR (\\r) character detected")

    reader = csv.reader(io.StringIO(text), delimiter=",", quotechar='"')
    try:
        header = next(reader)
    except StopIteration as exc:
        raise CsvFormatError(f"{path}: empty CSV file") from exc

    if len(header) == 1 and ";" in header[0]:
        raise CsvFormatError(
            f"{path}: semicolon-delimited header {header[0]!r} detected (Excel locale corruption; use comma)"
        )
    if tuple(header) != CSV_COLUMNS:
        raise CsvFormatError(
            f"{path}: invalid CSV header {header!r}; expected exact columns {list(CSV_COLUMNS)!r}"
        )

    rows: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for row_num, row in enumerate(reader, start=2):
        if not row:
            raise CsvFormatError(f"{path}:{row_num}: blank line inside CSV")
        if len(row) != 3:
            raise CsvFormatError(
                f"{path}:{row_num}: expected 3 columns, got {len(row)}"
            )
        entry_id, src_hash, target_escaped = row
        _validate_row_fields(entry_id, src_hash, target_escaped, row_num=row_num, label=str(path))
        if entry_id in seen_ids:
            raise CsvFormatError(f"{path}:{row_num}: duplicate id {entry_id!r}")
        seen_ids.add(entry_id)
        rows.append(
            {
                "id": entry_id,
                "source_hash": src_hash,
                "target": unescape_target(target_escaped),
            }
        )
    return rows


def read_translation_csv_map(path: Path, *, strict: bool = True) -> dict[str, str]:
    """Read a public translation CSV as `{entry_id: target}`."""
    return {row["id"]: row["target"] for row in read_translation_csv(path, strict=strict)}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_public_translations(
    traducao_dir: Path,
    *,
    strict: bool = True,
    verify_manifest: bool = True,
) -> dict[str, dict[str, str]]:
    """Load public CSV translations grouped by `source_file` using `manifest.json`.

    Returns `{source_file: {entry_id: target}}` with non-empty targets,
    matching the shape expected by `tools/insert/insert_all.py`.
    """
    manifest_path = traducao_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifest.json not found in {traducao_dir}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files_meta = manifest.get("files", {})
    grouped: dict[str, dict[str, str]] = {}

    for rel_path, meta in sorted(files_meta.items()):
        if not rel_path.endswith(".csv"):
            continue
        source_file = meta.get("source_file", "")
        if not source_file:
            raise CsvFormatError(f"manifest.json: CSV entry {rel_path!r} missing 'source_file'")
        csv_path = traducao_dir / rel_path
        if not csv_path.is_file():
            raise FileNotFoundError(f"CSV listed in manifest not found: {csv_path}")
        if verify_manifest:
            expected_sha = meta.get("sha256", "")
            actual_sha = _sha256_file(csv_path)
            if actual_sha != expected_sha:
                raise CsvFormatError(
                    f"{rel_path}: SHA-256 mismatch (expected {expected_sha}, got {actual_sha})"
                )
        bucket = grouped.setdefault(source_file, {})
        for row in read_translation_csv(csv_path, strict=strict):
            if row["target"] != "":
                bucket[row["id"]] = row["target"]

    return grouped
