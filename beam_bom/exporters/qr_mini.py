"""Minimal pure-Python QR Code encoder (Versions 1-3, ECC Level L) for workshop Part ID cut tags.

Zero external dependencies — produces standard ISO/IEC 18004 scannable QR matrices.
"""

from __future__ import annotations

from typing import List, Tuple

# GF(256) with primitive polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_v = 1
for _i in range(255):
    _EXP[_i] = _v
    _LOG[_v] = _i
    _v <<= 1
    if _v & 0x100:
        _v ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        new_poly = [0] * (len(poly) + 1)
        factor = _EXP[i]
        for j, coef in enumerate(poly):
            new_poly[j] ^= coef
            new_poly[j + 1] ^= _gf_mul(coef, factor)
        poly = new_poly
    return poly


def _rs_remainder(data: List[int], ec_count: int) -> List[int]:
    gen = _rs_generator(ec_count)
    rem = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


# Version table (Level L): (version, size, data_codewords, ec_codewords, alignment_centers)
_VERSIONS: List[Tuple[int, int, int, int, List[int]]] = [
    (1, 21, 19, 7, []),
    (2, 25, 34, 10, [6, 18]),
    (3, 29, 55, 15, [6, 22]),
]


def _format_bits(mask: int) -> int:
    # ECC Level L = 01
    data = (0b01 << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ (0x537 if (rem >> 9) & 1 else 0)
    return ((data << 10) | rem) ^ 0x5412


def encode_qr(text: str) -> List[List[bool]]:
    """Return a square 2D boolean matrix (True = dark module) for `text` (auto Version 1-3, ECC L)."""
    raw = text.encode("utf-8")
    # Pick smallest fitting version (max byte payload for V3-L is 53 bytes)
    if len(raw) > 53:
        raw = raw[:53]
    chosen = _VERSIONS[-1]
    for entry in _VERSIONS:
        # 4-bit mode + 8-bit len + 8*N + 4-bit terminator <= data_cw * 8
        if len(raw) + 2 <= entry[2]:
            chosen = entry
            break

    _ver, size, data_cw, ec_cw, align_centers = chosen

    # Build bit stream (Byte mode 0100)
    bits: List[int] = []

    def push(val: int, width: int) -> None:
        for b in range(width - 1, -1, -1):
            bits.append((val >> b) & 1)

    push(0b0100, 4)
    push(len(raw), 8)
    for byte in raw:
        push(byte, 8)
    # Terminator + pad to byte boundary
    max_bits = data_cw * 8
    term = min(4, max_bits - len(bits))
    push(0, term)
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i:i + 8]:
            val = (val << 1) | b
        codewords.append(val)
    pad_bytes = [0xEC, 0x11]
    p_idx = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[p_idx % 2])
        p_idx += 1

    ec = _rs_remainder(codewords, ec_cw)
    all_cw = codewords + ec

    # Initialize matrix & function mask
    grid = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = dark
            is_func[r][c] = True

    # Finder patterns + separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < size and 0 <= c < size:
                    dark = (
                        0 <= dr <= 6 and 0 <= dc <= 6 and (
                            dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                        )
                    )
                    set_func(r, c, dark)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    for ar in align_centers:
        for ac in align_centers:
            if is_func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_func(ar + dr, ac + dc, dark)

    # Dark module + reserve format areas
    set_func(size - 8, 8, True)
    for i in range(9):
        if not is_func[8][i]:
            set_func(8, i, False)
        if not is_func[i][8]:
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
        set_func(size - 1 - i, 8, False)

    # Place data bits in upward/downward zigzag
    stream: List[int] = []
    for cw in all_cw:
        for b in range(7, -1, -1):
            stream.append((cw >> b) & 1)

    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    bit = stream[bit_idx] if bit_idx < len(stream) else 0
                    bit_idx += 1
                    # Apply mask 0: (r + c) % 2 == 0
                    if (r + c) % 2 == 0:
                        bit ^= 1
                    grid[r][c] = bool(bit)
        upward = not upward
        col -= 2

    # Write format info (mask 0, ECC L)
    fbits = _format_bits(0)
    for i in range(6):
        grid[8][i] = bool((fbits >> (14 - i)) & 1)
    grid[8][7] = bool((fbits >> 8) & 1)
    grid[8][8] = bool((fbits >> 7) & 1)
    grid[7][8] = bool((fbits >> 6) & 1)
    for i in range(6):
        grid[5 - i][8] = bool((fbits >> (5 - i)) & 1)
    for i in range(8):
        grid[8][size - 1 - i] = bool((fbits >> i) & 1)
    for i in range(7):
        grid[size - 7 + i][8] = bool((fbits >> (14 - i)) & 1)

    return grid
