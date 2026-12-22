"""Alpha-aligned compositor for Nano Banana edited textures.

Takes an AI-edited PNG (e.g. from Nano Banana, which may have a different aspect
ratio or higher resolution) and composites ONLY the specified text/label region
back onto the exact original RGBA texture from the game dump, preserving:
  - exact original pixel dimensions (W x H),
  - 100% of the original alpha channel, and
  - 100% of untouched artwork pixels outside the feathered edit mask.

Also supports deriving desaturated/inactive states (such as even-numbered
``opt_voice`` character cards) from an active composited card by matching the
original inactive card's luminance/tint curve.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Iterable

from tools.textures.png_io import decode_png_rgba, encode_png_rgba

Rect = tuple[int, int, int, int]


@dataclass(frozen=True)
class ErasePatch:
    """Cropped absolute-RGBA erase patch derived from original vs. clean plate."""

    x: int
    y: int
    width: int
    height: int
    rgba: bytes
    changed_pixels: int
    opaque_pixels: int

    @property
    def coverage_pct(self) -> float:
        return (self.changed_pixels / self.opaque_pixels * 100.0) if self.opaque_pixels else 0.0


def alpha_bbox(rgba: bytes | bytearray, w: int, h: int, threshold: int = 20) -> Rect:
    """Return tight bounding box ``(min_x, min_y, max_x, max_y)`` of pixels with alpha > threshold."""
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(h):
        row = y * w * 4
        for x in range(w):
            if rgba[row + x * 4 + 3] > threshold:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    if max_x < min_x:
        return (0, 0, w - 1, h - 1)
    return (min_x, min_y, max_x, max_y)


def content_bbox(rgba: bytes | bytearray, w: int, h: int, threshold: int = 20) -> Rect:
    """Detect tight artwork bbox using alpha if transparent margins exist, else border-color diff."""
    # Check whether any corner pixel is transparent
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    if any(rgba[(cy * w + cx) * 4 + 3] <= threshold for cx, cy in corners):
        return alpha_bbox(rgba, w, h, threshold=threshold)

    # Opaque image with solid padding: sample corner background color
    bi = (corners[3][1] * w + corners[3][0]) * 4
    br, bg, bb = rgba[bi], rgba[bi + 1], rgba[bi + 2]
    col_cnt = [0] * w
    row_cnt = [0] * h
    for y in range(h):
        row = y * w * 4
        for x in range(w):
            i = row + x * 4
            if abs(rgba[i] - br) > 12 or abs(rgba[i + 1] - bg) > 12 or abs(rgba[i + 2] - bb) > 12:
                col_cnt[x] += 1
                row_cnt[y] += 1
    min_c = max(4, min(25, h // 40))
    min_r = max(4, min(25, w // 40))
    xs = [x for x, c in enumerate(col_cnt) if c >= min_c]
    ys = [y for y, c in enumerate(row_cnt) if c >= min_r]
    if not xs or not ys:
        return (0, 0, w - 1, h - 1)
    return (xs[0], ys[0], xs[-1], ys[-1])


def _sample_bilinear_rgb(rgba: bytes | bytearray, w: int, h: int, fx: float, fy: float) -> tuple[float, float, float]:
    fx = max(0.0, min(float(w - 1), fx))
    fy = max(0.0, min(float(h - 1), fy))
    x0 = min(w - 2, int(fx)) if w > 1 else 0
    y0 = min(h - 2, int(fy)) if h > 1 else 0
    x1 = min(w - 1, x0 + 1)
    y1 = min(h - 1, y0 + 1)
    dx = fx - x0
    dy = fy - y0
    i00 = (y0 * w + x0) * 4
    i10 = (y0 * w + x1) * 4
    i01 = (y1 * w + x0) * 4
    i11 = (y1 * w + x1) * 4
    r = (
        rgba[i00] * (1 - dx) * (1 - dy)
        + rgba[i10] * dx * (1 - dy)
        + rgba[i01] * (1 - dx) * dy
        + rgba[i11] * dx * dy
    )
    g = (
        rgba[i00 + 1] * (1 - dx) * (1 - dy)
        + rgba[i10 + 1] * dx * (1 - dy)
        + rgba[i01 + 1] * (1 - dx) * dy
        + rgba[i11 + 1] * dx * dy
    )
    b = (
        rgba[i00 + 2] * (1 - dx) * (1 - dy)
        + rgba[i10 + 2] * dx * (1 - dy)
        + rgba[i01 + 2] * (1 - dx) * dy
        + rgba[i11 + 2] * dx * dy
    )
    return (r, g, b)


def composite_nb_region(
    orig_rgba: bytes | bytearray,
    ow: int,
    oh: int,
    nb_rgba: bytes | bytearray,
    nw: int,
    nh: int,
    regions: Iterable[Rect],
    *,
    feather: int = 10,
    preserve_alpha: bool = True,
) -> bytearray:
    """Composite one or more feathered regions from ``nb_rgba`` onto ``orig_rgba``.

    Aligns ``nb_rgba`` to ``orig_rgba`` using their tight content bounding boxes.
    """
    omin_x, omin_y, omax_x, omax_y = content_bbox(orig_rgba, ow, oh)
    nmin_x, nmin_y, nmax_x, nmax_y = content_bbox(nb_rgba, nw, nh)
    obw = max(1, omax_x - omin_x)
    obh = max(1, omax_y - omin_y)
    nbw = max(1, nmax_x - nmin_x)
    nbh = max(1, nmax_y - nmin_y)

    out = bytearray(orig_rgba)
    f = max(1, feather)

    for rx0, ry0, rx1, ry1 in regions:
        x0 = max(0, rx0)
        y0 = max(0, ry0)
        x1 = min(ow, rx1)
        y1 = min(oh, ry1)
        for y in range(y0, y1):
            # Feather on interior edges; don't feather edges flush with image border
            wy_t = 1.0 if y0 == 0 else min(1.0, (y - y0) / f)
            wy_b = 1.0 if y1 == oh else min(1.0, (y1 - 1 - y) / f)
            wy = min(wy_t, wy_b)
            for x in range(x0, x1):
                idx = (y * ow + x) * 4
                oa = orig_rgba[idx + 3]
                if preserve_alpha and oa == 0:
                    continue
                wx_l = 1.0 if x0 == 0 else min(1.0, (x - x0) / f)
                wx_r = 1.0 if x1 == ow else min(1.0, (x1 - 1 - x) / f)
                w = min(wx_l, wx_r, wy)
                fx = nmin_x + (x - omin_x) * nbw / obw
                fy = nmin_y + (y - omin_y) * nbh / obh
                nr, ng, nb_c = _sample_bilinear_rgb(nb_rgba, nw, nh, fx, fy)
                out[idx] = max(0, min(255, int(round(orig_rgba[idx] * (1 - w) + nr * w))))
                out[idx + 1] = max(0, min(255, int(round(orig_rgba[idx + 1] * (1 - w) + ng * w))))
                out[idx + 2] = max(0, min(255, int(round(orig_rgba[idx + 2] * (1 - w) + nb_c * w))))
                out[idx + 3] = oa
    return out


def derive_inactive_card(
    orig_inactive_rgba: bytes | bytearray,
    active_composited_rgba: bytes | bytearray,
    orig_active_rgba: bytes | bytearray,
    w: int,
    h: int,
    regions: Iterable[Rect],
    *,
    feather: int = 10,
) -> bytearray:
    """Derive an inactive/desaturated card from a composited active card.

    Measures the per-channel sepia/desaturation tint from the untouched areas
    of ``orig_inactive_rgba`` vs ``orig_active_rgba`` and applies that exact
    luminance + tint mapping inside ``regions`` so the inactive card matches
    the game's native styling seamlessly.
    """
    # Estimate global RGB tint of inactive card relative to luminance of active card
    sum_l = 0.0
    sum_r = sum_g = sum_b = 0.0
    count = 0
    for y in range(0, h, 4):
        for x in range(0, w // 2, 4):
            i = (y * w + x) * 4
            if orig_inactive_rgba[i + 3] > 200 and orig_active_rgba[i + 3] > 200:
                lum = 0.299 * orig_active_rgba[i] + 0.587 * orig_active_rgba[i + 1] + 0.114 * orig_active_rgba[i + 2]
                if 30.0 < lum < 235.0:
                    sum_l += lum
                    sum_r += orig_inactive_rgba[i]
                    sum_g += orig_inactive_rgba[i + 1]
                    sum_b += orig_inactive_rgba[i + 2]
                    count += 1
    if count > 20 and sum_l > 0:
        kr = min(1.15, max(0.70, sum_r / sum_l))
        kg = min(1.15, max(0.70, sum_g / sum_l))
        kb = min(1.15, max(0.70, sum_b / sum_l))
    else:
        kr, kg, kb = 1.0, 0.96, 0.98

    out = bytearray(orig_inactive_rgba)
    f = max(1, feather)
    for rx0, ry0, rx1, ry1 in regions:
        x0 = max(0, rx0)
        y0 = max(0, ry0)
        x1 = min(w, rx1)
        y1 = min(h, ry1)
        for y in range(y0, y1):
            wy_t = 1.0 if y0 == 0 else min(1.0, (y - y0) / f)
            wy_b = 1.0 if y1 == h else min(1.0, (y1 - 1 - y) / f)
            wy = min(wy_t, wy_b)
            for x in range(x0, x1):
                i = (y * w + x) * 4
                oa = orig_inactive_rgba[i + 3]
                if oa == 0:
                    continue
                wx_l = 1.0 if x0 == 0 else min(1.0, (x - x0) / f)
                wx_r = 1.0 if x1 == w else min(1.0, (x1 - 1 - x) / f)
                wt = min(wx_l, wx_r, wy)
                ar, ag, ab = active_composited_rgba[i], active_composited_rgba[i + 1], active_composited_rgba[i + 2]
                lum = 0.299 * ar + 0.587 * ag + 0.114 * ab
                # Desaturate 88% toward the measured sepia/purple-gray tint
                dr = lum * kr * 0.88 + ar * 0.12
                dg = lum * kg * 0.88 + ag * 0.12
                db = lum * kb * 0.88 + ab * 0.12
                out[i] = max(0, min(255, int(round(orig_inactive_rgba[i] * (1 - wt) + dr * wt))))
                out[i + 1] = max(0, min(255, int(round(orig_inactive_rgba[i + 1] * (1 - wt) + dg * wt))))
                out[i + 2] = max(0, min(255, int(round(orig_inactive_rgba[i + 2] * (1 - wt) + db * wt))))
                out[i + 3] = oa
    return out


def composite_file(
    orig_path: Path,
    nb_path: Path,
    out_path: Path,
    regions: Iterable[Rect],
    *,
    feather: int = 10,
) -> None:
    """Composite ``nb_path`` onto ``orig_path`` inside ``regions`` and save ``out_path``."""
    ow, oh, orig_rgba = decode_png_rgba(orig_path.read_bytes())
    nw, nh, nb_rgba = decode_png_rgba(nb_path.read_bytes())
    comp = composite_nb_region(orig_rgba, ow, oh, nb_rgba, nw, nh, regions, feather=feather)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(encode_png_rgba(ow, oh, bytes(comp)))


# ---------------------------------------------------------------------------
# Layer 1: Perceptual CIELAB ΔE erase-patch extraction & application (M4.5/M4.6)
# ---------------------------------------------------------------------------


def _srgb_to_lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """Convert sRGB (0..255) to CIE L*a*b* (D65)."""
    def _lin(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    rl, gl, bl = _lin(r), _lin(g), _lin(b)
    x = (0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl) / 0.95047
    y = (0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl) / 1.00000
    z = (0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def _delta_e(r1: int, g1: int, b1: int, r2: int, g2: int, b2: int) -> float:
    l1, a1, b1_ = _srgb_to_lab(r1, g1, b1)
    l2, a2, b2_ = _srgb_to_lab(r2, g2, b2)
    dl = l1 - l2
    da = a1 - a2
    db = b1_ - b2_
    return math.sqrt(dl * dl + da * da + db * db)


def _morph_erode(mask: bytearray, w: int, h: int, radius: int = 1) -> bytearray:
    out = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            if not mask[y * w + x]:
                continue
            ok = True
            for dy in range(-radius, radius + 1):
                ny = y + dy
                if ny < 0 or ny >= h:
                    ok = False
                    break
                row = ny * w
                for dx in range(-radius, radius + 1):
                    nx = x + dx
                    if nx < 0 or nx >= w or not mask[row + nx]:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                out[y * w + x] = 1
    return out


def _morph_dilate(mask: bytearray, w: int, h: int, radius: int = 1) -> bytearray:
    out = bytearray(w * h)
    r2 = radius * radius
    for y in range(h):
        row = y * w
        for x in range(w):
            if not mask[row + x]:
                continue
            for dy in range(-radius, radius + 1):
                ny = y + dy
                if 0 <= ny < h:
                    nrow = ny * w
                    for dx in range(-radius, radius + 1):
                        nx = x + dx
                        if 0 <= nx < w and dx * dx + dy * dy <= r2:
                            out[nrow + nx] = 1
    return out


def _fill_holes(mask: bytearray, w: int, h: int) -> bytearray:
    """Fill interior 0-holes not connected to the border of the mask."""
    ext = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            idx = y * w + x
            if not mask[idx] and not ext[idx]:
                ext[idx] = 1
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            idx = y * w + x
            if not mask[idx] and not ext[idx]:
                ext[idx] = 1
                q.append((x, y))
    while q:
        cx, cy = q.popleft()
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                ni = ny * w + nx
                if not mask[ni] and not ext[ni]:
                    ext[ni] = 1
                    q.append((nx, ny))
    out = bytearray(w * h)
    for i in range(w * h):
        out[i] = 0 if ext[i] else 1
    return out


def _remove_small_components(mask: bytearray, w: int, h: int, min_px: int = 16) -> bytearray:
    vis = bytearray(w * h)
    out = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            idx = y * w + x
            if vis[idx] or not mask[idx]:
                continue
            q = deque([(x, y)])
            vis[idx] = 1
            comp: list[int] = []
            while q:
                cx, cy = q.popleft()
                comp.append(cy * w + cx)
                for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                    if 0 <= nx < w and 0 <= ny < h:
                        ni = ny * w + nx
                        if not vis[ni] and mask[ni]:
                            vis[ni] = 1
                            q.append((nx, ny))
            if len(comp) >= min_px:
                for ci in comp:
                    out[ci] = 1
    return out


def _gaussian_blur_mask(mask: bytearray, w: int, h: int, sigma: float = 1.5) -> list[float]:
    if sigma <= 0.0:
        return [float(v) for v in mask]
    r = max(1, int(math.ceil(sigma * 2.5)))
    kern = [math.exp(-(d * d) / (2.0 * sigma * sigma)) for d in range(-r, r + 1)]
    ksum = sum(kern)
    kern = [v / ksum for v in kern]

    tmp = [0.0] * (w * h)
    for y in range(h):
        row = y * w
        for x in range(w):
            acc = 0.0
            for d, kv in enumerate(kern, -r):
                sx = max(0, min(w - 1, x + d))
                acc += mask[row + sx] * kv
            tmp[row + x] = acc

    out = [0.0] * (w * h)
    for y in range(h):
        row = y * w
        for x in range(w):
            acc = 0.0
            for d, kv in enumerate(kern, -r):
                sy = max(0, min(h - 1, y + d))
                acc += tmp[sy * w + x] * kv
            out[row + x] = acc
    return out


def extract_erase_patch(
    orig_rgba: bytes | bytearray,
    ow: int,
    oh: int,
    clean_rgba: bytes | bytearray,
    cw: int,
    ch: int,
    band: Rect,
    *,
    delta_e_threshold: float = 12.0,
    min_component_px: int = 16,
    dilate_px: int = 2,
    feather_sigma: float = 1.5,
) -> ErasePatch:
    """Derive a minimal cropped absolute-RGBA ``ErasePatch`` from ``orig`` vs. ``clean_plate``.

    Strictly restricts changes to ``band`` and ``orig.alpha > 0``:
      1. Align ``clean_plate`` to ``orig`` via tight content bounding boxes.
      2. Compute CIELAB ΔE inside ``band`` and threshold at ``delta_e_threshold``.
      3. Morphological cleanup: opening(1) -> closing(2) -> fill_holes ->
         remove_small_components -> dilate(dilate_px) -> gaussian feather * band.
      4. Crop to tight non-zero mask bbox; zero RGB wherever mask alpha == 0.
    """
    omin_x, omin_y, omax_x, omax_y = content_bbox(orig_rgba, ow, oh)
    cmin_x, cmin_y, cmax_x, cmax_y = content_bbox(clean_rgba, cw, ch)
    obw = max(1, omax_x - omin_x)
    obh = max(1, omax_y - omin_y)
    cbw = max(1, cmax_x - cmin_x)
    cbh = max(1, cmax_y - cmin_y)

    bx0 = max(0, band[0])
    by0 = max(0, band[1])
    bx1 = min(ow, band[2])
    by1 = min(oh, band[3])
    bw = max(1, bx1 - bx0)
    bh = max(1, by1 - by0)

    # Sample aligned clean-plate RGB inside band and build raw ΔE mask
    band_rgb = bytearray(bw * bh * 3)
    raw_mask = bytearray(bw * bh)
    for ly in range(bh):
        y = by0 + ly
        fy = cmin_y + (y - omin_y) * cbh / obh
        for lx in range(bw):
            x = bx0 + lx
            oi = (y * ow + x) * 4
            oa = orig_rgba[oi + 3]
            fx = cmin_x + (x - omin_x) * cbw / obw
            cr, cg, cb = _sample_bilinear_rgb(clean_rgba, cw, ch, fx, fy)
            ri, gi, bi = (
                max(0, min(255, int(round(cr)))),
                max(0, min(255, int(round(cg)))),
                max(0, min(255, int(round(cb)))),
            )
            p3 = (ly * bw + lx) * 3
            band_rgb[p3] = ri
            band_rgb[p3 + 1] = gi
            band_rgb[p3 + 2] = bi
            if oa > 0 and _delta_e(orig_rgba[oi], orig_rgba[oi + 1], orig_rgba[oi + 2], ri, gi, bi) > delta_e_threshold:
                raw_mask[ly * bw + lx] = 1

    # Morphological cleanup: opening -> closing -> fill_holes -> remove_small -> dilate -> feather
    m = _morph_dilate(_morph_erode(raw_mask, bw, bh, radius=1), bw, bh, radius=1)
    m = _morph_erode(_morph_dilate(m, bw, bh, radius=2), bw, bh, radius=2)
    m = _fill_holes(m, bw, bh)
    if min_component_px > 1:
        m = _remove_small_components(m, bw, bh, min_px=min_component_px)
    if dilate_px > 0:
        m = _morph_dilate(m, bw, bh, radius=dilate_px)
    soft = _gaussian_blur_mask(m, bw, bh, sigma=feather_sigma)

    # Restrict strictly to orig.alpha > 0 and find tight non-zero bbox
    alpha_u8 = bytearray(bw * bh)
    min_lx, min_ly, max_lx, max_ly = bw, bh, -1, -1
    changed = 0
    for ly in range(bh):
        y = by0 + ly
        for lx in range(bw):
            x = bx0 + lx
            if orig_rgba[(y * ow + x) * 4 + 3] == 0:
                continue
            a = max(0, min(255, int(round(soft[ly * bw + lx] * 255.0))))
            if a > 0:
                alpha_u8[ly * bw + lx] = a
                changed += 1
                if lx < min_lx:
                    min_lx = lx
                if ly < min_ly:
                    min_ly = ly
                if lx > max_lx:
                    max_lx = lx
                if ly > max_ly:
                    max_ly = ly

    opaque_total = sum(1 for i in range(3, ow * oh * 4, 4) if orig_rgba[i] > 0)
    if max_lx < min_lx:
        return ErasePatch(x=bx0, y=by0, width=1, height=1, rgba=b"\x00\x00\x00\x00", changed_pixels=0, opaque_pixels=opaque_total)

    pw = max_lx - min_lx + 1
    ph = max_ly - min_ly + 1
    patch = bytearray(pw * ph * 4)
    for py in range(ph):
        ly = min_ly + py
        for px in range(pw):
            lx = min_lx + px
            a = alpha_u8[ly * bw + lx]
            if a == 0:
                continue
            p3 = (ly * bw + lx) * 3
            di = (py * pw + px) * 4
            patch[di] = band_rgb[p3]
            patch[di + 1] = band_rgb[p3 + 1]
            patch[di + 2] = band_rgb[p3 + 2]
            patch[di + 3] = a

    return ErasePatch(
        x=bx0 + min_lx,
        y=by0 + min_ly,
        width=pw,
        height=ph,
        rgba=bytes(patch),
        changed_pixels=changed,
        opaque_pixels=opaque_total,
    )


def apply_erase_patch(
    orig_rgba: bytes | bytearray,
    ow: int,
    oh: int,
    patch: ErasePatch,
) -> bytearray:
    """Apply an absolute-RGBA ``ErasePatch`` onto ``orig_rgba``, preserving original alpha."""
    out = bytearray(orig_rgba)
    for py in range(patch.height):
        dy = patch.y + py
        if dy < 0 or dy >= oh:
            continue
        for px in range(patch.width):
            dx = patch.x + px
            if dx < 0 or dx >= ow:
                continue
            pi = (py * patch.width + px) * 4
            pa = patch.rgba[pi + 3]
            if pa == 0:
                continue
            di = (dy * ow + dx) * 4
            oa = orig_rgba[di + 3]
            if oa == 0:
                continue
            w = pa / 255.0
            out[di] = max(0, min(255, int(round(orig_rgba[di] * (1.0 - w) + patch.rgba[pi] * w))))
            out[di + 1] = max(0, min(255, int(round(orig_rgba[di + 1] * (1.0 - w) + patch.rgba[pi + 1] * w))))
            out[di + 2] = max(0, min(255, int(round(orig_rgba[di + 2] * (1.0 - w) + patch.rgba[pi + 2] * w))))
            out[di + 3] = oa
    return out
