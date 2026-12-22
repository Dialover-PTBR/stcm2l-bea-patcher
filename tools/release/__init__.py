"""Public release exporter, CSV codec, PR validator, and anti-leak auditor.

Implements ADR-0004 (Organização Dialover PTBR):
  - `csv_codec.py`: lossless UTF-8 CSV reader/writer (`id,source_hash,target`)
  - `audit.py`: automatic anti-leak auditor blocking source JP, keys, binaries, and full plates
  - `validate_pr.py`: PR/CI validator for `dialover-ptbr/traducao`
  - `export_public.py`: exporter generating `work/public-export/traducao/`
"""
from __future__ import annotations

from tools.release.audit import AuditViolation, AntiLeakError, audit_public_export
from tools.release.csv_codec import (
    CSV_COLUMNS,
    CsvFormatError,
    escape_target,
    load_public_translations,
    read_translation_csv,
    read_translation_csv_map,
    unescape_target,
    write_translation_csv,
)

__all__ = [
    "AntiLeakError",
    "AuditViolation",
    "CSV_COLUMNS",
    "CsvFormatError",
    "audit_public_export",
    "escape_target",
    "load_public_translations",
    "read_translation_csv",
    "read_translation_csv_map",
    "unescape_target",
    "write_translation_csv",
]
