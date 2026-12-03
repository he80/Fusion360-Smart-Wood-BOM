"""Pure-Python 1:1 mm CNC/Shop CAD Profiles (.dxf) exporter on separated CUT & ANNOTATION layers.

Layers:
  - CUT          (Color 7 White/Black): 1:1 flat beam outlines (including mitered edges & end arcs)
  - HOLES        (Color 1 Red):         Drill holes & internal cutout profiles
  - SIDE_PROFILE (Color 4 Cyan):        Projected side-thickness profiles (a) below beams with bevels/notches
  - CENTERLINES  (Color 6 Magenta):     CoG markers (>25 kg) & hole crosshairs
  - DIMENSIONS   (Color 3 Green):       Overall L x b reference lines
  - ANNOTATION   (Color 2 Yellow):      Part ID, Qty, LH/RH, Material, Weight, and Left/Right end angles & radii ('partial')
"""

from __future__ import annotations

import math
from typing import List, Tuple

from ..config import BOMConfig
from ..schema import ProjectBOMResult


def _dxf_line(x1: float, y1: float, x2: float, y2: float, layer: str) -> List[str]:
    return [
        "0", "LINE",
        "8", layer,
        "10", f"{x1:.4f}",
        "20", f"{y1:.4f}",
        "30", "0.0",
        "11", f"{x2:.4f}",
        "21", f"{y2:.4f}",
        "31", "0.0",
    ]


def _dxf_circle(cx: float, cy: float, r: float, layer: str) -> List[str]:
    return [
        "0", "CIRCLE",
        "8", layer,
        "10", f"{cx:.4f}",
        "20", f"{cy:.4f}",
        "30", "0.0",
        "40", f"{r:.4f}",
    ]


def _dxf_arc(cx: float, cy: float, r: float, start_deg: float, end_deg: float, layer: str) -> List[str]:
    return [
        "0", "ARC",
        "8", layer,
        "10", f"{cx:.4f}",
        "20", f"{cy:.4f}",
        "30", "0.0",
        "40", f"{r:.4f}",
        "50", f"{start_deg:.4f}",
        "51", f"{end_deg:.4f}",
    ]


def _dxf_text(x: float, y: float, height: float, text: str, layer: str) -> List[str]:
    clean = text.replace("°", " deg").replace("×", "x").replace("Ø", "DIA ").replace("⊕", "CoG ")
    return [
        "0", "TEXT",
        "8", layer,
        "10", f"{x:.4f}",
        "20", f"{y:.4f}",
        "30", "0.0",
        "40", f"{height:.2f}",
        "1", clean,
    ]


def _dxf_polygon(pts: List[Tuple[float, float]], ox: float, oy: float, layer: str) -> List[str]:
    out: List[str] = []
    n = len(pts)
    if n < 2:
        return out
    for i in range(n):
        p1 = pts[i]
        p2 = pts[(i + 1) % n]
        out.extend(_dxf_line(ox + p1[0], oy + p1[1], ox + p2[0], oy + p2[1], layer))
    return out


def export_cnc_dxf(result: ProjectBOMResult, config: BOMConfig, filepath: str) -> str:
    """Export 1:1 mm stacked horizontal flat beam profiles on separated CAD layers."""
    layers = [
        ("CUT", 7),
        ("HOLES", 1),
        ("SIDE_PROFILE", 4),
        ("CENTERLINES", 6),
        ("DIMENSIONS", 3),
        ("ANNOTATION", 2),
    ]

    dxf: List[str] = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$ACADVER",
        "1", "AC1009",  # R12 universal compatibility across AutoCAD, Fusion, LightBurn, VCarve, SolidCraft
        "9", "$INSUNITS",
        "70", "4",      # 4 = Millimeters
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "TABLES",
        "0", "TABLE",
        "2", "LAYER",
        "70", str(len(layers)),
    ]
    for lname, color in layers:
        dxf.extend([
            "0", "LAYER",
            "2", lname,
            "70", "0",
            "62", str(color),
            "6", "CONTINUOUS",
        ])
    dxf.extend([
        "0", "ENDTAB",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
    ])

    y_cursor = 0.0  # Stack downward along -Y so first beam sits at top
    spacing = max(80.0, config.layout_spacing_mm)

    for g in result.groups:
        rep = g.representative
        L = max(g.net_length_mm, 1.0)
        b = max(g.width_b_mm, 1.0)
        a = max(g.thickness_a_mm, 1.0)
        needs_side = bool(rep and rep.needs_side_profile)

        # Place flat profile at [0, L] x [y_base, y_base + b]
        y_base = y_cursor - b
        text_h = max(12.0, min(28.0, b * 0.22))

        # 1. CUT layer: outer flat contours
        contours = rep.flat_outline_2d if (rep and rep.flat_outline_2d) else [[(0.0, 0.0), (L, 0.0), (L, b), (0.0, b)]]
        for poly in contours:
            dxf.extend(_dxf_polygon(poly, 0.0, y_base, "CUT"))

        # Exact arcs on CUT layer (end fillets / bullnoses)
        if rep:
            for arc in rep.flat_arcs_2d:
                if arc.get("type") == "arc":
                    cx, cy, r = float(arc["cx"]), float(arc["cy"]), float(arc["r"])
                    sx, sy = float(arc["sx"]), float(arc["sy"])
                    ex, ey = float(arc["ex"]), float(arc["ey"])
                    a1 = math.degrees(math.atan2(sy - cy, sx - cx)) % 360.0
                    a2 = math.degrees(math.atan2(ey - cy, ex - cx)) % 360.0
                    dxf.extend(_dxf_arc(cx, y_base + cy, r, a1, a2, "CUT"))

        # 2. HOLES layer: drill holes & internal cutouts
        if rep:
            for h in rep.holes:
                if h.face_side == "flat":
                    hx, hy = h.x_mm, y_base + h.y_mm
                    r = h.diameter_mm * 0.5
                    dxf.extend(_dxf_circle(hx, hy, r, "HOLES"))
                    # Crosshair on CENTERLINES
                    ch = max(4.0, r * 1.4)
                    dxf.extend(_dxf_line(hx - ch, hy, hx + ch, hy, "CENTERLINES"))
                    dxf.extend(_dxf_line(hx, hy - ch, hx, hy + ch, "CENTERLINES"))
                    dxf.extend(_dxf_text(hx + r + 3.0, hy + 2.0, text_h * 0.6, f"DIA {h.diameter_mm:g} @{h.x_mm:g}", "ANNOTATION"))

            for c in rep.cutouts:
                cpoly = [
                    (c.x_start_mm, c.y_start_mm),
                    (c.x_end_mm, c.y_start_mm),
                    (c.x_end_mm, c.y_end_mm),
                    (c.x_start_mm, c.y_end_mm),
                ]
                dxf.extend(_dxf_polygon(cpoly, 0.0, y_base, "HOLES"))
                dxf.extend(_dxf_text(c.x_start_mm, y_base + c.y_end_mm + 5.0, text_h * 0.65,
                                     f"{c.cutout_type} {c.length_mm:g}x{c.width_mm:g}x{c.depth_mm:g}", "ANNOTATION"))

        # 3. CoG marker on CENTERLINES + ANNOTATION for heavy beams (> 25 kg)
        if g.show_cog_marker:
            cgx = g.cog_x_mm
            cgy = y_base + b * 0.5
            r_cog = max(8.0, b * 0.14)
            dxf.extend(_dxf_circle(cgx, cgy, r_cog, "CENTERLINES"))
            dxf.extend(_dxf_line(cgx - r_cog * 1.5, cgy, cgx + r_cog * 1.5, cgy, "CENTERLINES"))
            dxf.extend(_dxf_line(cgx, cgy - r_cog * 1.5, cgx, cgy + r_cog * 1.5, "CENTERLINES"))
            dxf.extend(_dxf_text(cgx + r_cog + 4.0, cgy, text_h * 0.7, f"CoG @{cgx:.0f}mm ({g.unit_weight_kg:.1f}kg)", "ANNOTATION"))

        # 4. DIMENSIONS layer: overall length & width guide lines
        dim_y = y_base + b + 22.0
        dxf.extend(_dxf_line(0.0, dim_y, L, dim_y, "DIMENSIONS"))
        dxf.extend(_dxf_line(0.0, y_base + b, 0.0, dim_y + 6.0, "DIMENSIONS"))
        dxf.extend(_dxf_line(L, y_base + b, L, dim_y + 6.0, "DIMENSIONS"))
        dxf.extend(_dxf_text(L * 0.5 - 40.0, dim_y + 5.0, text_h * 0.8, f"L={L:g}mm", "DIMENSIONS"))

        # 5. ANNOTATION layer: Part header + Left/Right end angles & radii ON THE SIDE WHERE THEY APPEAR
        hand_tag = f" [{g.handedness}]" if g.handedness in ("LH", "RH") else ""
        hdr = f"{g.part_id}{hand_tag} {g.part_name} | QTY:{g.qty} | {g.material} | {g.cut_length_mm:g}x{b:g}x{a:g}mm | {g.unit_weight_kg:.2f}kg"
        dxf.extend(_dxf_text(0.0, dim_y + text_h + 12.0, text_h, hdr, "ANNOTATION"))

        if rep:
            for idx_l, ef in enumerate(rep.left_end_features):
                ly = y_base + (ef.anchor_y_mm if ef.is_partial else b * 0.5) - idx_l * (text_h * 1.1)
                dxf.extend(_dxf_text(-max(140.0, len(ef.short_label()) * text_h * 0.72), ly, text_h * 0.75, f"L: {ef.short_label()}", "ANNOTATION"))
            for idx_r, ef in enumerate(rep.right_end_features):
                ry = y_base + (ef.anchor_y_mm if ef.is_partial else b * 0.5) - idx_r * (text_h * 1.1)
                dxf.extend(_dxf_text(L + 18.0, ry, text_h * 0.75, f"R: {ef.short_label()}", "ANNOTATION"))

        # 6. SIDE_PROFILE layer directly below beam if bevel / depth-varying cutout / edge hole
        if needs_side and rep:
            y_side = y_base - 35.0 - a
            for spoly in (rep.side_outline_2d or [[(0.0, 0.0), (L, 0.0), (L, a), (0.0, a)]]):
                dxf.extend(_dxf_polygon(spoly, 0.0, y_side, "SIDE_PROFILE"))
            dxf.extend(_dxf_text(-120.0, y_side + a * 0.3, text_h * 0.65, f"SIDE a={a:g}", "ANNOTATION"))
            y_cursor = y_side - spacing
        else:
            y_cursor = y_base - spacing

    dxf.extend(["0", "ENDSEC", "0", "EOF"])
    with open(filepath, "w", encoding="ascii", errors="replace") as f:
        f.write("\n".join(dxf) + "\n")
    return filepath
