"""Deterministic PT-BR <-> CP932 proxy codec backed by tools/font/cp932_remap.json."""
from __future__ import annotations

import json
from pathlib import Path

DEFAULT_REMAP_PATH = Path(__file__).resolve().parents[1] / "font" / "cp932_remap.json"


class PtbrCp932Codec:
    """Encodes PT-BR Unicode text to CP932 bytes using the font's dual-CMAP proxies."""

    def __init__(self, remap_path: Path = DEFAULT_REMAP_PATH) -> None:
        data = json.loads(remap_path.read_text(encoding="utf-8"))
        self.fwd: dict[str, str] = {}
        self.rev: dict[str, str] = {}
        seen_bytes: set[bytes] = set()
        for item in data["entries"]:
            ch = item["char"]
            proxy = item["proxy_char"]
            # Always encode via proxy_char (matches tools/font/patch_bffnt.py CMAP key ord(proxy_char)).
            # Note: CP932 places U+0401 ('Ё') at 0x8446, so U+0416..U+042D encode to 0x8447..0x845E.
            encoded = proxy.encode("cp932")
            if encoded.decode("cp932") != proxy or encoded in seen_bytes:
                raise ValueError(f"Invalid or duplicate CP932 proxy {proxy!r} for {ch!r}")
            seen_bytes.add(encoded)
            self.fwd[ch] = proxy
            self.rev[proxy] = ch

    def remap_text(self, text: str) -> str:
        """Replace mapped PT-BR characters with their CP932 Cyrillic proxies."""
        return "".join(self.fwd.get(ch, ch) for ch in text)

    def unremap_text(self, text: str) -> str:
        """Reverse CP932 proxy characters back to PT-BR Unicode characters."""
        return "".join(self.rev.get(ch, ch) for ch in text)

    def encode(self, text: str) -> bytes:
        """Encode PT-BR text into CP932 bytes suitable for STCM2L and static/*.bin."""
        remapped = self.remap_text(text)
        try:
            return remapped.encode("cp932")
        except UnicodeEncodeError as exc:
            bad = remapped[exc.start : exc.end]
            raise ValueError(
                f"Character {bad!r} (U+{ord(bad[0]):04X}) cannot be encoded in CP932 with cp932_remap.json"
            ) from exc

    def decode(self, raw: bytes) -> str:
        """Decode CP932 bytes (with PT-BR proxies) back to PT-BR Unicode text."""
        return self.unremap_text(raw.decode("cp932"))
