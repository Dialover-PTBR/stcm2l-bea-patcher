"""Targeted Lua 5.2 bytecode patches for PT-BR UI compatibility (T-0012).

1. `patch_keyhelp_lua_spacing`:
   Adjusts `lua/keyhelp.lua` (`Set`, `root.p[2]`) horizontal label width constants:
     - `K[0]` (px per 3-byte UTF-8 unit): `52.0 -> 72.0` (`24.0 px/UTF-8 byte`)
     - `K[2]` (inter-item gap): `16.0 -> 28.0`
   Paired with `keyhelp.lyt` (`font_size = 44x52`, `char_space = -3.0`), eliminates
   all 25/25 button-label collisions caused by the original script dividing
   `string.len(label)` by `3.0` (Japanese UTF-8 kanji byte length).

2. `patch_nameentry_default_given_name`:
   Updates the default heroine given name (`#Name[2]`) in `lua/nameentry.lua`
   (`root`, pcs `133..135`) from `ユイ` (`0x8386, 0x8343`) to `Ｙｕｉ`
   (`0x8278, 0x8295, 0x8289`) by appending new numeric constants and retargeting
   only the 3 `LOADK` instructions (preserving shared `K[72]`/`K[73]` used by
   the katakana keyboard table).
   Note: The surname field (`t0..t4` in `nameentry.lyt`) has a fixed 5-tile limit,
   so the 6-letter surname `"Komori"` cannot fit as 6 fullwidth CP932 tiles and is
   documented in `docs/recon/layouts-e-nome-padrao.md`.
"""
from __future__ import annotations

import struct

from tools.extract.formats import LuaBytecode

OP_LOADK = 1  # Lua 5.2: iABx = op(6) | A(8) | Bx(18)
DEFAULT_GIVEN_NAME_SJIS = (0x8278, 0x8295, 0x8289)  # 'Ｙ', 'ｕ', 'ｉ' (CP932 fullwidth)


def _decode_num(const: tuple[int, bytes]) -> float | None:
    tag, val = const
    if tag != 3 or not isinstance(val, (bytes, bytearray)) or len(val) != 8:
        return None
    return struct.unpack("<d", val)[0]


def _encode_loadk(reg_a: int, const_bx: int) -> int:
    if not (0 <= reg_a <= 0xFF and 0 <= const_bx <= 0x3FFFF):
        raise ValueError(f"LOADK operands out of range: A={reg_a}, Bx={const_bx}")
    return OP_LOADK | (reg_a << 6) | (const_bx << 14)


def _decode_loadk(ins: int) -> tuple[int, int, int]:
    return ins & 0x3F, (ins >> 6) & 0xFF, (ins >> 14) & 0x3FFFF


def patch_keyhelp_lua_spacing(
    bc: LuaBytecode,
    unit_width: float = 72.0,
    gap: float = 28.0,
) -> bool:
    """Update `keyhelp.Set` (`root.p[2]`) width & gap constants for PT-BR Latin UTF-8 labels."""
    if len(bc.root.protos) <= 2:
        raise ValueError("Unexpected lua/keyhelp.lua structure: missing root.p[2]")
    set_proto = bc.root.protos[2]
    if len(set_proto.constants) < 23:
        raise ValueError("Unexpected lua/keyhelp.lua root.p[2] constants length")

    orig_w = _decode_num(set_proto.constants[0])
    orig_gap = _decode_num(set_proto.constants[2])
    orig_div = _decode_num(set_proto.constants[22])
    if orig_w != 52.0 or orig_gap != 16.0 or orig_div != 3.0:
        raise ValueError(
            f"Unexpected keyhelp.Set constants: K[0]={orig_w}, K[2]={orig_gap}, K[22]={orig_div}"
        )

    set_proto.constants[0] = (3, struct.pack("<d", unit_width))
    set_proto.constants[2] = (3, struct.pack("<d", gap))
    return True


def patch_nameentry_default_given_name(
    bc: LuaBytecode,
    sjis_codes: tuple[int, ...] = DEFAULT_GIVEN_NAME_SJIS,
) -> bool:
    """Patch default heroine given name (`#Name[2]`) in `lua/nameentry.lua` without altering keyboard."""
    if not (1 <= len(sjis_codes) <= 5):
        raise ValueError(f"Default given name must have 1..5 SJIS codes, got {len(sjis_codes)}")

    root = bc.root
    insts = list(struct.unpack(f"<{len(root.code_bytes) // 4}I", root.code_bytes))
    if len(insts) < 139:
        raise ValueError(f"Unexpected lua/nameentry.lua root instruction count: {len(insts)}")

    # Verify exact expected LOADK instructions at pc=133..137:
    #   133: R[72] = K[72] (33670.0 = 'ユ')
    #   134: R[73] = K[73] (33603.0 = 'イ')
    #   135..137: R[74..76] = K[27] (0.0)
    expected = [
        (133, 72, 33670.0),
        (134, 73, 33603.0),
        (135, 74, 0.0),
        (136, 75, 0.0),
        (137, 76, 0.0),
    ]
    zero_bx = None
    for pc, exp_a, exp_val in expected:
        op, reg_a, bx = _decode_loadk(insts[pc])
        if op != OP_LOADK or reg_a != exp_a:
            raise ValueError(f"Unexpected instruction at nameentry pc={pc}: op={op} A={reg_a}")
        cval = _decode_num(root.constants[bx])
        if cval != exp_val:
            raise ValueError(f"Unexpected constant at nameentry pc={pc}: K[{bx}]={cval} != {exp_val}")
        if exp_val == 0.0:
            zero_bx = bx

    assert zero_bx is not None

    # Append new numeric constants so shared katakana constants K[72]/K[73] remain untouched
    padded_codes = list(sjis_codes) + [0] * (5 - len(sjis_codes))
    for slot_idx, code in enumerate(padded_codes):
        pc = 133 + slot_idx
        reg_a = 72 + slot_idx
        if code == 0:
            insts[pc] = _encode_loadk(reg_a, zero_bx)
        else:
            new_bx = len(root.constants)
            root.constants.append((3, struct.pack("<d", float(code))))
            insts[pc] = _encode_loadk(reg_a, new_bx)

    root.code_bytes = struct.pack(f"<{len(insts)}I", *insts)
    return True
