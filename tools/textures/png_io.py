"""Pure-Python RGBA8 PNG encoder and decoder (stdlib only: struct + zlib).

Supports reading 8-bit non-interlaced PNGs of color types 0 (Gray), 2 (RGB),
3 (Indexed/Palette with optional tRNS), 4 (Gray+Alpha), and 6 (RGBA), with all
five PNG scanline filters (None, Sub, Up, Average, Paeth).
Writes standard 8-bit RGBA PNGs (color type 6).
"""
from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _make_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type)
    crc = zlib.crc32(data, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_png_rgba(width: int, height: int, rgba: bytes | bytearray, compress_level: int = 6) -> bytes:
    """Encode a top-down RGBA8 buffer (`width * height * 4` bytes) to a PNG file."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid PNG dimensions: {width}x{height}")
    stride = width * 4
    expected = stride * height
    if len(rgba) != expected:
        raise ValueError(f"RGBA buffer length mismatch: got {len(rgba)}, expected {expected}")

    # Filter 0 (None) is fast and compresses well with zlib for UI textures
    raw = bytearray((stride + 1) * height)
    mv = memoryview(rgba)
    dst = 0
    src = 0
    for _ in range(height):
        raw[dst] = 0
        raw[dst + 1 : dst + 1 + stride] = mv[src : src + stride]
        dst += stride + 1
        src += stride

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=compress_level)
    return (
        PNG_SIGNATURE
        + _make_chunk(b"IHDR", ihdr)
        + _make_chunk(b"IDAT", idat)
        + _make_chunk(b"IEND", b"")
    )


def decode_png_rgba(data: bytes) -> tuple[int, int, bytes]:
    """Decode a PNG byte buffer into `(width, height, rgba_bytes)`."""
    if len(data) < 33 or data[:8] != PNG_SIGNATURE:
        raise ValueError("Not a valid PNG file")

    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    idat_parts: list[bytes] = []
    palette: bytes = b""
    trns: bytes = b""

    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, comp, flt, interlace = struct.unpack(">IIBBBBB", chunk)
            if comp != 0 or flt != 0:
                raise ValueError(f"Unsupported PNG compression/filter method: {comp}/{flt}")
            if interlace != 0:
                raise ValueError("Interlaced PNGs are not supported")
            if bit_depth != 8:
                raise ValueError(f"Unsupported PNG bit depth: {bit_depth} (expected 8)")
        elif ctype == b"PLTE":
            palette = chunk
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat_parts.append(chunk)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0:
        raise ValueError("Missing or invalid PNG IHDR chunk")

    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in bpp_map:
        raise ValueError(f"Unsupported PNG color type: {color_type}")
    bpp = bpp_map[color_type]
    stride = width * bpp

    decompressed = zlib.decompress(b"".join(idat_parts))
    expected_raw = (stride + 1) * height
    if len(decompressed) < expected_raw:
        raise ValueError(f"Truncated PNG IDAT stream: {len(decompressed)} < {expected_raw}")

    recon = bytearray(stride * height)
    prev_row = bytearray(stride)
    src = 0
    for y in range(height):
        ftype = decompressed[src]
        src += 1
        row_in = decompressed[src : src + stride]
        src += stride
        row = bytearray(stride)
        if ftype == 0:
            row[:] = row_in
        elif ftype == 1:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                row[i] = (row_in[i] + a) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row_in[i] + prev_row[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                row[i] = (row_in[i] + ((a + b) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                c = prev_row[i - bpp] if i >= bpp else 0
                row[i] = (row_in[i] + _paeth_predictor(a, b, c)) & 0xFF
        else:
            raise ValueError(f"Unknown PNG filter type: {ftype}")
        recon[y * stride : (y + 1) * stride] = row
        prev_row = row

    if color_type == 6:
        return width, height, bytes(recon)

    out = bytearray(width * height * 4)
    if color_type == 2:
        # RGB -> RGBA
        trns_rgb = struct.unpack(">HHH", trns[:6]) if len(trns) >= 6 else None
        for i in range(width * height):
            r, g, b = recon[i * 3], recon[i * 3 + 1], recon[i * 3 + 2]
            a = 0 if (trns_rgb is not None and (r, g, b) == trns_rgb) else 255
            j = i * 4
            out[j] = r
            out[j + 1] = g
            out[j + 2] = b
            out[j + 3] = a
    elif color_type == 0:
        # Gray -> RGBA
        trns_g = struct.unpack(">H", trns[:2])[0] if len(trns) >= 2 else None
        for i in range(width * height):
            v = recon[i]
            a = 0 if (trns_g is not None and v == trns_g) else 255
            j = i * 4
            out[j] = v
            out[j + 1] = v
            out[j + 2] = v
            out[j + 3] = a
    elif color_type == 4:
        # Gray+Alpha -> RGBA
        for i in range(width * height):
            v = recon[i * 2]
            a = recon[i * 2 + 1]
            j = i * 4
            out[j] = v
            out[j + 1] = v
            out[j + 2] = v
            out[j + 3] = a
    elif color_type == 3:
        # Indexed palette -> RGBA
        if not palette:
            raise ValueError("Indexed PNG missing PLTE chunk")
        n_pal = len(palette) // 3
        for i in range(width * height):
            idx = recon[i]
            if idx >= n_pal:
                raise ValueError(f"PNG palette index {idx} out of range ({n_pal})")
            j = i * 4
            out[j] = palette[idx * 3]
            out[j + 1] = palette[idx * 3 + 1]
            out[j + 2] = palette[idx * 3 + 2]
            out[j + 3] = trns[idx] if idx < len(trns) else 255

    return width, height, bytes(out)
