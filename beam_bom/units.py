"""Unit conversion & woodworking/structural formatting helpers (Metric & Imperial)."""

from __future__ import annotations

import re
from typing import List

MM_PER_INCH = 25.4
MM_PER_FOOT = 304.8
LB_PER_KG = 2.20462262185
FT2_PER_M2 = 10.7639104167
BF_PER_M3 = 423.776000658  # Board-feet per cubic meter


def is_imperial(unit_system: str) -> bool:
    return (unit_system or "metric").strip().lower().startswith("imp")


def mm_to_in(mm: float) -> float:
    return mm / MM_PER_INCH


def kg_to_lb(kg: float) -> float:
    return kg * LB_PER_KG


def m_to_ft(m: float) -> float:
    return m / 0.3048


def m2_to_ft2(m2: float) -> float:
    return m2 * FT2_PER_M2


def m3_to_bf(m3: float) -> float:
    return m3 * BF_PER_M3


def format_fractional_inches(mm: float, denom: int = 16) -> str:
    """Format a millimetre length as woodworking fractional inches, e.g. 47-1/2\"."""
    inches = mm / MM_PER_INCH
    neg = inches < 0
    inches = abs(inches)
    sixteenths = int(round(inches * denom))
    whole = sixteenths // denom
    rem = sixteenths % denom
    sign = "-" if neg else ""
    if rem == 0:
        return f'{sign}{whole}"'
    # Reduce fraction
    a, b = rem, denom
    while b:
        a, b = b, a % b
    num = rem // a
    den = denom // a
    if whole == 0:
        return f'{sign}{num}/{den}"'
    return f'{sign}{whole}-{num}/{den}"'


def fmt_length(mm: float, unit_system: str = "metric") -> str:
    if is_imperial(unit_system):
        return format_fractional_inches(mm)
    s = f"{mm:.1f}".rstrip("0").rstrip(".")
    return f"{s} mm"


def fmt_dim_num(mm: float, unit_system: str = "metric") -> float:
    if is_imperial(unit_system):
        return round(mm_to_in(mm), 3)
    return round(mm, 1)


def fmt_weight(kg: float, unit_system: str = "metric") -> str:
    if is_imperial(unit_system):
        return f"{kg_to_lb(kg):.2f} lb"
    return f"{kg:.2f} kg"


def fmt_area(m2: float, unit_system: str = "metric") -> str:
    if is_imperial(unit_system):
        return f"{m2_to_ft2(m2):.2f} ft²"
    return f"{m2:.3f} m²"


def length_unit_label(unit_system: str = "metric") -> str:
    return "in" if is_imperial(unit_system) else "mm"


def linear_unit_label(unit_system: str = "metric") -> str:
    return "ft" if is_imperial(unit_system) else "m"


def weight_unit_label(unit_system: str = "metric") -> str:
    return "lb" if is_imperial(unit_system) else "kg"


def area_unit_label(unit_system: str = "metric") -> str:
    return "ft2" if is_imperial(unit_system) else "m2"


def parse_stock_lengths_mm(raw: str, unit_system: str = "metric") -> List[int]:
    """Parse user-entered custom stock lengths into sorted integer millimetres.

    Accepts formats like:
      - "2400, 3000, 4200, 4800" (mm in metric; inches in imperial if <= 300)
      - "8ft, 10ft, 12ft, 16ft"
      - "2.4m, 3.6m, 6m"
      - "96in, 120in, 144in"
    """
    if not raw or not raw.strip():
        return []
    out: List[int] = []
    for tok in re.split(r"[,;\s]+", raw.strip()):
        if not tok:
            continue
        m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|m|in|\"|ft|')?$", tok.lower())
        if not m:
            continue
        val = float(m.group(1))
        unit = m.group(2) or ""
        if unit == "mm":
            mm = val
        elif unit == "cm":
            mm = val * 10.0
        elif unit == "m":
            mm = val * 1000.0
        elif unit in ("in", '"'):
            mm = val * MM_PER_INCH
        elif unit in ("ft", "'"):
            mm = val * MM_PER_FOOT
        else:
            if is_imperial(unit_system):
                # In imperial, bare numbers <= 30 are feet (e.g. 8, 10, 12), larger are inches (e.g. 96, 120)
                mm = val * MM_PER_FOOT if val <= 30.0 else val * MM_PER_INCH
            else:
                # In metric, bare numbers <= 20 are meters (e.g. 2.4, 6), larger are mm (e.g. 2400)
                mm = val * 1000.0 if val <= 20.0 else val
        mm_int = int(round(mm))
        if mm_int >= 300:
            out.append(mm_int)
    return sorted(set(out))
