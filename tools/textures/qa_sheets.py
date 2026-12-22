"""Generate Before/After visual QA contact sheets for texture overrides.

Usage:
    python -m tools.textures.qa_sheets \
        --orig work/textures \
        --overrides work/texture-overrides \
        --out work/texture-qa
"""
from __future__ import annotations

import argparse
from pathlib import Path

from tools.textures.png_io import decode_png_rgba, encode_png_rgba


def _blit_scaled(
    dst: bytearray,
    dw: int,
    dh: int,
    src: bytes | bytearray,
    sw: int,
    sh: int,
    dx0: int,
    dy0: int,
    tw: int,
    th: int,
) -> None:
    """Nearest/box-sampled blit over a dark checkerboard background so alpha is clearly visible."""
    for ty in range(th):
        dy = dy0 + ty
        if dy < 0 or dy >= dh:
            continue
        sy = min(sh - 1, int(ty * sh / max(1, th)))
        for tx in range(tw):
            dx = dx0 + tx
            if dx < 0 or dx >= dw:
                continue
            sx = min(sw - 1, int(tx * sw / max(1, tw)))
            si = (sy * sw + sx) * 4
            sr, sg, sb, sa = src[si], src[si + 1], src[si + 2], src[si + 3]
            # Subtle checkerboard background behind transparent pixels
            chk = 52 if ((dx // 8 + dy // 8) % 2 == 0) else 68
            af = sa / 255.0
            di = (dy * dw + dx) * 4
            dst[di] = int(round(chk * (1.0 - af) + sr * af))
            dst[di + 1] = int(round(chk * (1.0 - af) + sg * af))
            dst[di + 2] = int(round(chk * (1.0 - af) + sb * af))
            dst[di + 3] = 255


def build_contact_sheet(
    pairs: list[tuple[str, Path, Path]],
    out_path: Path,
    *,
    max_cell_w: int = 560,
    max_cell_h: int = 180,
    gap: int = 8,
) -> tuple[int, int]:
    """Build a vertical Before | After contact sheet PNG for ``pairs``."""
    rendered: list[tuple[int, int, int, int, bytes, bytes]] = []
    for _label, orig_p, ov_p in pairs:
        ow, oh, orig_rgba = decode_png_rgba(orig_p.read_bytes())
        vw, vh, ov_rgba = decode_png_rgba(ov_p.read_bytes())
        scale = min(1.0, max_cell_w / max(1, ow), max_cell_h / max(1, oh))
        tw = max(1, int(round(ow * scale)))
        th = max(1, int(round(oh * scale)))
        rendered.append((ow, oh, tw, th, orig_rgba, ov_rgba))

    if not rendered:
        return (0, 0)

    col_w = max(r[2] for r in rendered)
    sheet_w = gap + col_w + gap + col_w + gap
    sheet_h = gap + sum(r[3] + gap for r in rendered)

    buf = bytearray(sheet_w * sheet_h * 4)
    # Dark slate background
    for i in range(0, len(buf), 4):
        buf[i] = 28
        buf[i + 1] = 28
        buf[i + 2] = 32
        buf[i + 3] = 255

    cy = gap
    for ow, oh, tw, th, orig_rgba, ov_rgba in rendered:
        _blit_scaled(buf, sheet_w, sheet_h, orig_rgba, ow, oh, gap, cy, tw, th)
        _blit_scaled(buf, sheet_w, sheet_h, ov_rgba, ow, oh, gap + col_w + gap, cy, tw, th)
        # Draw a thin crimson divider between Before and After
        div_x = gap + col_w + gap // 2
        for y in range(cy, cy + th):
            di = (y * sheet_w + div_x) * 4
            buf[di] = 160
            buf[di + 1] = 40
            buf[di + 2] = 56
            buf[di + 3] = 255
        cy += th + gap

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(encode_png_rgba(sheet_w, sheet_h, bytes(buf)))
    return (sheet_w, sheet_h)


def generate_all_qa_sheets(
    orig_root: Path,
    overrides_root: Path,
    out_dir: Path,
    *,
    beas: list[str] | None = None,
) -> list[Path]:
    """Generate one Before | After contact sheet per ``<bea>/<lyt>`` group."""
    groups: dict[tuple[str, str], list[tuple[str, Path, Path]]] = {}
    for ov_p in sorted(overrides_root.rglob("*.png")):
        rel = ov_p.relative_to(overrides_root)
        if len(rel.parts) != 3:
            continue
        bea, lyt, name = rel.parts
        if beas and bea not in beas:
            continue
        orig_p = orig_root / bea / lyt / name
        if orig_p.is_file():
            groups.setdefault((bea, lyt), []).append((name, orig_p, ov_p))

    written: list[Path] = []
    for (bea, lyt), pairs in sorted(groups.items()):
        # Split large groups (>16 items) into pages so every image stays crisp and inspectable
        page_size = 14
        for idx in range(0, len(pairs), page_size):
            chunk = pairs[idx : idx + page_size]
            suffix = f"_p{idx // page_size + 1}" if len(pairs) > page_size else ""
            out_p = out_dir / f"{bea}__{lyt}{suffix}.png"
            build_contact_sheet(chunk, out_p)
            written.append(out_p)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate Before/After QA contact sheets for texture overrides.")
    ap.add_argument("--orig", type=Path, default=Path("work/textures"))
    ap.add_argument("--overrides", type=Path, default=Path("work/texture-overrides"))
    ap.add_argument("--out", type=Path, default=Path("work/texture-qa"))
    ap.add_argument("--bea", action="append", default=None)
    args = ap.parse_args(argv)
    sheets = generate_all_qa_sheets(args.orig, args.overrides, args.out, beas=args.bea)
    print(f"Generated {len(sheets)} QA contact sheet(s) in {args.out}:")
    for s in sheets:
        print(" ", s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
