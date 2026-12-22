"""HDB NVL preparation. Only the built DAT and its companion font are encoded."""
from __future__ import annotations

import json
import re
from pathlib import Path

from tools.extract.formats import extract_stcm2l_lines
from tools.font.inspect_bffnt import extract_bffnt_from_bea
from tools.font.keyword_font import KeywordFont

FONT = "Archive/font.nxonnx32.bea"
TAG = re.compile(r"(#KW_(?:T1\[5\]|T2\[5\]|F\[\]|ED\[\]))")
BEGIN, END = 0x05A7, 0x05A8


def create_font(template: Path, output: Path, corpus: Path | None, translations: dict) -> KeywordFont:
    # Reserve JP too when the private JSON corpus is available; in public CSV
    # builds (`corpus is None` or absent), reserve all characters present in
    # the active PT-BR translations.
    used: set[str] = set()
    if corpus is not None and corpus.is_dir():
        for path in corpus.rglob("*.json"):
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(doc, dict):
                for entry in doc.get("entries", []):
                    used.update(entry["source"])
                    used.update(entry.get("target") or "")
    for mapping in translations.values():
        for text in mapping.values():
            used.update(text)
    if not used:
        raise ValueError("Missing source/translation corpus for keyword glyph reservation")

    # patch_bffnt.py emits this pristine PT atlas and the BEA. When the CLI
    # uses its own output as template, never recycle a previous build's cells.
    original = output.parent / "font/main.bffnt"
    if template.resolve() == (output / FONT).resolve():
        if not original.is_file():
            raise ValueError("Run tools/font/patch_bffnt.py to build font/main.bffnt first")
        raw = original.read_bytes()
    else:
        raw = extract_bffnt_from_bea(template)
    return KeywordFont(raw, used)


def encode_line(text: str, font: KeywordFont) -> bytes:
    parts = TAG.split(text)
    if len(parts) % 4 != 1 or any("#" in part for part in parts[::2]):
        raise ValueError(f"Unexpected control code in keyword line: {text!r}")
    encoded = []
    for i in range(0, len(parts) - 1, 4):
        prefix, start, term, end = parts[i:i + 4]
        if start == "#KW_ED[]" or end != "#KW_ED[]" or not term:
            raise ValueError(f"Unpaired keyword: {text!r}")
        encoded.extend((font.fixed(prefix, False), start, font.fixed(term, True), end))
    encoded.append(font.plain(parts[-1]))
    return "".join(encoded).encode("cp932")


def prepare_scene(stcm, replacements: dict[int, bytes], font: KeywordFont) -> int:
    """Map translated text in complete monologue blocks, never ADV dialogue."""
    lines = extract_stcm2l_lines(stcm)
    by_insn = {line.insn_index: line for line in lines}
    pending = {i for i, raw in replacements.items() if b"#KW_" in raw}
    scenes = 0
    block = None
    for j, ins in enumerate(stcm.instructions):
        if ins.is_call:
            continue
        if ins.opcode == BEGIN:
            block = []
        elif block is not None and j in by_insn:
            block.append(by_insn[j])
        elif ins.opcode == END and block is not None:
            ids = {line.line_index for line in block}
            if pending & ids:
                for line in block:
                    i = line.line_index
                    if i not in replacements:
                        continue
                    original = line.raw_bytes.decode("cp932")
                    text = replacements[i].decode("cp932")
                    if TAG.findall(text) != TAG.findall(original):
                        raise ValueError(f"Keyword tags changed at line {i}")
                    replacements[i] = encode_line(text, font)
                pending -= ids
                scenes += 1
            block = None
    if pending:
        raise ValueError(f"Keyword lines outside monologue: {sorted(pending)}")
    return scenes
