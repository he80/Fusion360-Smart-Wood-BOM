"""CSV exporters: Workshop Cut List CSV and clean Supplier Purchase Order CSV."""

from __future__ import annotations

import csv
from typing import List

from ..schema import ProjectBOMResult
from ..units import (
    area_unit_label,
    fmt_dim_num,
    format_fractional_inches,
    is_imperial,
    kg_to_lb,
    length_unit_label,
    linear_unit_label,
    m2_to_ft2,
    m3_to_bf,
    m_to_ft,
    weight_unit_label,
)


def export_cut_list_csv(result: ProjectBOMResult, filepath: str) -> str:
    """Export flat workshop Cut List CSV with angles/radii, partial flags, chirality, weight, area, and cost."""
    imp = is_imperial(result.unit_system)
    lu = length_unit_label(result.unit_system)
    wu = weight_unit_label(result.unit_system)
    au = area_unit_label(result.unit_system)
    headers = [
        "Part ID",
        "Part Name",
        "Source Type",
        "Qty",
        "LH/RH",
        "Material",
        "Profile",
        f"Net Length ({lu})",
        f"Cut Length ({lu})",
        f"Width b ({lu})",
        f"Thickness a ({lu})",
        "Cut Size (Fractional)" if imp else "Section (b x a mm)",
        "Left End",
        "Right End",
        "Partial End Feature",
        "End Details",
        "Cutouts",
        "Holes",
        f"Unit Weight ({wu})",
        f"Total Weight ({wu})",
        f"CoG X ({lu})",
        f"Surface Area ({au})",
        f"Unit Cost ({result.currency})",
        f"Total Cost ({result.currency})",
        "Revision Status",
    ]
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for g in result.groups:
            u_wt = round(kg_to_lb(g.unit_weight_kg), 3) if imp else round(g.unit_weight_kg, 3)
            t_wt = round(kg_to_lb(g.total_weight_kg), 3) if imp else round(g.total_weight_kg, 3)
            area = round(m2_to_ft2(g.total_surface_area_m2), 3) if imp else round(g.total_surface_area_m2, 4)
            size_col = (
                f"{format_fractional_inches(g.cut_length_mm)} x {format_fractional_inches(g.width_b_mm)} x {format_fractional_inches(g.thickness_a_mm)}"
                if imp
                else f"{round(g.width_b_mm, 1)} x {round(g.thickness_a_mm, 1)}"
            )
            w.writerow([
                g.part_id,
                g.part_name,
                g.source_type,
                g.qty,
                g.handedness,
                g.material,
                g.profile_label,
                fmt_dim_num(g.net_length_mm, result.unit_system),
                fmt_dim_num(g.cut_length_mm, result.unit_system),
                fmt_dim_num(g.width_b_mm, result.unit_system),
                fmt_dim_num(g.thickness_a_mm, result.unit_system),
                size_col,
                g.left_end_summary,
                g.right_end_summary,
                g.partial_status,
                g.end_notes,
                g.cutouts_summary,
                g.holes_summary,
                u_wt,
                t_wt,
                fmt_dim_num(g.cog_x_mm, result.unit_system),
                area,
                round(g.unit_cost, 2),
                round(g.total_cost, 2),
                g.revision_status,
            ])
    return filepath


def export_supplier_po_csv(result: ProjectBOMResult, filepath: str) -> str:
    """Export clean vendor quote / Supplier Purchase Order CSV (raw stock only, no shop details)."""
    imp = is_imperial(result.unit_system)
    lu = length_unit_label(result.unit_system)
    lin_u = linear_unit_label(result.unit_system)
    wu = weight_unit_label(result.unit_system)
    vol_u = "bf" if imp else "m3"
    headers = [
        "Line #",
        "Material",
        "Profile",
        f"Width b ({lu})",
        f"Thickness a ({lu})",
        f"Stock Length ({lu})",
        "Qty (Bars/Boards)",
        f"Total Linear ({lin_u})",
        f"Total Volume ({vol_u})",
        f"Total Weight ({wu})",
        f"Unit Bar Est. ({result.currency})",
        f"Line Total Est. ({result.currency})",
    ]
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["SUPPLIER PURCHASE ORDER / QUOTE REQUEST", result.project_name, result.timestamp_iso, f"Units: {result.unit_system.upper()}"])
        w.writerow([])
        w.writerow(headers)
        for idx, line in enumerate(result.nesting.purchase_lines, start=1):
            w.writerow([
                idx,
                line.material,
                line.profile_label,
                fmt_dim_num(line.width_b_mm, result.unit_system),
                fmt_dim_num(line.thickness_a_mm, result.unit_system),
                fmt_dim_num(line.stock_length_mm, result.unit_system),
                line.qty_bars,
                round(m_to_ft(line.total_linear_m), 2) if imp else round(line.total_linear_m, 3),
                round(m3_to_bf(line.total_volume_m3), 2) if imp else round(line.total_volume_m3, 5),
                round(kg_to_lb(line.total_weight_kg), 2) if imp else round(line.total_weight_kg, 2),
                round(line.unit_bar_cost, 2),
                round(line.total_cost, 2),
            ])
        w.writerow([])
        w.writerow([
            "", "", "", "", "", "TOTAL:",
            result.nesting.total_bars,
            round(m_to_ft(result.nesting.total_stock_length_m), 2) if imp else round(result.nesting.total_stock_length_m, 3),
            "",
            round(kg_to_lb(result.nesting.total_purchase_weight_kg), 2) if imp else round(result.nesting.total_purchase_weight_kg, 2),
            "",
            round(result.nesting.total_purchase_cost, 2),
        ])
    return filepath
