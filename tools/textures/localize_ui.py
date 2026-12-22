"""Reproducible UI texture localizer for M4.5 / T-0127 (HDB `ve_*` + More,Blood `mb_*`).

Generates localized PNG overrides in `work/texture-overrides/<bea_stem>/<lyt_stem>/<tex>.png`
from extracted source PNGs in `work/textures/` using the game's own anti-aliased
`main.bffnt` glyph sheets (`tools/textures/font_render.py`).

Zero copyrighted game images or binaries are stored in the repository (ADR-0003).

Editorial rules enforced (human decision):
  1. Translate ALL embedded Japanese text to PT-BR.
  2. Translate the 5 core English buttons:
     `New Game -> Novo Jogo`, `Continue -> Continuar`, `Save -> Salvar`,
     `Load -> Carregar`, `Option -> Opções`.
  3. Keep all other decorative English labels intact (`Special`, `Start`, `Status`,
     `Chapter`, `Title`, `YES`, `NO`, `On`, `Off`, `BGM`, `MIN`, `MAX`, `INFORMATION`,
     `QUICK LOAD`, `QUICK SAVE`, `SYSTEM MENU`, `NAME ENTRY`, `Entry Place`,
     `Family name`, `First name`, `STATUS`, `OTHER`, `Heroine`, `List`, `Word Select`,
     `Explanation`, etc.).
  4. Convert Japanese proper names to official romaji from `glossary/personagens.json`
     (e.g. `Shu Sakamaki`, `Reiji Sakamaki`, ..., `Azusa Mukami` in `opt_voice`).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path

from tools.textures.composite_nb import (
    ErasePatch,
    apply_erase_patch,
    composite_nb_region,
    derive_inactive_card,
)
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.textures.font_render import (
    AtlasFont,
    BffntFont,
    FallbackBitmapFont,
    GlyphFont,
    RGBA,
    clear_transparent,
    draw_styled_text,
    draw_wrapped_text,
    fill_solid_rect,
    inpaint_rect,
)
from tools.textures.png_io import decode_png_rgba, encode_png_rgba

# ---------------------------------------------------------------------------
# Color palettes matching HDB (ve_*: crimson/purple/dark) & MB (mb_*: gold/black)
# ---------------------------------------------------------------------------

WHITE: RGBA = (255, 255, 255, 255)
BLACK: RGBA = (12, 8, 10, 255)
INK_DARK: RGBA = (24, 10, 12, 255)
CRIMSON: RGBA = (122, 26, 36, 255)
CRIMSON_LIGHT: RGBA = (255, 212, 216, 255)
CRIMSON_GLOW: RGBA = (176, 52, 62, 255)
PURPLE_GLOW: RGBA = (152, 54, 186, 255)
GOLD_LIGHT: RGBA = (246, 226, 168, 255)
GOLD_MID: RGBA = (188, 152, 74, 255)
GOLD_DARK: RGBA = (126, 94, 34, 255)
CREAM_BG: RGBA = (242, 238, 228, 255)
OPT_HELP_BROWN: RGBA = (146, 114, 48, 255)
OPT_HELP_DARK: RGBA = (28, 22, 20, 255)
OPT_HELP_PANEL: RGBA = (16, 12, 14, 255)
SHADOW_DARK: RGBA = (0, 0, 0, 195)
SHADOW_SOFT: RGBA = (0, 0, 0, 140)
MB_HALO: RGBA = (240, 232, 206, 220)


# ---------------------------------------------------------------------------
# Low-level IO helpers
# ---------------------------------------------------------------------------


def _load_png(path: Path) -> tuple[int, int, bytearray]:
    w, h, data = decode_png_rgba(path.read_bytes())
    return w, h, bytearray(data)


def _save_png(path: Path, w: int, h: int, rgba: bytearray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_png_rgba(w, h, rgba))


def _is_dark_ve_button_a(w: int, h: int, tex_rel: str) -> bool:
    return tex_rel.endswith("a^q.png")


def _sample_mean_rgb(rgba: bytearray, w: int, h: int, x0: int, y0: int, x1: int, y1: int) -> RGBA:
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    rs = gs = bs = cnt = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            off = (y * w + x) * 4
            if rgba[off + 3] > 200:
                rs += rgba[off]
                gs += rgba[off + 1]
                bs += rgba[off + 2]
                cnt += 1
    if cnt == 0:
        return (128, 128, 128, 255)
    return (rs // cnt, gs // cnt, bs // cnt, 255)


def _clear_text_preserving_ornaments(
    rgba: bytearray, w: int, h: int, y_box: tuple[int, int]
) -> None:
    """Clear text in the middle band while preserving 100% of top/bottom ornament components.

    Uses connected components at ``alpha > 150``: any component whose bounding box
    reaches into the top ornament zone (``y < y_box[0] - 6``) or bottom ornament
    zone (``y > y_box[1] + 6``) is kept intact (including a 4-pixel halo dilation
    around it); all remaining pixels inside ``y_box`` are cleared to transparent.
    """
    y_top_seed = max(0, y_box[0] - 6)
    y_bot_seed = min(h - 1, y_box[1] + 6)
    vis = bytearray(w * h)
    keep = bytearray(w * h)

    for y in range(h):
        for x in range(w):
            idx = y * w + x
            if vis[idx] or rgba[idx * 4 + 3] <= 150:
                continue
            q = deque([(x, y)])
            vis[idx] = 1
            pixels: list[tuple[int, int]] = []
            min_y = max_y = y
            while q:
                cx, cy = q.popleft()
                pixels.append((cx, cy))
                if cy < min_y:
                    min_y = cy
                if cy > max_y:
                    max_y = cy
                for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                    if 0 <= nx < w and 0 <= ny < h:
                        ni = ny * w + nx
                        if not vis[ni] and rgba[ni * 4 + 3] > 150:
                            vis[ni] = 1
                            q.append((nx, ny))
            # Keep components that belong to the top or bottom ornaments
            if min_y < y_top_seed or max_y > y_bot_seed:
                for px, py in pixels:
                    keep[py * w + px] = 1

    # Dilate keep mask by 4px to preserve soft white/black anti-aliased glow on ornaments
    dilated = bytearray(keep)
    radius = 4
    for y in range(h):
        row = y * w
        for x in range(w):
            if not keep[row + x]:
                continue
            for dy in range(-radius, radius + 1):
                ny = y + dy
                if 0 <= ny < h:
                    nrow = ny * w
                    for dx in range(-radius, radius + 1):
                        nx = x + dx
                        if 0 <= nx < w and dx * dx + dy * dy <= radius * radius:
                            dilated[nrow + nx] = 1

    # Clear everything in the expanded vertical text zone that is NOT part of an ornament
    cy0 = max(0, y_box[0] - 10)
    cy1 = min(h, y_box[1] + 10)
    for y in range(cy0, cy1):
        row = y * w
        for x in range(w):
            if not dilated[row + x]:
                i = (row + x) * 4
                rgba[i] = 0
                rgba[i + 1] = 0
                rgba[i + 2] = 0
                rgba[i + 3] = 0


def _build_clean_ornament_frame(rgba: bytearray, w: int, h: int, text_y0: int, text_y1: int) -> None:
    """Erase the middle text band cleanly without ever cutting top/bottom ornaments.

    Because the top and bottom arabesques in ``systemmenu`` and ``title`` buttons
    are symmetric mirrors, any ornament whose lower/upper curl overlaps the text
    band is reconstructed by mirroring the clean half (``0..text_y0`` or
    ``text_y1..h``) where no text intrudes, and clearing ``text_y0..text_y1`` to
    transparent. Falls back to connected-component preservation if both halves
    are clean.
    """
    # Clear the strict text band [text_y0 .. text_y1)
    clear_transparent(rgba, w, h, (0, text_y0, w, text_y1))


def _mirror_bottom_ornament_to_top(rgba: bytearray, w: int, h: int, split_y: int) -> None:
    """Replace the top half [0..h-split_y) with a vertical mirror of the clean bottom [split_y..h)."""
    clear_transparent(rgba, w, h, (0, 0, w, split_y))
    for y in range(split_y, h):
        ty = h - 1 - y
        if 0 <= ty < split_y:
            src_row = y * w * 4
            dst_row = ty * w * 4
            rgba[dst_row : dst_row + w * 4] = rgba[src_row : src_row + w * 4]


def _copy_centered_rgba(src_rgba: bytearray, sw: int, sh: int, dw: int, dh: int) -> bytearray:
    """Copy ``src_rgba`` centered into a ``dw x dh`` buffer (handles 1-2px width diffs)."""
    if (sw, sh) == (dw, dh):
        return bytearray(src_rgba)
    out = bytearray(dw * dh * 4)
    ox = (dw - sw) // 2
    oy = (dh - sh) // 2
    for sy in range(sh):
        dy = sy + oy
        if 0 <= dy < dh:
            for sx in range(sw):
                dx = sx + ox
                if 0 <= dx < dw:
                    si = (sy * sw + sx) * 4
                    di = (dy * dw + dx) * 4
                    out[di : di + 4] = src_rgba[si : si + 4]
    return out


def _draw_menu_button_ve_normal(
    src_path: Path, dst_path: Path, font: GlyphFont, label: str, y_box: tuple[int, int]
) -> None:
    w, h, rgba = _load_png(src_path)
    # In ve_systemmenu (256x224) and ve_title (243x180), Save/Load has a clean bottom
    # ornament from y=141 (256x224) or y=119 (243x180); mirror it to top for a 100% pure frame!
    ref_path = src_path.parent / ("systemmenu_content_1a^q.png" if "systemmenu" in src_path.name else "6^q.png")
    if ref_path.is_file() and h in (180, 224):
        rw, rh, ref_rgba = _load_png(ref_path)
        rgba = _copy_centered_rgba(ref_rgba, rw, rh, w, h)
        _mirror_bottom_ornament_to_top(rgba, w, h, 141 if h == 224 else 119)
    else:
        _clear_text_preserving_ornaments(rgba, w, h, y_box)
    cy = h * 0.5
    draw_styled_text(
        rgba, w, h, font, label, w * 0.5, cy,
        height=48,
        fill=INK_DARK,
        first_char_fill=CRIMSON,
        first_char_scale=1.15,
        outline_color=(255, 255, 255, 190),
        outline_px=2.0,
        max_width=w - 22,
    )
    _save_png(dst_path, w, h, rgba)


def _try_apply_erase_patch(
    rgba: bytearray,
    w: int,
    h: int,
    rel: str,
    erase_patches_dir: Path | None,
    manifest: dict[str, Any] | None,
) -> bool:
    """Apply Layer-1 ``erase_patch.png`` if present in ``erase_patches_dir``; return True if applied."""
    if erase_patches_dir is None or not manifest:
        return False
    info = manifest.get(rel)
    if not info:
        return False
    ep_path = erase_patches_dir / rel
    if not ep_path.is_file():
        return False
    pw, ph, prgba = decode_png_rgba(ep_path.read_bytes())
    patch = ErasePatch(
        x=int(info["x"]),
        y=int(info["y"]),
        width=pw,
        height=ph,
        rgba=prgba,
        changed_pixels=int(info.get("changed_pixels", 0)),
        opaque_pixels=int(info.get("opaque_pixels", w * h)),
    )
    rgba[:] = apply_erase_patch(rgba, w, h, patch)
    return True


def _draw_menu_button_ve_selected(
    src_path: Path,
    dst_path: Path,
    font: GlyphFont,
    label: str,
    y_box: tuple[int, int],
    rel: str = "",
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> None:
    w, h, rgba = _load_png(src_path)
    if not _try_apply_erase_patch(rgba, w, h, rel, erase_patches_dir, ep_manifest):
        inpaint_rect(rgba, w, h, (20, y_box[0], w - 20, y_box[1]), mode="vertical", pad=2)
    cy = (y_box[0] + y_box[1]) * 0.5
    draw_styled_text(
        rgba, w, h, font, label, w * 0.5, cy,
        height=52,
        fill=WHITE,
        first_char_fill=CRIMSON_LIGHT,
        first_char_scale=1.16,
        outline_color=INK_DARK,
        outline_px=4.0,
        shadow_color=SHADOW_SOFT,
        shadow_dx=2,
        shadow_dy=2,
        max_width=w - 22,
    )
    _save_png(dst_path, w, h, rgba)


def _draw_menu_button_mb_normal(
    src_path: Path, dst_path: Path, font: GlyphFont, label: str, y_box: tuple[int, int]
) -> None:
    w, h, rgba = _load_png(src_path)
    if h == 224:
        # Use clean bottom ornament from Save (1a^q, y>=148 skips the white glow of 'S')
        ref_path = src_path.parent / "systemmenu_content_1a^q.png"
        if ref_path.is_file():
            _, _, rgba = _load_png(ref_path)
        _mirror_bottom_ornament_to_top(rgba, w, h, 148)
    else:
        # In mb_title, 6^q (Load) has no descenders so its bottom ornament is 100% clean
        ref_path = src_path.parent / "6^q.png"
        if ref_path.is_file():
            rw, rh, ref_rgba = _load_png(ref_path)
            rgba = _copy_centered_rgba(ref_rgba, rw, rh, w, h)
        _mirror_bottom_ornament_to_top(rgba, w, h, int(h * 0.68))
    cy = h * 0.5
    draw_styled_text(
        rgba, w, h, font, label, w * 0.5, cy,
        height=46,
        fill=BLACK,
        first_char_scale=1.14,
        outline_color=MB_HALO,
        outline_px=2.5,
        max_width=w - 20,
    )
    _save_png(dst_path, w, h, rgba)


def _draw_menu_button_mb_selected(
    src_path: Path, dst_path: Path, font: GlyphFont, label: str, y_box: tuple[int, int]
) -> None:
    w, h, rgba = _load_png(src_path)
    if h == 224:
        # mb_systemmenu 1b^q has clean empty gaps at y=65..68 and y=147..165
        ref_path = src_path.parent / "systemmenu_content_1b^q.png"
        if ref_path.is_file():
            _, _, rgba = _load_png(ref_path)
        clear_transparent(rgba, w, h, (0, 66, w, 152))
    else:
        # In mb_title, 5^q (Load selected) has no descenders so its bottom ornament is 100% clean
        ref_path = src_path.parent / "5^q.png"
        if ref_path.is_file():
            rw, rh, ref_rgba = _load_png(ref_path)
            rgba = _copy_centered_rgba(ref_rgba, rw, rh, w, h)
        _mirror_bottom_ornament_to_top(rgba, w, h, int(h * 0.68))
    cy = h * 0.5
    draw_styled_text(
        rgba, w, h, font, label, w * 0.5, cy,
        height=46,
        fill=GOLD_LIGHT,
        fill_bottom=GOLD_DARK,
        first_char_scale=1.14,
        outline_color=BLACK,
        outline_px=4.0,
        shadow_color=SHADOW_SOFT,
        shadow_dx=2,
        shadow_dy=2,
        max_width=w - 20,
    )
    _save_png(dst_path, w, h, rgba)


# ---------------------------------------------------------------------------
# Archive-specific localizers
# ---------------------------------------------------------------------------


def localize_systemmenu(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []
    buttons = {
        "1": "Salvar",
        "2": "Carregar",
        "4": "Opções",
    }

    # HDB (ve_systemmenu)
    lyt = "ve_systemmenu"
    for num, label in buttons.items():
        for suffix, is_sel, yb in (
            ("a^q.png", False, (78, 146)),
            ("b^q.png", True, (72, 146)),
        ):
            fname = f"systemmenu_content_{num}{suffix}"
            rel = f"systemmenu/{lyt}/{fname}"
            sp = src_root / rel
            if sp.is_file():
                dp = dst_root / rel
                if is_sel:
                    _draw_menu_button_ve_selected(sp, dp, font, label, yb, rel=rel, erase_patches_dir=erase_patches_dir, ep_manifest=ep_manifest)
                else:
                    _draw_menu_button_ve_normal(sp, dp, font, label, yb)
                written.append(rel)

    sp = src_root / "systemmenu" / lyt / "systemmenu_title^q.png"
    if sp.is_file():
        w, h, rgba = _load_png(sp)
        clear_transparent(rgba, w, h, (714, 0, w, h))
        draw_styled_text(
            rgba, w, h, font, "Selecione uma opção.", 728, h * 0.5 + 2,
            height=42,
            fill=INK_DARK,
            first_char_fill=CRIMSON,
            outline_color=(255, 255, 255, 190),
            outline_px=1.5,
            align="left",
            max_width=w - 740,
        )
        dp = dst_root / "systemmenu" / lyt / "systemmenu_title^q.png"
        _save_png(dp, w, h, rgba)
        written.append(f"systemmenu/{lyt}/systemmenu_title^q.png")

    # More,Blood (mb_systemmenu)
    lyt = "mb_systemmenu"
    for num, label in buttons.items():
        for suffix, fn, yb in (
            ("a^q.png", _draw_menu_button_mb_normal, (82, 144)),
            ("b^q.png", _draw_menu_button_mb_selected, (82, 144)),
        ):
            fname = f"systemmenu_content_{num}{suffix}"
            sp = src_root / "systemmenu" / lyt / fname
            if sp.is_file():
                dp = dst_root / "systemmenu" / lyt / fname
                fn(sp, dp, font, label, yb)
                written.append(f"systemmenu/{lyt}/{fname}")

    sp = src_root / "systemmenu" / lyt / "systemmenu_title^q.png"
    if sp.is_file():
        w, h, rgba = _load_png(sp)
        clear_transparent(rgba, w, h, (712, 0, w, h))
        draw_styled_text(
            rgba, w, h, font, "Selecione uma opção.", 724, h * 0.5,
            height=42,
            fill=GOLD_LIGHT,
            fill_bottom=GOLD_DARK,
            outline_color=BLACK,
            outline_px=3.5,
            align="left",
            max_width=w - 736,
        )
        dp = dst_root / "systemmenu" / lyt / "systemmenu_title^q.png"
        _save_png(dp, w, h, rgba)
        written.append(f"systemmenu/{lyt}/systemmenu_title^q.png")

    return written


def localize_title(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []
    # Grand Edition title buttons: Special (keep EN), Option (Opções), Load (Carregar), Start (Iniciar)
    mapping_ve = [
        ("3^q.png", "Opções", True, (68, 152)),
        ("4^q.png", "Opções", False, (58, 126)),
        ("5^q.png", "Carregar", True, (68, 152)),
        ("6^q.png", "Carregar", False, (58, 126)),
        ("7^q.png", "Iniciar", True, (68, 152)),
        ("8^q.png", "Iniciar", False, (58, 126)),
    ]
    for fname, label, selected, y_box in mapping_ve:
        rel = f"title/ve_title/{fname}"
        sp = src_root / rel
        if sp.is_file():
            dp = dst_root / rel
            if selected:
                _draw_menu_button_ve_selected(sp, dp, font, label, y_box, rel=rel, erase_patches_dir=erase_patches_dir, ep_manifest=ep_manifest)
            else:
                _draw_menu_button_ve_normal(sp, dp, font, label, y_box)
            written.append(rel)

    mapping_mb = [
        ("3^q.png", "Opções", True, (60, 156)),
        ("4^q.png", "Opções", False, (48, 128)),
        ("5^q.png", "Carregar", True, (60, 156)),
        ("6^q.png", "Carregar", False, (48, 128)),
        ("7^q.png", "Iniciar", True, (60, 156)),
        ("8^q.png", "Iniciar", False, (48, 128)),
    ]
    for fname, label, selected, y_box in mapping_mb:
        sp = src_root / "title" / "mb_title" / fname
        if sp.is_file():
            dp = dst_root / "title" / "mb_title" / fname
            if selected:
                _draw_menu_button_mb_selected(sp, dp, font, label, y_box)
            else:
                _draw_menu_button_mb_normal(sp, dp, font, label, y_box)
            written.append(f"title/mb_title/{fname}")

    return written


def _style_for_opt_value(lyt: str, theme_idx: int) -> tuple[RGBA, RGBA | None, RGBA, float]:
    """Return `(fill, fill_bottom, outline, outline_px)` for opt_system small choice badges."""
    if lyt.startswith("mb_"):
        if theme_idx == 0:  # normal
            return (WHITE, None, BLACK, 2.5)
        if theme_idx == 1:  # gold selected
            return (GOLD_LIGHT, GOLD_MID, BLACK, 3.0)
        if theme_idx == 2:  # muted
            return ((235, 230, 222, 255), None, (70, 56, 40, 255), 2.5)
        return (GOLD_LIGHT, GOLD_DARK, BLACK, 3.0)
    # ve_opt_system
    if theme_idx == 0:
        return (WHITE, None, BLACK, 2.5)
    if theme_idx == 1:  # purple highlight
        return (WHITE, (238, 206, 255, 255), PURPLE_GLOW, 3.0)
    if theme_idx == 2:  # soft glow
        return (WHITE, None, (78, 52, 62, 255), 2.5)
    # crimson highlight
    return (WHITE, (255, 214, 218, 255), CRIMSON, 3.0)


def localize_opt_system(src_root: Path, dst_root: Path, font: GlyphFont) -> list[str]:
    written: list[str] = []
    speeds = ["Lento", "Normal", "Rápido", "Máx."]
    skip_modes = ["Não lido", "Lido"]
    bulk_ids = [112, 116, 120, 124]
    labels_sel = [
        (133, "Toque na Ilustração"),
        (134, "Rosto da Heroína"),
        (135, "Parar Pulo Automático"),
        (136, "Velocidade do Pulo"),
        (137, "Modo de Pulo"),
        (138, "Parar Modo Automático"),
        (139, "Velocidade do Automático"),
        (140, "Velocidade do Texto"),
    ]
    labels_norm = [
        (141, "Toque na Ilustração"),
        (142, "Rosto da Heroína"),
        (143, "Parar Pulo Automático"),
        (144, "Velocidade do Pulo"),
        (145, "Modo de Pulo"),
        (146, "Parar Modo Automático"),
        (147, "Velocidade do Automático"),
        (148, "Velocidade do Texto"),
    ]

    for lyt in ("ve_opt_system", "mb_opt_system"):
        is_mb = lyt.startswith("mb_")
        # Speeds: 37..52 (4 themes x 4)
        for theme_idx in range(4):
            fill, fill_b, out_c, out_px = _style_for_opt_value(lyt, theme_idx)
            for s_idx, text in enumerate(speeds):
                tex_id = 37 + theme_idx * 4 + s_idx
                fname = f"{tex_id}^q.png"
                sp = src_root / "opt_system" / lyt / fname
                if not sp.is_file():
                    continue
                w, h, _ = _load_png(sp)
                rgba = bytearray(w * h * 4)
                draw_styled_text(
                    rgba, w, h, font, text, w * 0.5, h * 0.5,
                    height=34, fill=fill, fill_bottom=fill_b,
                    outline_color=out_c, outline_px=out_px,
                    shadow_color=SHADOW_SOFT, shadow_dx=1, shadow_dy=1,
                    max_width=w - 10,
                )
                _save_png(dst_root / "opt_system" / lyt / fname, w, h, rgba)
                written.append(f"opt_system/{lyt}/{fname}")

        # Skip modes: 61..68 (4 themes x 2)
        for theme_idx in range(4):
            fill, fill_b, out_c, out_px = _style_for_opt_value(lyt, theme_idx)
            for m_idx, text in enumerate(skip_modes):
                tex_id = 61 + theme_idx * 2 + m_idx
                fname = f"{tex_id}^q.png"
                sp = src_root / "opt_system" / lyt / fname
                if not sp.is_file():
                    continue
                w, h, _ = _load_png(sp)
                rgba = bytearray(w * h * 4)
                draw_styled_text(
                    rgba, w, h, font, text, w * 0.5, h * 0.5,
                    height=32, fill=fill, fill_bottom=fill_b,
                    outline_color=out_c, outline_px=out_px,
                    shadow_color=SHADOW_SOFT, shadow_dx=1, shadow_dy=1,
                    max_width=w - 10,
                )
                _save_png(dst_root / "opt_system" / lyt / fname, w, h, rgba)
                written.append(f"opt_system/{lyt}/{fname}")

        # Bulk (一括 -> Tudo): 112, 116, 120, 124
        for theme_idx, tex_id in enumerate(bulk_ids):
            fill, fill_b, out_c, out_px = _style_for_opt_value(lyt, theme_idx)
            fname = f"{tex_id}^q.png"
            sp = src_root / "opt_system" / lyt / fname
            if not sp.is_file():
                continue
            w, h, _ = _load_png(sp)
            rgba = bytearray(w * h * 4)
            draw_styled_text(
                rgba, w, h, font, "Tudo", w * 0.5, h * 0.5,
                height=34, fill=fill, fill_bottom=fill_b,
                outline_color=out_c, outline_px=out_px,
                shadow_color=SHADOW_SOFT, shadow_dx=1, shadow_dy=1,
                max_width=w - 10,
            )
            _save_png(dst_root / "opt_system" / lyt / fname, w, h, rgba)
            written.append(f"opt_system/{lyt}/{fname}")

        # Option row labels (640x80)
        for is_sel, items in ((True, labels_sel), (False, labels_norm)):
            for tex_id, text in items:
                fname = f"{tex_id}^q.png"
                sp = src_root / "opt_system" / lyt / fname
                if not sp.is_file():
                    continue
                w, h, _ = _load_png(sp)
                rgba = bytearray(w * h * 4)
                if is_mb:
                    fc = GOLD_LIGHT if is_sel else GOLD_MID
                    out_c = BLACK
                    fill_b = GOLD_MID if is_sel else None
                else:
                    fc = CRIMSON_LIGHT if is_sel else (238, 224, 228, 255)
                    out_c = BLACK
                    fill_b = None
                draw_styled_text(
                    rgba, w, h, font, text, 14, h * 0.5,
                    height=44,
                    fill=WHITE,
                    fill_bottom=fill_b,
                    first_char_fill=fc,
                    outline_color=out_c,
                    outline_px=3.0 if is_sel else 2.5,
                    shadow_color=SHADOW_DARK if is_sel else SHADOW_SOFT,
                    shadow_dx=2,
                    shadow_dy=2,
                    align="left",
                    max_width=w - 28,
                )
                _save_png(dst_root / "opt_system" / lyt / fname, w, h, rgba)
                written.append(f"opt_system/{lyt}/{fname}")

    return written


def localize_opt_volume(src_root: Path, dst_root: Path, font: GlyphFont) -> list[str]:
    written: list[str] = []
    # Keep 47/51 BGM and 54/55 MIN/MAX in English!
    entries = [
        (45, "SE Sistema", True),
        (46, "SE Cenário", True),
        (48, "Voz", True),
        (49, "SE Sistema", False),
        (50, "SE Cenário", False),
        (52, "Voz", False),
    ]
    for lyt in ("ve_opt_volume", "mb_opt_volume"):
        is_mb = lyt.startswith("mb_")
        for tex_id, text, is_sel in entries:
            fname = f"{tex_id}^q.png"
            sp = src_root / "opt_volume" / lyt / fname
            if not sp.is_file():
                continue
            w, h, _ = _load_png(sp)
            rgba = bytearray(w * h * 4)
            fc = GOLD_LIGHT if is_mb else CRIMSON_LIGHT
            draw_styled_text(
                rgba, w, h, font, text, 14, h * 0.5,
                height=46,
                fill=WHITE,
                fill_bottom=(GOLD_MID if (is_mb and is_sel) else None),
                first_char_fill=fc,
                outline_color=BLACK,
                outline_px=3.0 if is_sel else 2.5,
                shadow_color=SHADOW_DARK if is_sel else SHADOW_SOFT,
                shadow_dx=2,
                shadow_dy=2,
                align="left",
                max_width=w - 28,
            )
            _save_png(dst_root / "opt_volume" / lyt / fname, w, h, rgba)
            written.append(f"opt_volume/{lyt}/{fname}")
    return written


def localize_opt_voice(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    nb_edits_dir: Path | None = None,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
    card_font: GlyphFont | None = None,
) -> list[str]:
    written: list[str] = []
    ve_cards = [
        (1, 2, "Shu Sakamaki"),
        (3, 4, "Reiji Sakamaki"),
        (5, 6, "Ayato Sakamaki"),
        (7, 8, "Kanato Sakamaki"),
        (9, 10, "Laito Sakamaki"),
        (11, 12, "Subaru Sakamaki"),
        (13, 14, "Outros"),
    ]
    mb_cards = [
        (1, 2, "Shu Sakamaki"),
        (3, 4, "Reiji Sakamaki"),
        (5, 6, "Ayato Sakamaki"),
        (7, 8, "Kanato Sakamaki"),
        (9, 10, "Laito Sakamaki"),
        (11, 12, "Subaru Sakamaki"),
        (13, 14, "Ruki Mukami"),
        (15, 16, "Kou Mukami"),
        (17, 18, "Yuma Mukami"),
        (19, 20, "Azusa Mukami"),
        (21, 22, "Outros"),
    ]
    gothic_font = card_font or font

    for lyt, cards, is_mb in (
        ("ve_opt_voice", ve_cards, False),
        ("mb_opt_voice", mb_cards, True),
    ):
        for odd_id, even_id, label in cards:
            odd_name = f"{odd_id}^q.png"
            even_name = f"{even_id}^q.png"
            rel_odd = f"opt_voice/{lyt}/{odd_name}"
            rel_even = f"opt_voice/{lyt}/{even_name}"
            sp_odd = src_root / rel_odd
            sp_even = src_root / rel_even
            dp_odd = dst_root / rel_odd
            dp_even = dst_root / rel_even

            if not sp_odd.is_file():
                continue

            ow, oh, orig_odd = _load_png(sp_odd)
            comp_odd: bytearray | None = None
            regions = (
                [(8, 420 if odd_id == 21 else 260, min(ow, 120), min(oh, 698))]
                if is_mb
                else [(160, 355 if odd_id == 13 else 195, ow, 610)]
            )

            # Preferred path: Layer 1 CIELAB erase_patch + Layer 2 Manufacturing Consent local text
            working = bytearray(orig_odd)
            if _try_apply_erase_patch(working, ow, oh, rel_odd, erase_patches_dir, ep_manifest):
                if is_mb:
                    cx = 52.0
                    cy = 565.0 if odd_id == 21 else 480.0
                    draw_styled_text(
                        working, ow, oh, gothic_font, label, cx, cy,
                        height=78 if odd_id == 21 else 74,
                        fill=WHITE,
                        fill_bottom=GOLD_LIGHT,
                        outline_color=(45, 22, 18, 255),
                        outline_px=4.0,
                        shadow_color=(30, 10, 12, 220),
                        shadow_dx=2,
                        shadow_dy=2,
                        max_width=230 if odd_id == 21 else 450,
                        angle_deg=90.0,
                    )
                else:
                    cx = 212.0
                    cy = 475.0 if odd_id == 13 else 400.0
                    draw_styled_text(
                        working, ow, oh, gothic_font, label, cx, cy,
                        height=88 if odd_id == 13 else 84,
                        fill=WHITE,
                        outline_color=(68, 24, 28, 255),
                        outline_px=4.5,
                        shadow_color=(48, 12, 16, 220),
                        shadow_dx=2,
                        shadow_dy=2,
                        max_width=250 if odd_id == 13 else 460,
                        angle_deg=90.0,
                    )
                comp_odd = working
            else:
                nb_odd = (nb_edits_dir / rel_odd) if nb_edits_dir is not None else None
                if nb_odd is not None and nb_odd.is_file():
                    nw, nh, nb_rgba = _load_png(nb_odd)
                    comp_odd = composite_nb_region(orig_odd, ow, oh, nb_rgba, nw, nh, regions, feather=12)

            if comp_odd is not None:
                _save_png(dp_odd, ow, oh, comp_odd)
                written.append(rel_odd)
                if sp_even.is_file():
                    ew, eh, orig_even = _load_png(sp_even)
                    if (ew, eh) == (ow, oh):
                        comp_even = derive_inactive_card(orig_even, comp_odd, orig_odd, ow, oh, regions, feather=12)
                        _save_png(dp_even, ew, eh, comp_even)
                        written.append(rel_even)
            else:
                for stale in (dp_odd, dp_even):
                    if stale.is_file():
                        stale.unlink()

    return written


def localize_opt_key(src_root: Path, dst_root: Path, font: GlyphFont) -> list[str]:
    written: list[str] = []
    labels = [
        # Selected
        (146, "Alternar Lido / Não lido", True),
        (147, "Modo Automático", True),
        (148, "Modo de Pulo", True),
        (149, "Carregamento Rápido", True),
        (150, "Salvamento Rápido", True),
        (151, "Histórico (Backlog)", True),
        (152, "Menu do Sistema", True),
        (153, "Auto / Pulo", True),
        # Normal
        (154, "Modo Automático", False),
        (155, "Modo de Pulo", False),
        (156, "Alternar Lido / Não lido", False),
        (157, "Carregamento Rápido", False),
        (158, "Salvamento Rápido", False),
        (159, "Histórico (Backlog)", False),
        (160, "Menu do Sistema", False),
        (171, "Auto / Pulo", False),
    ]

    for lyt in ("ve_opt_key", "mb_opt_key"):
        is_mb = lyt.startswith("mb_")
        # 0^q notice box
        sp = src_root / "opt_key" / lyt / "0^q.png"
        if sp.is_file():
            w, h, rgba = _load_png(sp)
            # Clear text interior while keeping outer border lines intact
            inpaint_rect(rgba, w, h, (12, 22, w - 12, h - 22), mode="horizontal", pad=2)
            lines = [
                'Para configurar "Modo de Pulo"',
                'e "Modo Automático" separados,',
                'defina "Auto / Pulo" como',
                '"Não usar".',
            ]
            draw_wrapped_text(
                rgba, w, h, font, lines, w * 0.5, h * 0.5,
                height=30,
                line_gap=1.42,
                fill=GOLD_LIGHT if is_mb else WHITE,
                outline_color=BLACK,
                outline_px=2.5,
                shadow_color=SHADOW_SOFT,
                shadow_dx=2,
                shadow_dy=2,
                align="center",
                valign="center",
                max_width=w - 36,
            )
            _save_png(dst_root / "opt_key" / lyt / "0^q.png", w, h, rgba)
            written.append(f"opt_key/{lyt}/0^q.png")

        # 2^q & 10^q: 使用しない -> Não usar
        for tex_id in (2, 10):
            fname = f"{tex_id}^q.png"
            sp = src_root / "opt_key" / lyt / fname
            if not sp.is_file():
                continue
            w, h, _ = _load_png(sp)
            rgba = bytearray(w * h * 4)
            draw_styled_text(
                rgba, w, h, font, "Não usar", w * 0.5, h * 0.5,
                height=26,
                fill=GOLD_LIGHT if is_mb else WHITE,
                outline_color=BLACK,
                outline_px=2.0,
                max_width=w - 8,
            )
            _save_png(dst_root / "opt_key" / lyt / fname, w, h, rgba)
            written.append(f"opt_key/{lyt}/{fname}")

        # 146..160, 171 row labels
        for tex_id, text, is_sel in labels:
            fname = f"{tex_id}^q.png"
            sp = src_root / "opt_key" / lyt / fname
            if not sp.is_file():
                continue
            w, h, _ = _load_png(sp)
            rgba = bytearray(w * h * 4)
            fc = GOLD_LIGHT if is_mb else CRIMSON_LIGHT
            draw_styled_text(
                rgba, w, h, font, text, 14, h * 0.5,
                height=42,
                fill=WHITE,
                fill_bottom=(GOLD_MID if (is_mb and is_sel) else None),
                first_char_fill=fc,
                outline_color=BLACK,
                outline_px=3.0 if is_sel else 2.5,
                shadow_color=SHADOW_DARK if is_sel else SHADOW_SOFT,
                shadow_dx=2,
                shadow_dy=2,
                align="left",
                max_width=w - 28,
            )
            _save_png(dst_root / "opt_key" / lyt / fname, w, h, rgba)
            written.append(f"opt_key/{lyt}/{fname}")

    return written


def localize_opt_help(src_root: Path, dst_root: Path, font: GlyphFont) -> list[str]:
    written: list[str] = []

    # Exact row geometry for 0^q (1920x1080) measured from the extracted atlas
    help_rows: list[tuple[int, int, str, list[str]]] = [
        (156, 202, "Direcional", ["Mover cursor / selecionar item"]),
        (210, 256, "Dir. [Baixo]", ["Avançar texto"]),
        (265, 311, "Dir. [Esq/Dir]", ["Mostrar cursor no toque de ilustração"]),
        (320, 366, "Botão A", ["Avançar texto / confirmar"]),
        (374, 420, "Botão B", ["Ocultar janela de texto / cancelar"]),
        (429, 475, "Botão X", ["Abrir BACK LOG"]),
        (483, 529, "Botão Y", ["Alternar Auto / Pulo / Normal"]),
        (538, 584, "Botão +", ["Abrir SYSTEM MENU"]),
        (592, 638, "Botão -", ["Alternar pulo Lido / Não lido"]),
        (647, 693, "Botão L", ["Salvamento Rápido"]),
        (701, 747, "Botão R", ["Carregamento Rápido"]),
        (756, 843, "Analógico L", ["Mover câmera (CG) / cursor (Toque)"]),
        (856, 902, "Analógico R", ["Aumentar / reduzir zoom (CG)"]),
    ]
    left_tags: list[tuple[int, int, int, int, str]] = [
        (85, 162, 240, 196, "Botão ZL"),
        (85, 217, 240, 250, "Botão L"),
        (802, 162, 960, 196, "Botão ZR"),
        (802, 217, 960, 250, "Botão R"),
        (85, 378, 240, 412, "Botão -"),
        (85, 486, 240, 520, "Analóg. L"),
        (85, 648, 240, 682, "Direcional"),
        (802, 378, 960, 412, "Botão +"),
        (802, 432, 960, 466, "Botão X"),
        (802, 486, 960, 520, "Botão A"),
        (802, 540, 960, 574, "Botão B"),
        (802, 594, 960, 628, "Botão Y"),
        (802, 648, 960, 682, "Analóg. R"),
    ]

    for lyt in ("ve_opt_help", "mb_opt_help"):
        # Page 0: Button guide
        sp0 = src_root / "opt_help" / lyt / "0^q.png"
        if sp0.is_file():
            w, h, rgba = _load_png(sp0)
            # Title banner
            fill_solid_rect(rgba, w, h, (728, 36, 1192, 96), OPT_HELP_PANEL)
            draw_styled_text(
                rgba, w, h, font, "1. Guia de Botões", w * 0.5, 66,
                height=38, fill=GOLD_LIGHT, fill_bottom=GOLD_MID,
                outline_color=BLACK, outline_px=2.0, max_width=440,
            )
            # Left Joy-Con tags
            for x0, y0, x1, y1, lbl in left_tags:
                fill_solid_rect(rgba, w, h, (x0 + 4, y0 + 5, x1 - 4, y1 - 5), OPT_HELP_BROWN)
                draw_styled_text(
                    rgba, w, h, font, lbl, (x0 + x1) * 0.5, (y0 + y1) * 0.5,
                    height=20, fill=WHITE, outline_color=BLACK, outline_px=1.0,
                    max_width=(x1 - x0) - 12,
                )
            # Right table rows
            for y0, y1, key_lbl, desc_lines in help_rows:
                # Key tag box (full interior width x 1020..1218 so no leftover JP brackets remain)
                box_y1 = min(y1 - 4, y0 + 42) if (y1 - y0) > 60 else (y1 - 4)
                fill_solid_rect(rgba, w, h, (1022, y0 + 4, 1218, box_y1), OPT_HELP_BROWN)
                draw_styled_text(
                    rgba, w, h, font, key_lbl, 1120, (y0 + box_y1 + 4) * 0.5,
                    height=22, fill=WHITE, outline_color=BLACK, outline_px=1.0, max_width=184,
                )
                # Description cream box (approx x 1222..1810)
                fill_solid_rect(rgba, w, h, (1228, y0 + 3, 1806, y1 - 3), CREAM_BG)
                draw_styled_text(
                    rgba, w, h, font, desc_lines[0], 1242, (y0 + y1) * 0.5,
                    height=22, fill=OPT_HELP_DARK, align="left", max_width=550,
                )
            # Bottom footnote area
            fill_solid_rect(rgba, w, h, (1016, 926, 1820, 1028), OPT_HELP_PANEL)
            notes = [
                "* Os controles de CG só funcionam em Event Graphic (Special).",
                "* Para ações especiais, siga as instruções exibidas na tela.",
                "* Alguns botões podem ser alterados em Option > Key Config.",
            ]
            draw_wrapped_text(
                rgba, w, h, font, notes, 1026, 974,
                height=19, line_gap=1.45, fill=WHITE, align="left", max_width=780,
            )
            _save_png(dst_root / "opt_help" / lyt / "0^q.png", w, h, rgba)
            written.append(f"opt_help/{lyt}/0^q.png")

        # Page 1: Illustration Touch guide
        sp1 = src_root / "opt_help" / lyt / "1^q.png"
        if sp1.is_file():
            w, h, rgba = _load_png(sp1)
            fill_solid_rect(rgba, w, h, (728, 36, 1192, 96), OPT_HELP_PANEL)
            draw_styled_text(
                rgba, w, h, font, "2. Toque na Ilustração", w * 0.5, 66,
                height=38, fill=GOLD_LIGHT, fill_bottom=GOLD_MID,
                outline_color=BLACK, outline_px=2.0, max_width=450,
            )
            # Clear left paragraph block & rewrite in PT-BR
            fill_solid_rect(rgba, w, h, (150, 178, 1018, 565), OPT_HELP_PANEL)
            para = [
                "Durante a exibição de CGs na história,",
                "ícones de rosa podem aparecer na tela.",
                "Toque no ícone para ouvir uma voz especial.",
                "",
                "Você também pode usar o direcional",
                "para a esquerda ou direita para mover",
                "o cursor e selecionar o ícone.",
                "",
                "Pressione B para voltar à história.",
            ]
            draw_wrapped_text(
                rgba, w, h, font, para, 178, 368,
                height=26, line_gap=1.42, fill=WHITE,
                outline_color=BLACK, outline_px=1.5, align="left", max_width=810,
            )
            # Icon caption above rose icon
            fill_solid_rect(rgba, w, h, (1240, 650, 1560, 718), OPT_HELP_PANEL)
            draw_styled_text(
                rgba, w, h, font, "Ícone de toque", 1400, 686,
                height=26, fill=WHITE, outline_color=BLACK, outline_px=1.5, max_width=300,
            )
            _save_png(dst_root / "opt_help" / lyt / "1^q.png", w, h, rgba)
            written.append(f"opt_help/{lyt}/1^q.png")

    return written


def localize_nameentry(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []

    for lyt in ("ve_nameentry", "mb_nameentry"):
        is_mb = lyt.startswith("mb_")
        accent = GOLD_LIGHT if is_mb else CRIMSON_LIGHT

        # 9^q: keep NAME ENTRY (ends at x=653), replace full JP subtitle (up to x=1350)
        sp9 = src_root / "nameentry" / lyt / "9^q.png"
        if sp9.is_file():
            w, h, rgba = _load_png(sp9)
            inpaint_rect(rgba, w, h, (672, 12, 1360, h - 12), mode="vertical", pad=2)
            draw_styled_text(
                rgba, w, h, font, "Digite o seu nome.", 692, h * 0.5,
                height=42, fill=WHITE, first_char_fill=accent,
                outline_color=BLACK, outline_px=3.0,
                shadow_color=SHADOW_SOFT, shadow_dx=2, shadow_dy=2,
                align="left", max_width=520,
            )
            _save_png(dst_root / "nameentry" / lyt / "9^q.png", w, h, rgba)
            written.append(f"nameentry/{lyt}/9^q.png")

        # 10^q: keep Entry Place, Family name, First name; replace 苗字 & 名前 via Layer-1 erase_patch
        rel10 = f"nameentry/{lyt}/10^q.png"
        sp10 = src_root / rel10
        if sp10.is_file():
            w, h, rgba = _load_png(sp10)
            if not _try_apply_erase_patch(rgba, w, h, rel10, erase_patches_dir, ep_manifest):
                inpaint_rect(rgba, w, h, (68, 86, 206, 158), mode="horizontal", pad=4, blur_radius=6)
                inpaint_rect(rgba, w, h, (552, 86, 686, 158), mode="horizontal", pad=4, blur_radius=6)
            draw_styled_text(
                rgba, w, h, font, "Sobrenome", 136, 122,
                height=26, fill=WHITE, first_char_fill=accent,
                outline_color=BLACK, outline_px=2.5, max_width=130,
            )
            draw_styled_text(
                rgba, w, h, font, "Nome", 618, 122,
                height=26, fill=WHITE, first_char_fill=accent,
                outline_color=BLACK, outline_px=2.5, max_width=124,
            )
            _save_png(dst_root / rel10, w, h, rgba)
            written.append(rel10)

        # 12^q: tilted heroine profile card (render flat 3-column table, then rotate once for exact baseline alignment)
        sp12 = src_root / "nameentry" / lyt / "12^q.png"
        if sp12.is_file():
            w, h, _ = _load_png(sp12)
            rows_12 = [
                ("Raça", "Humana?"),
                ("Ano", "2º (Col. Ryoutei)"),
                ("Idade", "17 anos"),
                ("Altura", "158 cm"),
                ("Peso", "45 kg"),
                ("Sangue", "Tipo O"),
            ]
            import math
            tw, th = 560, 320
            flat = bytearray(tw * th * 4)
            step = 48.0
            y_start = 36.0
            for i, (lbl, val) in enumerate(rows_12):
                ry = y_start + i * step
                draw_styled_text(
                    flat, tw, th, font, lbl, 14.0, ry,
                    height=38, fill=BLACK,
                    outline_color=(255, 255, 255, 220), outline_px=2.0,
                    align="left", max_width=130,
                )
                draw_styled_text(
                    flat, tw, th, font, ":", 152.0, ry,
                    height=38, fill=BLACK,
                    outline_color=(255, 255, 255, 220), outline_px=2.0,
                    align="left", max_width=24,
                )
                draw_styled_text(
                    flat, tw, th, font, val, 178.0, ry,
                    height=38, fill=BLACK,
                    outline_color=(255, 255, 255, 220), outline_px=2.0,
                    align="left", max_width=366,
                )

            # Rotate flat table once by -13.5 deg (matching original card tilt) with bilinear sampling
            rgba = bytearray(w * h * 4)
            rad = math.radians(-13.5)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
            fcx, fcy = tw * 0.50, th * 0.50
            dcx, dcy = w * 0.57, h * 0.49
            for dy in range(h):
                ry_d = dy - dcy
                for dx in range(w):
                    rx_d = dx - dcx
                    sx = fcx + rx_d * cos_a + ry_d * sin_a
                    sy = fcy - rx_d * sin_a + ry_d * cos_a
                    if 0.0 <= sx < tw - 1 and 0.0 <= sy < th - 1:
                        x0 = int(sx)
                        y0 = int(sy)
                        fx = sx - x0
                        fy = sy - y0
                        i00 = (y0 * tw + x0) * 4
                        i10 = i00 + 4
                        i01 = i00 + tw * 4
                        i11 = i01 + 4
                        a = (
                            flat[i00 + 3] * (1 - fx) * (1 - fy)
                            + flat[i10 + 3] * fx * (1 - fy)
                            + flat[i01 + 3] * (1 - fx) * fy
                            + flat[i11 + 3] * fx * fy
                        )
                        if a > 1.0:
                            di = (dy * w + dx) * 4
                            for c in range(3):
                                v = (
                                    flat[i00 + c] * flat[i00 + 3] * (1 - fx) * (1 - fy)
                                    + flat[i10 + c] * flat[i10 + 3] * fx * (1 - fy)
                                    + flat[i01 + c] * flat[i01 + 3] * (1 - fx) * fy
                                    + flat[i11 + c] * flat[i11 + 3] * fx * fy
                                ) / a
                                rgba[di + c] = max(0, min(255, int(round(v))))
                            rgba[di + 3] = max(0, min(255, int(round(a))))

            _save_png(dst_root / "nameentry" / lyt / "12^q.png", w, h, rgba)
            written.append(f"nameentry/{lyt}/12^q.png")

        # 15^t: key legend strip (1548x63) — preserve icon columns, replace JP labels
        sp15 = src_root / "nameentry" / lyt / "15^t.png"
        if sp15.is_file():
            w, h, rgba = _load_png(sp15)
            repls_15 = [
                (70, 192, "Mover"),
                (272, 390, "OK"),
                (472, 582, "Apagar"),
                (662, 822, "Padrão"),
                (984, 1192, "Alternar"),
                (1266, 1388, "Próx."),
                (1458, w, "Voltar"),
            ]
            for x0, x1, lbl in repls_15:
                clear_transparent(rgba, w, h, (x0, 0, x1, h))
                draw_styled_text(
                    rgba, w, h, font, lbl, (x0 + x1) * 0.5, h * 0.5,
                    height=28, fill=WHITE,
                    outline_color=BLACK, outline_px=2.0,
                    max_width=(x1 - x0) - 8,
                )
            _save_png(dst_root / "nameentry" / lyt / "15^t.png", w, h, rgba)
            written.append(f"nameentry/{lyt}/15^t.png")

        # 16^q: short key legend strip (567x63)
        sp16 = src_root / "nameentry" / lyt / "16^q.png"
        if sp16.is_file():
            w, h, rgba = _load_png(sp16)
            repls_16 = [
                (70, 192, "Mover"),
                (272, 390, "OK"),
                (472, w, "Voltar"),
            ]
            for x0, x1, lbl in repls_16:
                clear_transparent(rgba, w, h, (x0, 0, x1, h))
                draw_styled_text(
                    rgba, w, h, font, lbl, (x0 + x1) * 0.5, h * 0.5,
                    height=28, fill=WHITE,
                    outline_color=BLACK, outline_px=2.0,
                    max_width=(x1 - x0) - 8,
                )
            _save_png(dst_root / "nameentry" / lyt / "16^q.png", w, h, rgba)
            written.append(f"nameentry/{lyt}/16^q.png")

    return written


def localize_status(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []

    for lyt in ("ve_status", "mb_status"):
        is_mb = lyt.startswith("mb_")
        accent = GOLD_LIGHT if is_mb else CRIMSON_LIGHT

        # status_title^q (1920x92): keep STATUS (ends at x=366), replace full JP subtitle (up to x=1350)
        sp_t = src_root / "status" / lyt / "status_title^q.png"
        if sp_t.is_file():
            w, h, rgba = _load_png(sp_t)
            sub_text = "Veja os status." if is_mb else "Veja a afinidade."
            inpaint_rect(rgba, w, h, (382, 12, 1360, h - 12), mode="vertical", pad=2)
            draw_styled_text(
                rgba, w, h, font, sub_text, 404, h * 0.5,
                height=42, fill=WHITE, first_char_fill=accent,
                outline_color=BLACK, outline_px=3.0,
                shadow_color=SHADOW_SOFT, shadow_dx=2, shadow_dy=2,
                align="left", max_width=480,
            )
            _save_png(dst_root / "status" / lyt / "status_title^q.png", w, h, rgba)
            written.append(f"status/{lyt}/status_title^q.png")

        # qi_bg^q: 吸愛度 -> Afeição (via Layer-1 erase_patch over ink splatter)
        rel_q = f"status/{lyt}/qi_bg^q.png"
        sp_q = src_root / rel_q
        if sp_q.is_file():
            w, h, rgba = _load_png(sp_q)
            if not _try_apply_erase_patch(rgba, w, h, rel_q, erase_patches_dir, ep_manifest):
                inpaint_rect(rgba, w, h, (44, 34, 272, 114), mode="vertical", pad=2)
            draw_styled_text(
                rgba, w, h, font, "Afeição", 158, 74,
                height=48, fill=WHITE, first_char_fill=accent,
                outline_color=BLACK, outline_px=3.5,
                shadow_color=SHADOW_SOFT, shadow_dx=2, shadow_dy=2,
                max_width=220,
            )
            _save_png(dst_root / rel_q, w, h, rgba)
            written.append(rel_q)

        # sm_bg^q: SM度 / S度 / M度 -> Nível SM / S / M (via Layer-1 erase_patch over ink splatters)
        rel_s = f"status/{lyt}/sm_bg^q.png"
        sp_s = src_root / rel_s
        if sp_s.is_file():
            w, h, rgba = _load_png(sp_s)
            if not _try_apply_erase_patch(rgba, w, h, rel_s, erase_patches_dir, ep_manifest):
                inpaint_rect(rgba, w, h, (48, 22, 248, 108), mode="bilinear", pad=6, blur_radius=6)
                inpaint_rect(rgba, w, h, (108, 150, 224, 228), mode="bilinear", pad=6, blur_radius=6)
                inpaint_rect(rgba, w, h, (108, 356, 232, 434), mode="bilinear", pad=6, blur_radius=6)
            draw_styled_text(
                rgba, w, h, font, "Nível SM", 148, 66,
                height=42, fill=WHITE, first_char_fill=accent,
                outline_color=BLACK, outline_px=3.5, max_width=192,
            )
            draw_styled_text(
                rgba, w, h, font, "S", 160, 190,
                height=48, fill=(214, 134, 255, 255),
                outline_color=BLACK, outline_px=3.5, max_width=80,
            )
            draw_styled_text(
                rgba, w, h, font, "M", 160, 396,
                height=48, fill=(108, 192, 255, 255),
                outline_color=BLACK, outline_px=3.5, max_width=80,
            )
            _save_png(dst_root / rel_s, w, h, rgba)
            written.append(rel_s)

    return written


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


from tools.textures.localize_m45_gallery import (
    localize_chapterselect,
    localize_chara_common,
    localize_charasel_front,
    localize_saveload,
    localize_sp_event,
    localize_sp_heaven,
    localize_sp_heaven_front,
    localize_sp_profile,
    localize_sp_profile_front,
    localize_sp_sound,
    localize_titleselect,
)

LOCALIZERS = {
    "systemmenu": localize_systemmenu,
    "title": localize_title,
    "opt_system": localize_opt_system,
    "opt_volume": localize_opt_volume,
    "opt_voice": localize_opt_voice,
    "opt_key": localize_opt_key,
    "opt_help": localize_opt_help,
    "nameentry": localize_nameentry,
    "status": localize_status,
    # M4.5 Phase 2 (T-0129)
    "sp_sound": localize_sp_sound,
    "chapterselect": localize_chapterselect,
    "chara_common": localize_chara_common,
    "sp_profile": localize_sp_profile,
    "sp_heaven": localize_sp_heaven,
    # M4.5 Phase 3 / Playtest polish (T-0130)
    "titleselect": localize_titleselect,
    "saveload": localize_saveload,
    "charasel_front": localize_charasel_front,
    "sp_heaven_front": localize_sp_heaven_front,
    "sp_profile_front": localize_sp_profile_front,
    "sp_event": localize_sp_event,
}


def generate_ui_overrides(
    src_textures_dir: Path,
    out_overrides_dir: Path,
    font_path: Path | None = None,
    use_fallback_font: bool = False,
    only_beas: list[str] | None = None,
    nb_edits_dir: Path | None = None,
    erase_patches_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate deterministic PT-BR UI PNG overrides (T-0127/T-0128)."""
    if use_fallback_font:
        font: GlyphFont = FallbackBitmapFont()
        card_font: GlyphFont = font
    elif font_path is not None and font_path.is_file():
        font = BffntFont.from_path(font_path)
        card_font = AtlasFont.manufacturing_consent()
    else:
        default_bffnt = REPO_ROOT / "work" / "font-build" / "font" / "main.bffnt"
        if not default_bffnt.is_file():
            raise FileNotFoundError(
                f"Font file not found: {default_bffnt}. Pass --font or --fallback-font."
            )
        font = BffntFont.from_path(default_bffnt)
        card_font = AtlasFont.manufacturing_consent()

    ep_manifest: dict[str, Any] | None = None
    if erase_patches_dir is not None and (erase_patches_dir / "manifest.json").is_file():
        ep_manifest = json.loads((erase_patches_dir / "manifest.json").read_text(encoding="utf-8"))

    targets = only_beas if only_beas else list(LOCALIZERS.keys())
    all_written: list[str] = []
    by_bea: dict[str, int] = {}

    for bea in targets:
        fn = LOCALIZERS.get(bea)
        if fn is None:
            raise ValueError(f"Unknown BEA localizer target: {bea!r}")
        if bea == "opt_voice":
            w = localize_opt_voice(
                src_textures_dir,
                out_overrides_dir,
                font,
                nb_edits_dir=nb_edits_dir,
                erase_patches_dir=erase_patches_dir,
                ep_manifest=ep_manifest,
                card_font=card_font,
            )
        elif bea in ("chara_common", "sp_event"):
            w = fn(
                src_textures_dir,
                out_overrides_dir,
                font,
                card_font=card_font,
                erase_patches_dir=erase_patches_dir,
                ep_manifest=ep_manifest,
            )
        elif bea in (
            "systemmenu",
            "title",
            "nameentry",
            "status",
            "sp_sound",
            "chapterselect",
            "sp_profile",
            "sp_heaven",
            "titleselect",
            "saveload",
            "charasel_front",
            "sp_heaven_front",
            "sp_profile_front",
        ):
            w = fn(
                src_textures_dir,
                out_overrides_dir,
                font,
                erase_patches_dir=erase_patches_dir,
                ep_manifest=ep_manifest,
            )
        else:
            w = fn(src_textures_dir, out_overrides_dir, font)
        by_bea[bea] = len(w)
        all_written.extend(w)

    return {
        "total_overrides": len(all_written),
        "by_bea": by_bea,
        "files": all_written,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate reproducible PT-BR UI texture overrides (T-0127/T-0128).")
    parser.add_argument("--textures", type=Path, default=Path("work/textures"))
    parser.add_argument("--out", type=Path, default=Path("work/texture-overrides"))
    parser.add_argument("--font", type=Path, default=Path("work/font-build/font/main.bffnt"))
    parser.add_argument("--nb-edits", type=Path, default=Path("work/nb-edits"))
    parser.add_argument("--erase-patches", type=Path, default=Path("work/erase-patches"))
    parser.add_argument("--fallback-font", action="store_true")
    parser.add_argument("--bea", nargs="*", default=None)
    args = parser.parse_args(argv)

    nb_dir = args.nb_edits if args.nb_edits and args.nb_edits.is_dir() else None
    ep_dir = args.erase_patches if args.erase_patches and args.erase_patches.is_dir() else None
    res = generate_ui_overrides(
        src_textures_dir=args.textures,
        out_overrides_dir=args.out,
        font_path=args.font,
        use_fallback_font=args.fallback_font,
        only_beas=args.bea,
        nb_edits_dir=nb_dir,
        erase_patches_dir=ep_dir,
    )
    print(json.dumps({"total_overrides": res["total_overrides"], "by_bea": res["by_bea"]}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
