"""Reproducible M4.5 Gallery & Selection UI texture localizer (T-0129).

Covers the 5 localized BEAs of T-0129 (HDB `ve_*` and More,Blood `mb_*`):
  - `sp_sound`      : 22 Japanese OST track titles -> official romaji + 2 title banners
  - `chapterselect` : 17 procedural headers/endings/prologue/epilogue + 1 select_bg
  - `chara_common`  : 16 `charasel_content_*a` (procedural) + 16 `charasel_name_*` (vertical romaji)
                      + 16 `charasel_content_*b` (colored splat clean-plate + romaji)
  - `sp_profile`    : 4 `prof_label_*` (procedural) + 18 `prof_00..10` parchment cards
  - `sp_heaven`     : `0^q.png` (procedural footer) + `3^q.png` (tilted banner)

Note: `familyselect` (SCARLET/ORANGE/VIOLET) and `chaptertitle` (Vampire/Manservant/Brute End)
contain zero Japanese text and remain untouched per editorial rules.

Zero copyrighted game images or binaries are stored in the repository (ADR-0003).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from tools.textures.composite_nb import ErasePatch, apply_erase_patch
from tools.textures.font_render import (
    GlyphFont,
    RGBA,
    clear_transparent,
    draw_styled_text,
    inpaint_rect,
)
from tools.textures.png_io import decode_png_rgba, encode_png_rgba

# ---------------------------------------------------------------------------
# Palettes & character metadata
# ---------------------------------------------------------------------------

WHITE: RGBA = (255, 255, 255, 255)
BLACK: RGBA = (12, 8, 10, 255)
INK_DARK: RGBA = (24, 14, 16, 255)
CRIMSON: RGBA = (142, 24, 38, 255)
CRIMSON_LIGHT: RGBA = (255, 212, 216, 255)
GOLD_LIGHT: RGBA = (247, 227, 140, 255)
GOLD_MID: RGBA = (196, 160, 78, 255)
GOLD_HALO: RGBA = (240, 224, 170, 225)
SHADOW_DARK: RGBA = (0, 0, 0, 195)
PARCHMENT_HEADER: RGBA = (118, 24, 34, 255)
PARCHMENT_BODY: RGBA = (36, 24, 22, 255)
MB_PROF_HEADER: RGBA = (52, 34, 18, 255)
MB_PROF_BODY: RGBA = (28, 22, 18, 255)

# Official romaji track titles for the 11 Japanese tracks in mb_sp_sound (15 others are already English)
SOUND_TRACK_ROMAJI: dict[int, str] = {
    2: "Kindan Gensou Gothic Gekijou",
    3: "Aru Kimyou na Ichizoku no Nichijou",
    4: "Soushitsu Tournament",
    7: "Monzetsu Catastrophe",
    8: "Higekiteki Tenkai no Tame no Ballad",
    10: "Chishiryou Chronoclasm",
    11: "Todoketai Ai to Hanpirei Shita Boku no Kyuuyoku",
    12: "NEVER ENDING LOVERS ~Shuushou no Owari ni~",
    13: "Kyuuketsu no Tame no Shitsunaigaku",
    14: "Meikyuu Gestalt",
    22: "Kindan Musou no Shuuen",
}

# Character ordering in chara_common (1..6 Sakamaki, 7..10 Mukami)
# (short_name, full_name, accent_rgb)
CHARA_COMMON_CAST: dict[int, tuple[str, str, RGBA]] = {
    1: ("Shu", "Shu Sakamaki", (245, 220, 70, 255)),
    2: ("Reiji", "Reiji Sakamaki", (100, 128, 232, 255)),
    3: ("Ayato", "Ayato Sakamaki", (226, 48, 52, 255)),
    4: ("Kanato", "Kanato Sakamaki", (176, 86, 228, 255)),
    5: ("Laito", "Laito Sakamaki", (102, 206, 86, 255)),
    6: ("Subaru", "Subaru Sakamaki", (210, 210, 218, 255)),
    7: ("Ruki", "Ruki Mukami", (184, 184, 198, 255)),
    8: ("Kou", "Kou Mukami", (242, 110, 184, 255)),
    9: ("Yuma", "Yuma Mukami", (242, 154, 62, 255)),
    10: ("Azusa", "Azusa Mukami", (92, 218, 228, 255)),
}

# Profile card PT-BR data (verified from original JP cards)
MB_PROFILE_LABELS: list[str] = [
    "Idade / Ano",
    "Altura / Peso / Sangue",
    "Comida favorita",
    "O que detesta",
    "Bem mais precioso",
    "Passatempo",
    "Tamanho do pé",
    "Interesse atual",
]

VE_PROFILE_LABELS: list[str] = [
    "Idade / Ano",
    "Altura / Peso / Sangue",
    "Comida favorita",
    "O que detesta",
    "Bem mais precioso",
    "Passatempo",
]

PROFILE_DATA: dict[int, list[str]] = {
    0: ["? ? ? ? ? ? ?"] * 8,
    1: [
        "19 anos / 3º ano (Acad. Ryoutei)",
        "180 cm / 65 kg / Tipo AB",
        "Bife malpassado",
        "Doces",
        "Discos de Brahms",
        "Violino e apreciar música",
        "27,5 cm",
        "Nada em especial",
    ],
    2: [
        "18 anos / 3º ano (Acad. Ryoutei)",
        "183 cm / 67 kg / Tipo O",
        "Carbonara",
        "Nada em especial",
        "Coleção de remédios",
        "Colecionar louças",
        "27 cm",
        "Criar colírios experimentais",
    ],
    3: [
        "17 anos / 2º ano (Acad. Ryoutei)",
        "174 cm / 62 kg / Tipo O",
        "Takoyaki",
        "Pimentão",
        "Nada em especial",
        "Basquete",
        "26,5 cm",
        "Hóquei no gelo",
    ],
    4: [
        "17 anos / 2º ano (Acad. Ryoutei)",
        "165 cm / 56 kg / Tipo O",
        "Doces e guloseimas em geral",
        "Comida apimentada",
        "Teddy",
        "Colecionar bonecas",
        "25 cm",
        "Fazer pingentes de miçangas",
    ],
    5: [
        "17 anos / 2º ano (Acad. Ryoutei)",
        "174 cm / 61 kg / Tipo O",
        "Macaron",
        "Peixe cru",
        "Garotas do mundo inteiro",
        "Palavras cruzadas",
        "26 cm",
        "Navegar na internet",
    ],
    6: [
        "16 anos / 1º ano (Acad. Ryoutei)",
        "178 cm / 67 kg / Tipo A",
        "Nada em especial",
        "Alho",
        "Faca de prata",
        "Nada em especial",
        "28 cm",
        "Meditar dentro do caixão",
    ],
    7: [
        "18 anos / 3º ano (Acad. Ryoutei)",
        "180 cm / 64 kg / Tipo AB",
        "Sopa",
        "Comida muito temperada",
        "Livro dado por seu pai",
        "Quebra-cabeças",
        "27,5 cm",
        "Culinária criativa",
    ],
    8: [
        "17 anos / 3º ano (Acad. Ryoutei)",
        "176 cm / 55 kg / Tipo B",
        "Vongole bianco",
        "Nada em especial",
        "Seu rosto",
        "Dança",
        "26 cm",
        "Design de figurinos",
    ],
    9: [
        "17 anos / 3º ano (Acad. Ryoutei)",
        "190 cm / 70 kg / Tipo O",
        "Cubos de açúcar",
        "Curry",
        "Sugar-chan e seus vegetais",
        "Horta caseira",
        "29 cm",
        "Pecuária leiteira",
    ],
    10: [
        "17 anos / 3º ano (Acad. Ryoutei)",
        "170 cm / 50 kg / Tipo A",
        "Shichimi togarashi",
        "Pimentão",
        "Suas cicatrizes",
        "Polir sua coleção de facas",
        "25,5 cm",
        "Visitar farmácias",
    ],
}

# Rich original watercolor splat base colors per character (1..10)
SPLAT_BASE_RGB: dict[int, tuple[int, int, int]] = {
    1: (238, 224, 34),   # Shu: yellow
    2: (28, 36, 138),    # Reiji: deep navy
    3: (192, 12, 18),    # Ayato: deep crimson
    4: (114, 14, 148),   # Kanato: rich purple
    5: (28, 128, 18),    # Laito: emerald green
    6: (142, 142, 146),  # Subaru: silver gray
    7: (18, 16, 20),     # Ruki: ink black
    8: (224, 28, 142),   # Kou: hot magenta
    9: (228, 122, 24),   # Yuma: rich orange
    10: (52, 202, 218),  # Azusa: bright cyan
}

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _load_png(path: Path) -> tuple[int, int, bytearray]:
    w, h, data = decode_png_rgba(path.read_bytes())
    return w, h, bytearray(data)


def _save_png(path: Path, w: int, h: int, rgba: bytearray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_png_rgba(w, h, rgba))


def _load_erase_patch(
    ep_dir: Path | None, ep_manifest: dict[str, Any] | None, rel_key: str
) -> ErasePatch | None:
    if ep_dir is None or ep_manifest is None:
        return None
    entry = ep_manifest.get(rel_key)
    if not isinstance(entry, dict):
        return None
    patch_file = ep_dir / entry.get("patch_file", rel_key)
    if not patch_file.is_file():
        return None
    pw, ph, prgba = decode_png_rgba(patch_file.read_bytes())
    return ErasePatch(
        x=int(entry["x"]),
        y=int(entry["y"]),
        width=pw,
        height=ph,
        rgba=prgba,
        changed_pixels=int(entry.get("changed_pixels", 0)),
        opaque_pixels=int(entry.get("opaque_pixels", 1)),
    )


def _clear_neutral_pixels(
    rgba: bytearray, w: int, h: int, x0: int, y0: int, x1: int, y1: int, chroma_max: int = 28
) -> None:
    """Clear neutral/white/gray/black pixels (katakana + black outline) while preserving gold."""
    for y in range(max(0, y0), min(h, y1)):
        row = y * w * 4
        for x in range(max(0, x0), min(w, x1)):
            i = row + x * 4
            a = rgba[i + 3]
            if a == 0:
                continue
            r, g, b = rgba[i], rgba[i + 1], rgba[i + 2]
            if max(r, g, b) - min(r, g, b) <= chroma_max:
                rgba[i] = rgba[i + 1] = rgba[i + 2] = rgba[i + 3] = 0


def _clear_ornament_middle(
    rgba: bytearray, w: int, h: int, y_band: tuple[int, int]
) -> None:
    """Clear text in the middle band of charasel_content_*a while preserving top/bottom filigree."""
    from collections import deque

    y_lo, y_hi = y_band
    visited = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            idx = y * w + x
            if visited[idx] or rgba[idx * 4 + 3] <= 140:
                continue
            q = deque([(x, y)])
            visited[idx] = 1
            comp: list[tuple[int, int]] = []
            min_y = max_y = y
            while q:
                cx, cy = q.popleft()
                comp.append((cx, cy))
                if cy < min_y:
                    min_y = cy
                if cy > max_y:
                    max_y = cy
                for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                    if 0 <= nx < w and 0 <= ny < h:
                        nidx = ny * w + nx
                        if not visited[nidx] and rgba[nidx * 4 + 3] > 140:
                            visited[nidx] = 1
                            q.append((nx, ny))
            # If the component lies predominantly inside the middle text band, erase it + halo
            if min_y >= y_lo and max_y <= y_hi:
                for cx, cy in comp:
                    for dy in range(-5, 6):
                        ny = cy + dy
                        if ny < y_lo - 4 or ny > y_hi + 4 or ny < 0 or ny >= h:
                            continue
                        for dx in range(-5, 6):
                            nx = cx + dx
                            if 0 <= nx < w:
                                off = (ny * w + nx) * 4
                                rgba[off] = rgba[off + 1] = rgba[off + 2] = rgba[off + 3] = 0
    # Clear any remaining low-alpha text glow strictly inside the inner core
    clear_transparent(rgba, w, h, (24, y_lo + 6, w - 24, y_hi - 6))


def _rotate_rgba_90_cw(rgba: bytearray, w: int, h: int) -> tuple[int, int, bytearray]:
    """Rotate an RGBA buffer 90 degrees clockwise: (w, h) -> (h, w)."""
    nw, nh = h, w
    out = bytearray(nw * nh * 4)
    for y in range(h):
        for x in range(w):
            nx = h - 1 - y
            ny = x
            src = (y * w + x) * 4
            dst = (ny * nw + nx) * 4
            out[dst:dst + 4] = rgba[src:src + 4]
    return nw, nh, out


def _draw_rotated_text_box(
    rgba: bytearray,
    w: int,
    h: int,
    font: GlyphFont,
    text: str,
    cx: int,
    cy: int,
    angle_deg: float,
    **text_kwargs: Any,
) -> None:
    """Render styled text onto a temporary transparent canvas, rotate by angle_deg (CCW), and alpha-blit."""
    bw = min(w, int(text_kwargs.get("max_width", 600)) + 80)
    bh = int(text_kwargs.get("height", 36) * 2.4) + 32
    buf = bytearray(bw * bh * 4)
    draw_styled_text(buf, bw, bh, font, text, bw // 2, bh // 2, align="center", **text_kwargs)
    rad = math.radians(-angle_deg)  # screen coords (y down)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    bcx = bw / 2.0
    bcy = bh / 2.0
    # Bound destination region
    rad_r = int(math.hypot(bw / 2.0, bh / 2.0)) + 2
    x0 = max(0, cx - rad_r)
    x1 = min(w, cx + rad_r)
    y0 = max(0, cy - rad_r)
    y1 = min(h, cy + rad_r)
    for dy in range(y0, y1):
        ry = dy - cy
        for dx in range(x0, x1):
            rx = dx - cx
            sx = bcx + rx * cos_a + ry * sin_a
            sy = bcy - rx * sin_a + ry * cos_a
            ix, iy = int(sx), int(sy)
            if 0 <= ix < bw - 1 and 0 <= iy < bh - 1:
                fx, fy = sx - ix, sy - iy
                i00 = (iy * bw + ix) * 4
                i10 = i00 + 4
                i01 = i00 + bw * 4
                i11 = i01 + 4
                sa = (
                    buf[i00 + 3] * (1 - fx) * (1 - fy)
                    + buf[i10 + 3] * fx * (1 - fy)
                    + buf[i01 + 3] * (1 - fx) * fy
                    + buf[i11 + 3] * fx * fy
                )
                if sa <= 1.0:
                    continue
                sr = (
                    buf[i00] * (1 - fx) * (1 - fy)
                    + buf[i10] * fx * (1 - fy)
                    + buf[i01] * (1 - fx) * fy
                    + buf[i11] * fx * fy
                )
                sg = (
                    buf[i00 + 1] * (1 - fx) * (1 - fy)
                    + buf[i10 + 1] * fx * (1 - fy)
                    + buf[i01 + 1] * (1 - fx) * fy
                    + buf[i11 + 1] * fx * fy
                )
                sb = (
                    buf[i00 + 2] * (1 - fx) * (1 - fy)
                    + buf[i10 + 2] * fx * (1 - fy)
                    + buf[i01 + 2] * (1 - fx) * fy
                    + buf[i11 + 2] * fx * fy
                )
                di = (dy * w + dx) * 4
                alpha = sa / 255.0
                inv = 1.0 - alpha
                da = rgba[di + 3] / 255.0
                out_a = alpha + da * inv
                if out_a > 1e-6:
                    rgba[di] = min(255, int(round((sr * alpha + rgba[di] * da * inv) / out_a)))
                    rgba[di + 1] = min(255, int(round((sg * alpha + rgba[di + 1] * da * inv) / out_a)))
                    rgba[di + 2] = min(255, int(round((sb * alpha + rgba[di + 2] * da * inv) / out_a)))
                    rgba[di + 3] = min(255, int(round(out_a * 255.0)))


def _recolor_splat_from_clean(
    orig_rgba: bytearray,
    clean_yellow_rgba: bytes,
    w: int,
    h: int,
    target_rgb: tuple[int, int, int],
) -> bytearray:
    """Apply clean watercolor splat texture tinted to target_rgb inside the middle band of charasel_content_*b."""
    out = bytearray(orig_rgba)
    tr, tg, tb = target_rgb
    for y in range(54, h - 54):
        row = y * w * 4
        for x in range(20, w - 20):
            i = row + x * 4
            oa = orig_rgba[i + 3]
            ca = clean_yellow_rgba[i + 3]
            if oa < 8 or ca < 8:
                continue
            cr, cg, cb = clean_yellow_rgba[i], clean_yellow_rgba[i + 1], clean_yellow_rgba[i + 2]
            # Preserve top/bottom filigree ornaments
            if cb > 180 and abs(cr - cb) < 25 and (y < 68 or y > h - 68):
                continue
            # If the clean plate is pure white background (outside the yellow splat silhouette), make transparent
            if cr > 236 and cg > 236 and cb > 236 and abs(cr - cb) < 12:
                out[i] = out[i + 1] = out[i + 2] = out[i + 3] = 0
                continue
            # Clean yellow splat has high R/G (~220..245) and low B (~20..80); white outer halo has high B (>165)
            lum = max(0.35, min(1.05, (cr * 0.55 + cg * 0.45) / 230.0))
            whiteness = max(0.0, min(1.0, (cb - 165.0) / 85.0))
            nr = int(round((tr * lum) * (1.0 - whiteness) + 245 * whiteness))
            ng = int(round((tg * lum) * (1.0 - whiteness) + 245 * whiteness))
            nb = int(round((tb * lum) * (1.0 - whiteness) + 245 * whiteness))
            out[i] = max(0, min(255, nr))
            out[i + 1] = max(0, min(255, ng))
            out[i + 2] = max(0, min(255, nb))
            out[i + 3] = min(oa, ca)
    return out


# ---------------------------------------------------------------------------
# 1. sp_sound
# ---------------------------------------------------------------------------


def localize_sp_sound(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []

    # 1a. All 11 Japanese track title strips (a=unselected white, b=selected gold)
    for track_num, romaji in SOUND_TRACK_ROMAJI.items():
        for state in ("a", "b"):
            rel = f"sp_sound/mb_sp_sound/sound_name_{track_num}{state}^q.png"
            src = src_root / rel
            if not src.is_file():
                continue
            w, h, rgba = _load_png(src)
            # Preserve original track number on left (x=0..200), clear title region (x=205..w)
            clear_transparent(rgba, w, h, (205, 0, w, h))
            fill = WHITE if state == "a" else GOLD_LIGHT
            outline = BLACK if state == "a" else (42, 28, 8, 255)
            draw_styled_text(
                rgba, w, h, font, romaji,
                228, h // 2 - 2,
                height=38, align="left",
                fill=fill, outline_color=outline, outline_px=3.0,
                shadow_dx=2, shadow_dy=2, shadow_color=SHADOW_DARK,
                max_width=w - 260,
            )
            _save_png(dst_root / rel, w, h, rgba)
            written.append(rel)

    # 1b. mb_sp_sound/sound_title^q.png (798x224) — requires clean plate erase_patch
    mb_title = "sp_sound/mb_sp_sound/sound_title^q.png"
    mb_ep = _load_erase_patch(erase_patches_dir, ep_manifest, mb_title)
    if mb_ep is not None and (src_root / mb_title).is_file():
        w, h, rgba = _load_png(src_root / mb_title)
        rgba = apply_erase_patch(rgba, w, h, mb_ep)
        draw_styled_text(
            rgba, w, h, font, "Ouça as músicas do jogo",
            560, 162,
            height=30, align="center",
            fill=WHITE, outline_color=BLACK, outline_px=3.0,
            shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
            max_width=420,
        )
        _save_png(dst_root / mb_title, w, h, rgba)
        written.append(mb_title)

    # 1c. ve_sp_sound/sound_title^q.png (790x215) — requires clean plate erase_patch
    ve_title = "sp_sound/ve_sp_sound/sound_title^q.png"
    ve_ep = _load_erase_patch(erase_patches_dir, ep_manifest, ve_title)
    if ve_ep is not None and (src_root / ve_title).is_file():
        w, h, rgba = _load_png(src_root / ve_title)
        rgba = apply_erase_patch(rgba, w, h, ve_ep)
        _draw_rotated_text_box(
            rgba, w, h, font, "Ouça as músicas do jogo",
            cx=420, cy=114, angle_deg=11.0,
            height=30, fill=(108, 28, 42, 255),
            shadow_color=(255, 255, 255, 160), shadow_dx=1, shadow_dy=1,
            max_width=480,
        )
        _save_png(dst_root / ve_title, w, h, rgba)
        written.append(ve_title)

    return written


# ---------------------------------------------------------------------------
# 2. chapterselect
# ---------------------------------------------------------------------------


def localize_chapterselect(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []

    # 2a. Header bars: CHAPTER SELECT + "Escolha um cenário."
    for sub in ("mb_chapterselect", "ve_chapterselect"):
        rel = f"chapterselect/{sub}/chapter_select^q.png"
        src = src_root / rel
        if not src.is_file():
            continue
        w, h, rgba = _load_png(src)
        # Inpaint only the Japanese subtitle box (x=892..1480, y=20..82) to keep CHAPTER SELECT & gradient intact
        inpaint_rect(rgba, w, h, (892, 20, 1480, 82), mode="vertical")
        draw_styled_text(
            rgba, w, h, font, "Escolha um cenário.",
            906, 52,
            height=28, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=2.0,
            max_width=520,
        )
        _save_png(dst_root / rel, w, h, rgba)
        written.append(rel)

    # 2b. MB endings: ed1..3 + ed1_s..3_s (use clean full_plate for _s when available!)
    mb_endings = [
        ("ed1", "Final Vampiro", 394, 396, 384),
        ("ed2", "Final Servo", 450, 486, 444),
        ("ed3", "Final Bruto", 294, 316, 288),
    ]
    for stem, label, clear_x, neutral_x, right_x in mb_endings:
        for selected in (False, True):
            suf = "_s" if selected else ""
            rel = f"chapterselect/mb_chapterselect/{stem}{suf}^q.png"
            src = src_root / rel
            if not src.is_file():
                continue
            w, h, rgba = _load_png(src)
            plate = _load_erase_patch(erase_patches_dir, ep_manifest, rel) if selected else None
            if plate is not None and plate.width == w and plate.height == h:
                rgba = bytearray(plate.rgba)
            else:
                clear_transparent(rgba, w, h, (0, 0, clear_x, h))
                if neutral_x > clear_x:
                    _clear_neutral_pixels(rgba, w, h, clear_x, 0, neutral_x, h, chroma_max=32)
            draw_styled_text(
                rgba, w, h, font, label,
                right_x, h // 2 + 2,
                height=34, align="right",
                fill=GOLD_LIGHT if selected else WHITE,
                outline_color=BLACK,
                outline_px=3.2,
                shadow_color=GOLD_HALO if selected else SHADOW_DARK,
                shadow_dx=0 if selected else 2, shadow_dy=0 if selected else 2,
                max_width=right_x - 24,
            )
            _save_png(dst_root / rel, w, h, rgba)
            written.append(rel)

    # 2c. MB prologue & epilogue (pure transparent bg)
    for fname, label in (("prologue^q.png", "Prólogo"), ("epilogue^q.png", "Epílogo")):
        rel = f"chapterselect/mb_chapterselect/{fname}"
        src = src_root / rel
        if not src.is_file():
            continue
        w, h, rgba = _load_png(src)
        clear_transparent(rgba, w, h, (0, 0, w, h))
        draw_styled_text(
            rgba, w, h, font, label,
            w // 2, h // 2,
            height=42, align="center",
            fill=WHITE, outline_color=BLACK, outline_px=3.5,
            shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
            max_width=w - 28,
        )
        _save_png(dst_root / rel, w, h, rgba)
        written.append(rel)

    # 2d. MB select_bg^q.png (1056x580) — clean plate erase_patch + alpha-ghost cleanup
    sel_bg = "chapterselect/mb_chapterselect/select_bg^q.png"
    sel_ep = _load_erase_patch(erase_patches_dir, ep_manifest, sel_bg)
    if sel_ep is not None and (src_root / sel_bg).is_file():
        w, h, rgba = _load_png(src_root / sel_bg)
        rgba = apply_erase_patch(rgba, w, h, sel_ep)
        # Inpaint text-row bands so higher-alpha katakana strokes don't leave alpha ghosts on the semi-transparent gradient
        inpaint_rect(rgba, w, h, (370, 128, 905, 198), mode="vertical")
        inpaint_rect(rgba, w, h, (295, 294, 680, 366), mode="vertical")
        draw_styled_text(
            rgba, w, h, font, "— Parte de Situação —",
            390, 166,
            height=30, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=3.0,
            max_width=520,
        )
        draw_styled_text(
            rgba, w, h, font, "— Parte da História —",
            310, 330,
            height=30, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=3.0,
            max_width=520,
        )
        _save_png(dst_root / sel_bg, w, h, rgba)
        written.append(sel_bg)

    # 2e. VE chapterselect procedural labels (pure transparent bg)
    ve_labels = [
        ("10^q.png", "História pós-Final 01", 24),
        ("12^q.png", "Pós-Final 01", 40),
        ("20^q.png", "Final 01", 42),
        ("21^q.png", "Final 02", 42),
        ("22^q.png", "Final 03", 42),
        ("24^q.png", "Epílogo", 42),
        ("30^q.png", "Prólogo", 42),
    ]
    for fname, label, fsize in ve_labels:
        rel = f"chapterselect/ve_chapterselect/{fname}"
        src = src_root / rel
        if not src.is_file():
            continue
        w, h, rgba = _load_png(src)
        clear_transparent(rgba, w, h, (0, 0, w, h))
        draw_styled_text(
            rgba, w, h, font, label,
            w // 2, h // 2,
            height=fsize, align="center",
            fill=WHITE, outline_color=BLACK, outline_px=3.2 if fsize >= 36 else 2.2,
            shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
            max_width=w - 20,
        )
        _save_png(dst_root / rel, w, h, rgba)
        written.append(rel)

    return written


# ---------------------------------------------------------------------------
# 3. chara_common
# ---------------------------------------------------------------------------


def localize_chara_common(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    card_font: GlyphFont | None = None,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []
    title_font = card_font or font

    # Check if we have the clean uncut filigree plate for charasel_content_*a
    plate_1a_key = "chara_common/mb_chara_common/charasel_content_1a^q.png"
    plate_1a = _load_erase_patch(erase_patches_dir, ep_manifest, plate_1a_key)

    # Check if we have the clean splat erase patch (extracted from mb_chara_common/charasel_content_1b^q.png)
    splat_key = "chara_common/mb_chara_common/charasel_content_1b^q.png"
    splat_ep = _load_erase_patch(erase_patches_dir, ep_manifest, splat_key)
    clean_splat_rgba: bytes | None = None
    clean_splat_wh: tuple[int, int] = (0, 0)
    if splat_ep is not None and (src_root / splat_key).is_file():
        sw, sh, srgba = _load_png(src_root / splat_key)
        clean_splat_rgba = bytes(apply_erase_patch(srgba, sw, sh, splat_ep))
        clean_splat_wh = (sw, sh)

    for sub, count in (("mb_chara_common", 10), ("ve_chara_common", 6)):
        is_mb = sub.startswith("mb_")
        for idx in range(1, count + 1):
            short_name, full_name, accent = CHARA_COMMON_CAST[idx]

            # 3a. charasel_content_<idx>a^q.png (use clean uncut filigree plate when available!)
            rel_a = f"chara_common/{sub}/charasel_content_{idx}a^q.png"
            if (src_root / rel_a).is_file():
                w, h, rgba = _load_png(src_root / rel_a)
                if plate_1a is not None:
                    if (w, h) == (plate_1a.width, plate_1a.height):
                        rgba = bytearray(plate_1a.rgba)
                    else:
                        # Center-crop 256x222 plate to 250x222 (VE)
                        ox = max(0, (plate_1a.width - w) // 2)
                        cropped = bytearray(w * h * 4)
                        for yy in range(min(h, plate_1a.height)):
                            srow = (yy * plate_1a.width + ox) * 4
                            drow = yy * w * 4
                            cropped[drow:drow + w * 4] = plate_1a.rgba[srow:srow + w * 4]
                        rgba = cropped
                else:
                    _clear_ornament_middle(rgba, w, h, (68, h - 68))
                draw_styled_text(
                    rgba, w, h, title_font, short_name,
                    w // 2, h // 2 + 2,
                    height=68, align="center",
                    fill=WHITE,
                    first_char_fill=GOLD_LIGHT if is_mb else CRIMSON_LIGHT,
                    outline_color=BLACK, outline_px=3.5,
                    shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
                    max_width=w - 30,
                )
                _save_png(dst_root / rel_a, w, h, rgba)
                written.append(rel_a)

            # 3b. charasel_content_<idx>b^q.png (colored watercolor splat + filigree)
            rel_b = f"chara_common/{sub}/charasel_content_{idx}b^q.png"
            if clean_splat_rgba is not None and (src_root / rel_b).is_file():
                w, h, rgba = _load_png(src_root / rel_b)
                # Resize/crop clean splat if ve is 250x222 vs mb 256x222
                if (w, h) == clean_splat_wh:
                    splat_src = clean_splat_rgba
                else:
                    sw, sh = clean_splat_wh
                    ox = (sw - w) // 2
                    cropped = bytearray(w * h * 4)
                    for yy in range(min(h, sh)):
                        srow = (yy * sw + max(0, ox)) * 4
                        drow = yy * w * 4
                        cropped[drow:drow + w * 4] = clean_splat_rgba[srow:srow + w * 4]
                    splat_src = bytes(cropped)
                splat_rgb = SPLAT_BASE_RGB[idx]
                rgba = _recolor_splat_from_clean(rgba, splat_src, w, h, splat_rgb)
                draw_styled_text(
                    rgba, w, h, title_font, short_name,
                    w // 2, h // 2 + 2,
                    height=68, align="center",
                    fill=BLACK if idx in (1, 6, 10) else WHITE,
                    first_char_fill=GOLD_LIGHT if idx == 7 else (BLACK if idx in (1, 6, 10) else WHITE),
                    outline_color=WHITE if idx in (1, 6, 10) else BLACK,
                    outline_px=3.5,
                    shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
                    max_width=w - 30,
                )
                _save_png(dst_root / rel_b, w, h, rgba)
                written.append(rel_b)

            # 3c. charasel_name_<idx>^q.png (192x528, vertical full name rotated 90° CW)
            rel_n = f"chara_common/{sub}/charasel_name_{idx}^q.png"
            if (src_root / rel_n).is_file():
                w, h, rgba = _load_png(src_root / rel_n)
                # Render horizontally on (h x w) canvas then rotate 90° CW -> (w x h)
                horiz = bytearray(h * w * 4)
                draw_styled_text(
                    horiz, h, w, title_font, full_name,
                    h // 2, w // 2,
                    height=96, align="center",
                    fill=WHITE,
                    first_char_fill=accent,
                    outline_color=BLACK, outline_px=4.5,
                    shadow_color=SHADOW_DARK, shadow_dx=3, shadow_dy=3,
                    max_width=h - 24,
                )
                rw, rh, rotated = _rotate_rgba_90_cw(horiz, h, w)
                _save_png(dst_root / rel_n, rw, rh, rotated)
                written.append(rel_n)

    return written


# ---------------------------------------------------------------------------
# 4. sp_profile
# ---------------------------------------------------------------------------


def localize_sp_profile(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []

    # 4a. MB prof_label_0 & 1 (clean full-width MB gold-initial + white PT-BR, no half-cut English)
    mb_labels = [
        ("prof_label_0^q.png", "Chamada de Título"),
        ("prof_label_1^q.png", "Voz do Sistema"),
    ]
    for fname, label in mb_labels:
        rel = f"sp_profile/mb_sp_profile/{fname}"
        if (src_root / rel).is_file():
            w, h, rgba = _load_png(src_root / rel)
            clear_transparent(rgba, w, h, (0, 0, w, h))
            draw_styled_text(
                rgba, w, h, font, label,
                w // 2, h // 2 + 2,
                height=32, align="center",
                fill=WHITE, first_char_fill=GOLD_LIGHT,
                outline_color=BLACK, outline_px=3.2,
                shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
                max_width=w - 16,
            )
            _save_png(dst_root / rel, w, h, rgba)
            written.append(rel)

    # 4b. VE prof_label_0 & 1 (pure transparent bg)
    ve_labels = [
        ("prof_label_0^q.png", "Chamada de Título"),
        ("prof_label_1^q.png", "Menu Principal"),
    ]
    for fname, label in ve_labels:
        rel = f"sp_profile/ve_sp_profile/{fname}"
        if (src_root / rel).is_file():
            w, h, rgba = _load_png(src_root / rel)
            clear_transparent(rgba, w, h, (0, 0, w, h))
            draw_styled_text(
                rgba, w, h, font, label,
                w // 2, h // 2 + 2,
                height=30, align="center",
                fill=INK_DARK, first_char_fill=CRIMSON,
                outline_color=(255, 255, 255, 235), outline_px=3.5,
                max_width=w - 16,
            )
            _save_png(dst_root / rel, w, h, rgba)
            written.append(rel)

    # 4c. MB prof_00..10^q.png (all 11 share the single mb_sp_profile/prof_00^q.png clean parchment!)
    mb_base_key = "sp_profile/mb_sp_profile/prof_00^q.png"
    mb_ep = _load_erase_patch(erase_patches_dir, ep_manifest, mb_base_key)
    if mb_ep is not None and (src_root / mb_base_key).is_file():
        bw, bh, base_rgba = _load_png(src_root / mb_base_key)
        clean_parchment = apply_erase_patch(base_rgba, bw, bh, mb_ep)
        # Normalize interior parchment alpha to the clean parchment median so higher-alpha '?' pixels leave 0 ghosts
        sample_as = sorted(
            clean_parchment[(y * bw + x) * 4 + 3]
            for y in range(135, 165)
            for x in range(360, 460)
            if clean_parchment[(y * bw + x) * 4 + 3] > 100
        )
        med_a = sample_as[len(sample_as) // 2] if sample_as else 230
        for y in range(66, 784):
            row = y * bw * 4
            for x in range(42, 942):
                i = row + x * 4
                if clean_parchment[i + 3] > med_a:
                    clean_parchment[i + 3] = med_a
        # 8 rows in MB profile card (y=98..755, step ~86px)
        row_ys = [104, 190, 276, 362, 448, 534, 620, 706]
        for idx in range(0, 11):
            rel = f"sp_profile/mb_sp_profile/prof_{idx:02d}^q.png"
            if not (src_root / rel).is_file():
                continue
            rgba = bytearray(clean_parchment)
            vals = PROFILE_DATA[idx]
            for r_i, y in enumerate(row_ys):
                draw_styled_text(
                    rgba, bw, bh, font, MB_PROFILE_LABELS[r_i],
                    76, y,
                    height=26, align="left",
                    fill=MB_PROF_HEADER,
                    outline_color=(244, 238, 224, 220), outline_px=1.5,
                    max_width=280,
                )
                draw_styled_text(
                    rgba, bw, bh, font, vals[r_i],
                    908, y,
                    height=30, align="right",
                    fill=MB_PROF_BODY,
                    max_width=540,
                )
            _save_png(dst_root / rel, bw, bh, rgba)
            written.append(rel)

    # 4d. VE prof_00..06^q.png (all 7 share the single ve_sp_profile/prof_00^q.png clean parchment!)
    ve_base_key = "sp_profile/ve_sp_profile/prof_00^q.png"
    ve_ep = _load_erase_patch(erase_patches_dir, ep_manifest, ve_base_key)
    if ve_ep is not None and (src_root / ve_base_key).is_file():
        bw, bh, base_rgba = _load_png(src_root / ve_base_key)
        clean_parchment = apply_erase_patch(base_rgba, bw, bh, ve_ep)
        # 6 rows in VE profile card (label top-left, value below-right)
        row_ys = [78, 198, 318, 438, 558, 678]
        for idx in range(0, 7):
            rel = f"sp_profile/ve_sp_profile/prof_{idx:02d}^q.png"
            if not (src_root / rel).is_file():
                continue
            rgba = bytearray(clean_parchment)
            vals = PROFILE_DATA[idx]
            for r_i, y in enumerate(row_ys):
                draw_styled_text(
                    rgba, bw, bh, font, VE_PROFILE_LABELS[r_i],
                    58, y,
                    height=28, align="left",
                    fill=PARCHMENT_HEADER,
                    max_width=380,
                )
                if idx == 0:
                    # Match original ve_sp_profile/prof_00^q.png: 16 bold '?' spanning full row width
                    draw_styled_text(
                        rgba, bw, bh, font, "? ? ? ? ? ? ? ? ? ? ? ? ? ? ? ?",
                        545, y + 52,
                        height=44, align="center",
                        fill=PARCHMENT_BODY,
                        outline_color=(245, 240, 232, 220), outline_px=1.5,
                        max_width=760,
                    )
                else:
                    draw_styled_text(
                        rgba, bw, bh, font, vals[r_i],
                        910, y + 48,
                        height=36, align="right",
                        fill=PARCHMENT_BODY,
                        max_width=820,
                    )
            _save_png(dst_root / rel, bw, bh, rgba)
            written.append(rel)

    return written


# ---------------------------------------------------------------------------
# 5. sp_heaven
# ---------------------------------------------------------------------------


def _crop_rgba(rgba: bytearray, w: int, x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, bytearray]:
    cw, ch = x1 - x0, y1 - y0
    out = bytearray(cw * ch * 4)
    for y in range(ch):
        s = ((y0 + y) * w + x0) * 4
        d = y * cw * 4
        out[d:d + cw * 4] = rgba[s:s + cw * 4]
    return cw, ch, out


def _paste_rgba(dst: bytearray, dw: int, dh: int, src: bytearray, sw: int, sh: int, ox: int, oy: int) -> None:
    for y in range(sh):
        dy = oy + y
        if dy < 0 or dy >= dh:
            continue
        for x in range(sw):
            dx = ox + x
            if dx < 0 or dx >= dw:
                continue
            si = (y * sw + x) * 4
            di = (dy * dw + dx) * 4
            dst[di:di + 4] = src[si:si + 4]


def localize_sp_heaven(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    written: list[str] = []

    # 5a. sp_heaven/sp_heaven/0^q.png (1920x72): dark footer bar with D-pad, (A), (B) icons
    rel_bar = "sp_heaven/sp_heaven/0^q.png"
    if (src_root / rel_bar).is_file():
        w, h, rgba = _load_png(src_root / rel_bar)
        # Extract crisp original icons before wiping the text area
        dpad_w, dpad_h, dpad = _crop_rgba(rgba, w, 34, 8, 88, 64)
        btna_w, btna_h, btna = _crop_rgba(rgba, w, 234, 8, 294, 64)
        btnb_w, btnb_h, btnb = _crop_rgba(rgba, w, 433, 8, 493, 64)
        # Clone clean dark bar strip from x=720..1440 onto x=20..740
        for y in range(h):
            s = (y * w + 720) * 4
            d = (y * w + 20) * 4
            rgba[d:d + 720 * 4] = rgba[s:s + 720 * 4]
        # Re-blit icons & PT-BR labels with generous spacing
        _paste_rgba(rgba, w, h, dpad, dpad_w, dpad_h, 34, 8)
        draw_styled_text(
            rgba, w, h, font, "Selecionar",
            96, 36, height=28, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=2.0, max_width=180,
        )
        _paste_rgba(rgba, w, h, btna, btna_w, btna_h, 286, 8)
        draw_styled_text(
            rgba, w, h, font, "Confirmar",
            352, 36, height=28, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=2.0, max_width=180,
        )
        _paste_rgba(rgba, w, h, btnb, btnb_w, btnb_h, 536, 8)
        draw_styled_text(
            rgba, w, h, font, "Voltar",
            602, 36, height=28, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=2.0, max_width=140,
        )
        _save_png(dst_root / rel_bar, w, h, rgba)
        written.append(rel_bar)

    # 5b. sp_heaven/sp_heaven/3^q.png (934x218): tilted dark ribbon — clean plate erase_patch
    rel_ban = "sp_heaven/sp_heaven/3^q.png"
    ban_ep = _load_erase_patch(erase_patches_dir, ep_manifest, rel_ban)
    if ban_ep is not None and (src_root / rel_ban).is_file():
        w, h, rgba = _load_png(src_root / rel_ban)
        rgba = apply_erase_patch(rgba, w, h, ban_ep)
        _draw_rotated_text_box(
            rgba, w, h, font, "Uma cena do cotidiano recuperado",
            cx=482, cy=122, angle_deg=9.0,
            height=28, fill=(246, 238, 220, 255),
            outline_color=BLACK, outline_px=2.5,
            max_width=470,
        )
        _save_png(dst_root / rel_ban, w, h, rgba)
        written.append(rel_ban)

    return written


# ---------------------------------------------------------------------------
# 6. T-0130: titleselect, saveload, charasel_front, sp_heaven_front,
#            sp_profile_front, sp_event
# ---------------------------------------------------------------------------


def localize_titleselect(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Localize 'PRESS A BUTTON' -> 'APERTE UM BOTÃO' on titleselect/1^q.png."""
    written: list[str] = []
    rel = "titleselect/titleselect/1^q.png"
    src = src_root / rel
    if src.is_file():
        w, h, rgba = _load_png(src)
        clear_transparent(rgba, w, h, (0, 0, w, h))
        draw_styled_text(
            rgba, w, h, font, "APERTE UM BOTÃO",
            w // 2, h // 2,
            height=38, align="center",
            fill=WHITE, outline_color=BLACK, outline_px=3.0,
            letter_spacing=4.0,
            max_width=w - 16,
        )
        _save_png(dst_root / rel, w, h, rgba)
        written.append(rel)
    return written


def localize_saveload(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Localize LOAD/SAVE headers ('読み込み' -> 'Carregar', '保存' -> 'Salvar') and NO DATA."""
    written: list[str] = []
    header_specs = [
        ("saveload/mb_saveload/mb_load^q.png", "Carregar", 306, 525),
        ("saveload/mb_saveload/save^q.png", "Salvar", 286, 475),
        ("saveload/ve_saveload/load^q.png", "Carregar", 306, 525),
        ("saveload/ve_saveload/save^q.png", "Salvar", 286, 475),
    ]
    for rel, label, x0, x1 in header_specs:
        src = src_root / rel
        if not src.is_file():
            continue
        w, h, rgba = _load_png(src)
        inpaint_rect(rgba, w, h, (x0, 14, x1, h - 14), mode="vertical")
        draw_styled_text(
            rgba, w, h, font, label,
            x0 + 12, h // 2 + 2,
            height=28, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=2.0,
            max_width=240,
        )
        _save_png(dst_root / rel, w, h, rgba)
        written.append(rel)

    # NO DATA -> SEM DADOS (preserve olive splat in mb_saveload without vertical smear!)
    for rel, fill_col, is_mb in (
        ("saveload/mb_saveload/nodata^q.png", (170, 150, 96, 255), True),
        ("saveload/ve_saveload/ve_nodata^q.png", (166, 36, 42, 255), False),
    ):
        src = src_root / rel
        if not src.is_file():
            continue
        w, h, rgba = _load_png(src)
        if is_mb:
            # Erase only bright gold text pixels (r>88) inside the center band, restoring splat olive or black
            for y in range(40, h - 40):
                row = y * w * 4
                for x in range(16, w - 16):
                    i = row + x * 4
                    if rgba[i] > 88 and rgba[i + 1] > 78:
                        # Check if surrounded by olive splat (y=36 or y=h-36)
                        r_top = rgba[(36 * w + x) * 4]
                        if r_top > 30:
                            rgba[i], rgba[i + 1], rgba[i + 2] = 74, 65, 36
                        else:
                            rgba[i], rgba[i + 1], rgba[i + 2] = 0, 0, 0
        else:
            inpaint_rect(rgba, w, h, (14, 34, w - 14, h - 34), mode="vertical")
        draw_styled_text(
            rgba, w, h, font, "SEM DADOS",
            w // 2, h // 2,
            height=30, align="center",
            fill=fill_col, outline_color=BLACK, outline_px=1.5,
            max_width=w - 24,
        )
        _save_png(dst_root / rel, w, h, rgba)
        written.append(rel)
    return written


def localize_charasel_front(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Localize 'CHARACTER SELECT キャラクターを選んでください。' headers (MB + VE)."""
    written: list[str] = []
    for sub in ("mb_charasel_front", "ve_charasel_front"):
        rel = f"charasel_front/{sub}/charasel_title^q.png"
        src = src_root / rel
        if not src.is_file():
            continue
        w, h, rgba = _load_png(src)
        # Clone clean dark bar from right edge (x=1780..1900) over Japanese text (x=995..1765)
        for y in range(h):
            s = (y * w + 1780) * 4
            for bx in range(995, 1765, 110):
                chunk = min(110, 1765 - bx)
                d = (y * w + bx) * 4
                rgba[d:d + chunk * 4] = rgba[s:s + chunk * 4]
        draw_styled_text(
            rgba, w, h, font, "Escolha um personagem.",
            1006, h // 2 + 2,
            height=28, align="left",
            fill=WHITE, outline_color=BLACK, outline_px=2.0,
            max_width=640,
        )
        _save_png(dst_root / rel, w, h, rgba)
        written.append(rel)
    return written


def localize_sp_heaven_front(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Localize 'Heaven Scenario' subtitle banners (MB + VE) via clean-plate erase patches."""
    written: list[str] = []
    mb_rel = "sp_heaven_front/mb_sp_heaven_front/heaven_title^q.png"
    mb_ep = _load_erase_patch(erase_patches_dir, ep_manifest, mb_rel)
    if mb_ep is not None and (src_root / mb_rel).is_file():
        w, h, rgba = _load_png(src_root / mb_rel)
        rgba = apply_erase_patch(rgba, w, h, mb_ep)
        draw_styled_text(
            rgba, w, h, font, "Aproveite os cenários Heaven",
            630, 188,
            height=28, align="center",
            fill=WHITE, outline_color=BLACK, outline_px=3.0,
            shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
            max_width=450,
        )
        _save_png(dst_root / mb_rel, w, h, rgba)
        written.append(mb_rel)

    ve_rel = "sp_heaven_front/ve_sp_heaven_front/heaven_title^q.png"
    ve_ep = _load_erase_patch(erase_patches_dir, ep_manifest, ve_rel)
    if ve_ep is not None and (src_root / ve_rel).is_file():
        w, h, rgba = _load_png(src_root / ve_rel)
        rgba = apply_erase_patch(rgba, w, h, ve_ep)
        _draw_rotated_text_box(
            rgba, w, h, font, "Aproveite os cenários Heaven",
            cx=562, cy=142, angle_deg=11.0,
            height=28, fill=(108, 28, 42, 255),
            shadow_color=(255, 255, 255, 160), shadow_dx=1, shadow_dy=1,
            max_width=540,
        )
        _save_png(dst_root / ve_rel, w, h, rgba)
        written.append(ve_rel)
    return written


def localize_sp_profile_front(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Localize 'Character Profile' subtitle banners (MB + VE) via clean-plate erase patches."""
    written: list[str] = []
    mb_rel = "sp_profile_front/mb_sp_profile_front/prof_title^q.png"
    mb_ep = _load_erase_patch(erase_patches_dir, ep_manifest, mb_rel)
    if mb_ep is not None and (src_root / mb_rel).is_file():
        w, h, rgba = _load_png(src_root / mb_rel)
        rgba = apply_erase_patch(rgba, w, h, mb_ep)
        draw_styled_text(
            rgba, w, h, font, "Veja os perfis dos personagens",
            644, 184,
            height=28, align="center",
            fill=WHITE, outline_color=BLACK, outline_px=3.0,
            shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
            max_width=430,
        )
        _save_png(dst_root / mb_rel, w, h, rgba)
        written.append(mb_rel)

    ve_rel = "sp_profile_front/ve_sp_profile_front/prof_title^q.png"
    ve_ep = _load_erase_patch(erase_patches_dir, ep_manifest, ve_rel)
    if ve_ep is not None and (src_root / ve_rel).is_file():
        w, h, rgba = _load_png(src_root / ve_rel)
        rgba = apply_erase_patch(rgba, w, h, ve_ep)
        _draw_rotated_text_box(
            rgba, w, h, font, "Veja os perfis dos personagens",
            cx=562, cy=138, angle_deg=11.0,
            height=28, fill=(108, 28, 42, 255),
            shadow_color=(255, 255, 255, 160), shadow_dx=1, shadow_dy=1,
            max_width=520,
        )
        _save_png(dst_root / ve_rel, w, h, rgba)
        written.append(ve_rel)
    return written


# Event Graphic character tab mapping (filename prefix -> (label, accent_rgb, ve_tint_rgb))
SP_EVENT_TABS: list[tuple[str, str, RGBA, tuple[int, int, int]]] = [
    ("01_aya", "Ayato", (226, 48, 52, 255), (192, 18, 22)),
    ("02_kan", "Kanato", (176, 86, 228, 255), (118, 22, 148)),
    ("03_lai", "Laito", (102, 206, 86, 255), (34, 132, 24)),
    ("04_shu", "Shu", (245, 220, 70, 255), (222, 200, 32)),
    ("05_rei", "Reiji", (100, 128, 232, 255), (34, 46, 148)),
    ("06_sub", "Subaru", (210, 210, 218, 255), (144, 140, 142)),
    ("07_ruk", "Ruki", (184, 184, 198, 255), (132, 132, 142)),
    ("08_kou", "Kou", (242, 110, 184, 255), (218, 42, 138)),
    ("09_yum", "Yuma", (242, 154, 62, 255), (224, 118, 24)),
    ("10_azu", "Azusa", (92, 218, 228, 255), (48, 192, 212)),
    ("99_other", "Outros", (232, 136, 178, 255), (214, 118, 162)),
]


def _tint_ribbon_from_cream(
    cream_rgba: bytearray, w: int, h: int, tint_rgb: tuple[int, int, int]
) -> bytearray:
    """Multiply-tint a clean cream ribbon to match VE selected character tab colors."""
    out = bytearray(cream_rgba)
    tr, tg, tb = tint_rgb
    for i in range(0, len(out), 4):
        if out[i + 3] < 10:
            continue
        r, g, b = out[i], out[i + 1], out[i + 2]
        # Preserve dark black outline pixels
        if r < 45 and g < 45 and b < 45:
            continue
        out[i] = min(255, int(round(r * tr / 240.0)))
        out[i + 1] = min(255, int(round(g * tg / 240.0)))
        out[i + 2] = min(255, int(round(b * tb / 240.0)))
    return out


def localize_sp_event(
    src_root: Path,
    dst_root: Path,
    font: GlyphFont,
    card_font: GlyphFont | None = None,
    erase_patches_dir: Path | None = None,
    ep_manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Localize Event Graphic title banners, control bars (0/45/46), and character tabs."""
    written: list[str] = []
    title_font = card_font or font

    # 1. Title banners (MB + VE) via clean-plate erase patches
    mb_title = "sp_event/mb_sp_event/title^q.png"
    mb_ep = _load_erase_patch(erase_patches_dir, ep_manifest, mb_title)
    if mb_ep is not None and (src_root / mb_title).is_file():
        w, h, rgba = _load_png(src_root / mb_title)
        rgba = apply_erase_patch(rgba, w, h, mb_ep)
        draw_styled_text(
            rgba, w, h, font, "Veja as lembranças com eles",
            560, 166,
            height=28, align="center",
            fill=WHITE, outline_color=BLACK, outline_px=3.0,
            shadow_color=SHADOW_DARK, shadow_dx=2, shadow_dy=2,
            max_width=420,
        )
        _save_png(dst_root / mb_title, w, h, rgba)
        written.append(mb_title)

    ve_title = "sp_event/ve_sp_event/title^q.png"
    ve_ep = _load_erase_patch(erase_patches_dir, ep_manifest, ve_title)
    if ve_ep is not None and (src_root / ve_title).is_file():
        w, h, rgba = _load_png(src_root / ve_title)
        rgba = apply_erase_patch(rgba, w, h, ve_ep)
        _draw_rotated_text_box(
            rgba, w, h, font, "Veja as lembranças com eles",
            cx=550, cy=132, angle_deg=11.0,
            height=28, fill=(108, 28, 42, 255),
            shadow_color=(255, 255, 255, 160), shadow_dx=1, shadow_dy=1,
            max_width=520,
        )
        _save_png(dst_root / ve_title, w, h, rgba)
        written.append(ve_title)

    # 2. Footer bar 0^q.png (MB + VE): Selecionar / Confirmar / Voltar
    for sub in ("mb_sp_event", "ve_sp_event"):
        rel_bar = f"sp_event/{sub}/0^q.png"
        if (src_root / rel_bar).is_file():
            w, h, rgba = _load_png(src_root / rel_bar)
            dpad_w, dpad_h, dpad = _crop_rgba(rgba, w, 34, 8, 88, 64)
            btna_w, btna_h, btna = _crop_rgba(rgba, w, 234, 8, 294, 64)
            btnb_w, btnb_h, btnb = _crop_rgba(rgba, w, 433, 8, 493, 64)
            for y in range(h):
                s = (y * w + 720) * 4
                d = (y * w + 20) * 4
                rgba[d:d + 720 * 4] = rgba[s:s + 720 * 4]
            _paste_rgba(rgba, w, h, dpad, dpad_w, dpad_h, 34, 8)
            draw_styled_text(
                rgba, w, h, font, "Selecionar",
                96, 36, height=28, align="left",
                fill=WHITE, outline_color=BLACK, outline_px=2.0, max_width=180,
            )
            _paste_rgba(rgba, w, h, btna, btna_w, btna_h, 286, 8)
            draw_styled_text(
                rgba, w, h, font, "Confirmar",
                352, 36, height=28, align="left",
                fill=WHITE, outline_color=BLACK, outline_px=2.0, max_width=180,
            )
            _paste_rgba(rgba, w, h, btnb, btnb_w, btnb_h, 536, 8)
            draw_styled_text(
                rgba, w, h, font, "Voltar",
                602, 36, height=28, align="left",
                fill=WHITE, outline_color=BLACK, outline_px=2.0, max_width=140,
            )
            _save_png(dst_root / rel_bar, w, h, rgba)
            written.append(rel_bar)

        # 3. CG Viewer control bars 45^q.png & 46^q.png (1920x72) — fill with uniform dark translucent bar
        for fname, text_line in (
            ("45^q.png", "(A) Variação   (B) Voltar   (Y) Controles   [L/R] Página   Direcional: Mover   Analógico: Zoom"),
            ("46^q.png", "(B) Voltar   (Y) Controles   [L/R] Página   Direcional: Mover   Analógico: Zoom"),
        ):
            rel_ctl = f"sp_event/{sub}/{fname}"
            if (src_root / rel_ctl).is_file():
                w, h, rgba = _load_png(src_root / rel_ctl)
                # Fill entire bar with clean dark translucent row sampled from x=0 (top/bottom edges preserved)
                for y in range(h):
                    px = bytes(rgba[(y * w + 2) * 4 : (y * w + 3) * 4])
                    rgba[y * w * 4 : (y + 1) * w * 4] = px * w
                draw_styled_text(
                    rgba, w, h, font, text_line,
                    48, 36, height=28, align="left",
                    fill=WHITE, outline_color=BLACK, outline_px=2.0,
                    max_width=w - 96,
                )
                _save_png(dst_root / rel_ctl, w, h, rgba)
                written.append(rel_ctl)

    # 4. VE character ribbon tabs (all 14 powered by single ve_sp_event/01_aya^q.png clean plate!)
    ve_rib_key = "sp_event/ve_sp_event/01_aya^q.png"
    ve_rib_ep = _load_erase_patch(erase_patches_dir, ep_manifest, ve_rib_key)
    if ve_rib_ep is not None and (src_root / ve_rib_key).is_file():
        rw, rh, base_rib = _load_png(src_root / ve_rib_key)
        clean_cream = apply_erase_patch(base_rib, rw, rh, ve_rib_ep)
        for prefix, label, _accent, tint_rgb in SP_EVENT_TABS:
            for selected in (False, True):
                suf = "_sel" if selected else ""
                rel = f"sp_event/ve_sp_event/{prefix}{suf}^q.png"
                if not (src_root / rel).is_file():
                    continue
                rgba = _tint_ribbon_from_cream(clean_cream, rw, rh, tint_rgb) if selected else bytearray(clean_cream)
                is_light_tint = prefix in ("04_shu", "06_sub", "99_other")
                fill = BLACK if (not selected or is_light_tint) else WHITE
                outline = WHITE if (selected and is_light_tint) else (BLACK if selected else None)
                draw_styled_text(
                    rgba, rw, rh, title_font, label,
                    rw // 2, rh // 2,
                    height=44, align="center",
                    fill=fill,
                    outline_color=outline, outline_px=2.5 if outline else 0.0,
                    max_width=rw - 74,
                )
                _save_png(dst_root / rel, rw, rh, rgba)
                written.append(rel)

    # 5. MB character ribbon tabs (unselected white + selected black)
    mb_white_key = "sp_event/mb_sp_event/01_aya^q.png"
    mb_black_key = "sp_event/mb_sp_event/01_aya_sel^q.png"
    mb_white_ep = _load_erase_patch(erase_patches_dir, ep_manifest, mb_white_key)
    mb_black_ep = _load_erase_patch(erase_patches_dir, ep_manifest, mb_black_key)
    clean_white: bytearray | None = None
    clean_black: bytearray | None = None
    if mb_white_ep is not None and (src_root / mb_white_key).is_file():
        w0, h0, b0 = _load_png(src_root / mb_white_key)
        clean_white = apply_erase_patch(b0, w0, h0, mb_white_ep)
    if mb_black_ep is not None and (src_root / mb_black_key).is_file():
        w1, h1, b1 = _load_png(src_root / mb_black_key)
        clean_black = apply_erase_patch(b1, w1, h1, mb_black_ep)

    for prefix, label, accent, _tint in SP_EVENT_TABS:
        if prefix == "99_other":
            continue  # MB uses 99_all ('ALL'), already English!
        for selected in (False, True):
            suf = "_sel" if selected else ""
            rel = f"sp_event/mb_sp_event/{prefix}{suf}^q.png"
            base_plate = clean_black if selected else clean_white
            if base_plate is None or not (src_root / rel).is_file():
                continue
            w, h, _ = _load_png(src_root / rel)
            rgba = bytearray(base_plate)
            draw_styled_text(
                rgba, w, h, title_font, label,
                w // 2, h // 2,
                height=46, align="center",
                fill=WHITE if selected else INK_DARK,
                first_char_fill=accent,
                outline_color=BLACK if selected else (255, 255, 255, 220),
                outline_px=3.0 if selected else 2.0,
                max_width=w - 68,
            )
            _save_png(dst_root / rel, w, h, rgba)
            written.append(rel)

    return written
