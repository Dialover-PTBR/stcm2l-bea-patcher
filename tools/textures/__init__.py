"""Switch BNTX texture extraction, reinsertion, and roundtrip pipeline (M4.5)."""
from tools.textures.bc_codecs import FORMATS, decode_linear_surface, encode_linear_surface, get_format_spec
from tools.textures.bntx import (
    BntxArchive,
    BntxTextureInfo,
    decode_bntx_texture,
    encode_bntx_texture,
    get_texture_raw_bytes,
    parse_bntx,
    rebuild_bntx,
)
from tools.textures.pipeline import (
    UI_TEXTURE_BEAS,
    apply_texture_overrides,
    extract_bea_textures,
    extract_ui_textures,
    inspect_bea_textures,
    load_texture_overrides,
    patch_bea_textures,
    patch_lyt_textures,
    verify_texture_roundtrip,
)
from tools.textures.png_io import decode_png_rgba, encode_png_rgba
from tools.textures.swizzle import (
    calc_block_linear_size,
    deswizzle_block_linear,
    swizzle_block_linear,
)

__all__ = [
    "FORMATS",
    "UI_TEXTURE_BEAS",
    "BntxArchive",
    "BntxTextureInfo",
    "apply_texture_overrides",
    "calc_block_linear_size",
    "decode_bntx_texture",
    "decode_linear_surface",
    "decode_png_rgba",
    "deswizzle_block_linear",
    "encode_bntx_texture",
    "encode_linear_surface",
    "encode_png_rgba",
    "extract_bea_textures",
    "extract_ui_textures",
    "get_format_spec",
    "get_texture_raw_bytes",
    "inspect_bea_textures",
    "load_texture_overrides",
    "parse_bntx",
    "patch_bea_textures",
    "patch_lyt_textures",
    "rebuild_bntx",
    "swizzle_block_linear",
    "verify_texture_roundtrip",
]
