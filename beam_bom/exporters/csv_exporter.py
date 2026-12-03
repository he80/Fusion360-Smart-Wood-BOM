"""CSV exporters: Workshop Cut List CSV and clean Supplier Purchase Order CSV."""

from __future__ import annotations

import csv
from typing import List

from ..schema import ProjectBOMResult


def export_cut_list_csv(result: ProjectBOMResult, filepath: str) -> str:
    """Export flat workshop Cut List CSV with angles/radii, partial flags, chirality, weight, area, and cost."""
    headers = [
        "Part ID",
        "Part Name",
        "Source Type",
        "Qty",
        "LH/RH",
        "Material",
        "Profile",
        "Net Length (mm)",
        "Cut Length (mm)",
        "Width b (mm)",
        "Thickness a (mm)",
        "Left End",
        "Right End",
        "Partial End Feature",
        "End Details",
        "Cutouts",
        "Holes",
        "Unit Weight (kg)",
        "Total Weight (kg)",
        "CoG X (mm)",
        "Surface Area (m2)",
        f"Unit Cost ({result.currency})",
        f"Total Cost ({result.currency})",
        "Revision Status",
    ]
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for g in result.groups:
            w.writerow([
                g.part_id,
                g.part_name,
                g.source_type,
                g.qty,
                g.handedness,
                g.material,
                g.profile_label,
                round(g.net_length_mm, 1),
                round(g.cut_length_mm, 1),
                round(g.width_b_mm, 1),
                round(g.thickness_a_mm, 1),
                g.left_end_summary,
                g.right_end_summary,
                g.partial_status,
                g.end_notes,
                g.cutouts_summary,
                g.holes_summary,
                round(g.unit_weight_kg, 3),
                round(g.total_weight_kg, 3),
                round(g.cog_x_mm, 1),
                round(g.total_surface_area_m2, 4),
                round(g.unit_cost, 2),
                round(g.total_cost, 2),
                g.revision_status,
            ])
    return filepath


def export_supplier_po_csv(result: ProjectBOMResult, filepath: str) -> str:
    """Export clean vendor quote / Supplier Purchase Order CSV (raw stock only, no shop details)."""
    headers = [
        "Line #",
        "Material",
        "Profile",
        "Width b (mm)",
        "Thickness a (mm)",
        "Stock Length (mm)",
        "Qty (Bars/Boards)",
        "Total Linear (m)",
        "Total Volume (m3)",
        "Total Weight (kg)",
        f"Unit Bar Est. ({result.currency})",
        f"Line Total Est. ({result.currency})",
    ]
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["SUPPLIER PURCHASE ORDER / QUOTE REQUEST", result.project_name, result.timestamp_iso])
        w.writerow([])
        w.writerow(headers)
        for idx, line in enumerate(result.nesting.purchase_lines, start=1):
            w.writerow([
                idx,
                line.material,
                line.profile_label,
                round(line.width_b_mm, 1),
                round(line.thickness_a_mm, 1),
                line.stock_length_mm,
                line.qty_bars,
                round(line.total_linear_m, 3),
                round(line.total_volume_m3, 5),
                round(line.total_weight_kg, 2),
                round(line.unit_bar_cost, 2),
                round(line.total_cost, 2),
            ])
        w.writerow([])
        w.writerow([
            "", "", "", "", "", "TOTAL:",
            result.nesting.total_bars,
            round(result.nesting.total_stock_length_m, 3),
            "",
            round(result.nesting.total_purchase_weight_kg, 2),
            "",
            round(result.nesting.total_purchase_cost, 2),
        ])
    return filepath
