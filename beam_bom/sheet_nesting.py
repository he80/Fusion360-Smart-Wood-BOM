"""2D Guillotine Sheet Goods Nesting (Plywood / MDF / Wide Panels) + SVG Map Exporter."""

from __future__ import annotations

from html import escape
from typing import Dict, List, Tuple

from .config import BOMConfig
from .schema import BeamGroup, SheetNestingSummary, SheetPlacement, SheetPlan
from .units import fmt_length


def is_sheet_group(g: BeamGroup) -> bool:
    """Classify whether a grouped part is a flat sheet/panel rather than a linear beam."""
    if g.thickness_a_mm <= 0.0 or g.thickness_a_mm > 36.0:
        return False
    mat_low = g.material.lower()
    if "plywood" in mat_low or "mdf" in mat_low or "sheet" in mat_low:
        return g.width_b_mm >= 120.0
    # Wide flat panel of any wood/composite where L/b < 2.8 and width >= 250 mm
    ratio = g.net_length_mm / max(g.width_b_mm, 1.0)
    return g.width_b_mm >= 250.0 and ratio < 2.8


def run_2d_sheet_nesting(groups: List[BeamGroup], config: BOMConfig) -> SheetNestingSummary:
    """Pack wide sheet panels into standard sheets (default 2440 x 1220 mm) using Guillotine BSSF."""
    if not config.enable_sheet_nesting:
        return SheetNestingSummary()

    sheet_l = max(600.0, float(config.sheet_length_mm))
    sheet_w = max(400.0, float(config.sheet_width_mm))
    kerf = max(0.0, float(config.default_saw_kerf_mm))
    respect_grain = bool(config.sheet_respect_grain)

    # Bucket sheet items by (material, thickness_a_mm)
    buckets: Dict[Tuple[str, float], List[Tuple[str, str, float, float]]] = {}
    for g in groups:
        if not is_sheet_group(g):
            continue
        key = (g.material, round(g.thickness_a_mm, 1))
        lst = buckets.setdefault(key, [])
        for _ in range(g.qty):
            lst.append((g.part_id, g.part_name, g.cut_length_mm, g.width_b_mm))

    if not buckets:
        return SheetNestingSummary(sheet_length_mm=sheet_l, sheet_width_mm=sheet_w)

    plans: List[SheetPlan] = []
    sheet_idx = 1

    for (mat, thick), parts in sorted(buckets.items()):
        # Sort by area descending (largest panels placed first)
        parts.sort(key=lambda p: (-(p[2] * p[3]), -p[2], p[0]))

        # Each open sheet has free rectangles: List[(x, y, w, h)]
        open_sheets: List[Dict[str, object]] = []

        for pid, pname, pl, pw in parts:
            # Determine candidate orientations: (dx, dy, rotated)
            cands = [(pl, pw, False)]
            if not respect_grain and abs(pl - pw) > 1.0:
                cands.append((pw, pl, True))

            placed = False
            best_choice = None  # (score, sheet_i, rect_i, dx, dy, rot)

            for s_i, sh in enumerate(open_sheets):
                free_rects: List[Tuple[float, float, float, float]] = sh["free"]  # type: ignore
                for r_i, (rx, ry, rw, rh) in enumerate(free_rects):
                    for dx, dy, rot in cands:
                        if dx <= rw + 1e-6 and dy <= rh + 1e-6:
                            leftover_short = min(rw - dx, rh - dy)
                            score = (leftover_short, max(rw - dx, rh - dy))
                            if best_choice is None or score < best_choice[0]:
                                best_choice = (score, s_i, r_i, dx, dy, rot)

            if best_choice is not None:
                _, s_i, r_i, dx, dy, rot = best_choice
                sh = open_sheets[s_i]
                free_rects = sh["free"]  # type: ignore
                rx, ry, rw, rh = free_rects.pop(r_i)
                sh["placements"].append(  # type: ignore
                    SheetPlacement(
                        part_id=pid,
                        part_name=pname,
                        x_mm=round(rx, 1),
                        y_mm=round(ry, 1),
                        length_mm=round(dx, 1),
                        width_mm=round(dy, 1),
                        rotated=rot,
                    )
                )
                # Guillotine split along longer leftover axis
                rem_w = rw - dx - kerf
                rem_h = rh - dy - kerf
                if rem_w >= rem_h:
                    if rem_w > 1.0:
                        free_rects.append((rx + dx + kerf, ry, rem_w, rh))
                    if rem_h > 1.0:
                        free_rects.append((rx, ry + dy + kerf, dx, rem_h))
                else:
                    if rem_h > 1.0:
                        free_rects.append((rx, ry + dy + kerf, rw, rem_h))
                    if rem_w > 1.0:
                        free_rects.append((rx + dx + kerf, ry, rem_w, dy))
                placed = True

            if not placed:
                # Open a new sheet (expand sheet if oversized custom part)
                cur_l = max(sheet_l, pl)
                cur_w = max(sheet_w, pw)
                new_free: List[Tuple[float, float, float, float]] = []
                rem_w = cur_l - pl - kerf
                rem_h = cur_w - pw - kerf
                if rem_w >= rem_h:
                    if rem_w > 1.0:
                        new_free.append((pl + kerf, 0.0, rem_w, cur_w))
                    if rem_h > 1.0:
                        new_free.append((0.0, pw + kerf, pl, rem_h))
                else:
                    if rem_h > 1.0:
                        new_free.append((0.0, pw + kerf, cur_l, rem_h))
                    if rem_w > 1.0:
                        new_free.append((pl + kerf, 0.0, rem_w, pw))
                open_sheets.append({
                    "length": cur_l,
                    "width": cur_w,
                    "free": new_free,
                    "placements": [
                        SheetPlacement(
                            part_id=pid,
                            part_name=pname,
                            x_mm=0.0,
                            y_mm=0.0,
                            length_mm=round(pl, 1),
                            width_mm=round(pw, 1),
                            rotated=False,
                        )
                    ],
                })

        for sh in open_sheets:
            cur_l = float(sh["length"])  # type: ignore
            cur_w = float(sh["width"])  # type: ignore
            pls: List[SheetPlacement] = sh["placements"]  # type: ignore
            tot_area = cur_l * cur_w
            used_area = sum(p.length_mm * p.width_mm for p in pls)
            waste = round(max(0.0, (tot_area - used_area) / tot_area * 100.0), 1) if tot_area > 0 else 0.0
            plans.append(
                SheetPlan(
                    sheet_index=sheet_idx,
                    material=mat,
                    thickness_a_mm=thick,
                    sheet_length_mm=round(cur_l, 1),
                    sheet_width_mm=round(cur_w, 1),
                    used_area_m2=round(used_area / 1e6, 4),
                    waste_pct=waste,
                    placements=pls,
                )
            )
            sheet_idx += 1

    tot_sheet_area = sum((s.sheet_length_mm * s.sheet_width_mm) / 1e6 for s in plans)
    tot_used_area = sum(s.used_area_m2 for s in plans)
    overall_waste = round(max(0.0, (tot_sheet_area - tot_used_area) / tot_sheet_area * 100.0), 1) if tot_sheet_area > 0 else 0.0

    return SheetNestingSummary(
        sheets=plans,
        total_sheets=len(plans),
        sheet_length_mm=sheet_l,
        sheet_width_mm=sheet_w,
        overall_waste_pct=overall_waste,
    )


def export_sheet_nesting_svg(
    summary: SheetNestingSummary,
    project_name: str,
    filepath: str,
    unit_system: str = "metric",
) -> str:
    """Render a clean vector 2D Guillotine Sheet Cutting Map (.svg)."""
    W = 1040.0
    margin = 40.0
    sheet_draw_w = 880.0
    cur_y = 90.0
    body: List[str] = []
    palette = ["#dbeafe", "#dcfce7", "#fef3c7", "#fce7f3", "#e0e7ff", "#ffedd5"]

    for sh in summary.sheets:
        sc = sheet_draw_w / max(sh.sheet_length_mm, 1.0)
        draw_h = sh.sheet_width_mm * sc
        hdr = (
            f"Sheet #{sh.sheet_index} — {sh.material} ({fmt_length(sh.thickness_a_mm, unit_system)}) | "
            f"{fmt_length(sh.sheet_length_mm, unit_system)} x {fmt_length(sh.sheet_width_mm, unit_system)} | "
            f"Parts: {len(sh.placements)} | Waste: {sh.waste_pct:.1f}%"
        )
        body.append(f'<text x="{margin}" y="{cur_y - 10}" font-size="13" font-weight="bold" fill="#0f172a">{escape(hdr)}</text>')
        body.append(
            f'<rect x="{margin}" y="{cur_y}" width="{sheet_draw_w:.1f}" height="{draw_h:.1f}" '
            f'fill="#f1f5f9" stroke="#334155" stroke-width="2" />'
        )
        for idx, p in enumerate(sh.placements):
            px = margin + p.x_mm * sc
            py = cur_y + p.y_mm * sc
            pw = p.length_mm * sc
            ph = p.width_mm * sc
            fill = palette[idx % len(palette)]
            body.append(
                f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" '
                f'fill="{fill}" stroke="#1e3a8a" stroke-width="1.2" />'
            )
            lbl = f"{p.part_id} ({fmt_length(p.length_mm, unit_system)} x {fmt_length(p.width_mm, unit_system)})"
            if p.rotated:
                lbl += " [R]"
            if pw >= 65 and ph >= 22:
                body.append(
                    f'<text x="{px + pw * 0.5:.1f}" y="{py + ph * 0.5 + 4:.1f}" text-anchor="middle" '
                    f'font-size="10" font-weight="bold" fill="#0f172a">{escape(lbl)}</text>'
                )
        cur_y += draw_h + 52.0

    total_h = max(320.0, cur_y + 20.0)
    svg = (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(W)}" height="{int(total_h)}" '
        f'viewBox="0 0 {int(W)} {int(total_h)}" font-family="Segoe UI, Arial, sans-serif">\n'
        f'<rect width="100%" height="100%" fill="#ffffff" />\n'
        f'<rect x="0" y="0" width="{int(W)}" height="56" fill="#0f172a" />\n'
        f'<text x="{margin}" y="35" font-size="18" font-weight="bold" fill="#ffffff">'
        f'{escape(project_name)} — 2D Sheet Goods Cutting Map ({summary.total_sheets} sheet(s), Waste {summary.overall_waste_pct:.1f}%)</text>\n'
        + "\n".join(body)
        + "\n</svg>\n"
    )
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(svg)
    return filepath
