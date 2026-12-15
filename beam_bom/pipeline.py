"""High-level CAD-agnostic pipeline orchestrator: analysis -> grouping -> nesting -> diff -> export."""

from __future__ import annotations

import datetime
import json
import os
import re
from typing import Dict, List, Optional

from .bom import (
    analyze_raw_body,
    build_fastener_schedule,
    build_material_summaries,
    group_beams,
)
from .config import BOMConfig
from .diff import compare_against_snapshot, load_snapshot
from .exporters.csv_exporter import export_cut_list_csv, export_supplier_po_csv
from .exporters.dxf_exporter import export_cnc_dxf
from .exporters.pdf_exporter import export_supplier_po_pdf, export_workshop_packet_pdf
from .exporters.svg_exporter import (
    export_nesting_map_svg,
    export_qr_tags_svg,
    export_workshop_cutsheet_svg,
)
from .exporters.xlsx_exporter import export_xlsx_workbook
from .nesting import run_1d_stock_nesting
from .schema import BeamRecord, ProjectBOMResult, RawBodyGeometry
from .sheet_nesting import export_sheet_nesting_svg, run_2d_sheet_nesting


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip())
    return cleaned.strip("_") or "BeamProject"


def run_pipeline(
    raw_bodies: List[RawBodyGeometry],
    config: BOMConfig,
    cad_source: str = "fusion",
    export_to_disk: bool = True,
    explicit_output_dir: Optional[str] = None,
) -> ProjectBOMResult:
    """Execute the full CAD-agnostic beam BOM, weight, nesting, diff, and export pipeline."""
    now = datetime.datetime.now()
    ts_iso = now.strftime("%Y-%m-%d %H:%M:%S")
    ts_folder = now.strftime("%Y%m%d_%H%M%S")

    analyzed: List[BeamRecord] = []
    skipped: List[BeamRecord] = []

    for rb in raw_bodies:
        rec = analyze_raw_body(rb, config)
        if config.filter_beams_only and not rec.is_beam:
            skipped.append(rec)
        else:
            analyzed.append(rec)

    groups = group_beams(analyzed, config)
    nesting = run_1d_stock_nesting(groups, config)
    sheet_nesting = run_2d_sheet_nesting(groups, config)
    fasteners = build_fastener_schedule(groups)
    mat_summaries = build_material_summaries(groups, config)

    prior_snap = load_snapshot(config.prior_snapshot_path) if config.prior_snapshot_path else {}
    rev_diff = compare_against_snapshot(groups, prior_snap)

    result = ProjectBOMResult(
        project_name=config.project_name or "BeamProject",
        timestamp_iso=ts_iso,
        cad_source=cad_source,
        currency=config.currency,
        unit_system=config.unit_system,
        beams=analyzed,
        skipped_non_beams=skipped,
        groups=groups,
        nesting=nesting,
        sheet_nesting=sheet_nesting,
        fasteners=fasteners,
        material_summaries=mat_summaries,
        revision_diff=rev_diff,
        total_beam_count=sum(g.qty for g in groups),
        total_unique_groups=len(groups),
        total_assembly_weight_kg=round(sum(g.total_weight_kg for g in groups), 3),
        total_surface_area_m2=round(sum(g.total_surface_area_m2 for g in groups), 4),
        total_net_cost=round(sum(g.total_cost for g in groups), 2),
        total_purchase_cost=round(nesting.total_purchase_cost, 2),
    )

    if export_to_disk and groups:
        safe_proj = _safe_filename(result.project_name)
        if explicit_output_dir:
            out_dir = explicit_output_dir
        else:
            out_dir = os.path.join(config.get_output_root(), f"{safe_proj}_BOM_{ts_folder}")
        os.makedirs(out_dir, exist_ok=True)

        exported: Dict[str, str] = {}
        exported["output_dir"] = out_dir

        if config.export_csv:
            p = os.path.join(out_dir, f"{safe_proj}_Cut_List.csv")
            export_cut_list_csv(result, p)
            exported["cut_list_csv"] = p

        if config.export_xlsx:
            p = os.path.join(out_dir, f"{safe_proj}_BOM_Workbook.xlsx")
            export_xlsx_workbook(result, config, p)
            exported["bom_xlsx"] = p

        if config.export_svg:
            p_cut = os.path.join(out_dir, f"{safe_proj}_Workshop_CutSheet.svg")
            export_workshop_cutsheet_svg(result, p_cut)
            exported["cutsheet_svg"] = p_cut

            p_nest = os.path.join(out_dir, f"{safe_proj}_1D_Cutting_Map.svg")
            export_nesting_map_svg(result, p_nest)
            exported["nesting_svg"] = p_nest

            p_qr = os.path.join(out_dir, f"{safe_proj}_QR_Cut_Tags.svg")
            export_qr_tags_svg(result, p_qr)
            exported["qr_tags_svg"] = p_qr

            if result.sheet_nesting and result.sheet_nesting.total_sheets > 0:
                p_sh = os.path.join(out_dir, f"{safe_proj}_2D_Sheet_Cutting_Map.svg")
                export_sheet_nesting_svg(result.sheet_nesting, result.project_name, p_sh, result.unit_system)
                exported["sheet_nesting_svg"] = p_sh

        if config.export_pdf:
            p_pkt = os.path.join(out_dir, f"{safe_proj}_Workshop_Shop_Packet.pdf")
            export_workshop_packet_pdf(result, p_pkt)
            exported["shop_packet_pdf"] = p_pkt

        if config.export_po:
            p_po_csv = os.path.join(out_dir, f"{safe_proj}_Supplier_PO.csv")
            export_supplier_po_csv(result, p_po_csv)
            exported["supplier_po_csv"] = p_po_csv

            p_po_pdf = os.path.join(out_dir, f"{safe_proj}_Supplier_PO.pdf")
            export_supplier_po_pdf(result, p_po_pdf)
            exported["supplier_po_pdf"] = p_po_pdf

        if config.export_dxf:
            p_dxf = os.path.join(out_dir, f"{safe_proj}_CNC_Profiles_1to1.dxf")
            export_cnc_dxf(result, config, p_dxf)
            exported["cnc_dxf"] = p_dxf

        if config.export_snapshot_json:
            p_snap = os.path.join(out_dir, f"{safe_proj}_snapshot.json")
            with open(p_snap, "w", encoding="utf-8") as f:
                json.dump(result.to_snapshot_dict(), f, indent=2)
            exported["snapshot_json"] = p_snap

        result.exported_files = exported

    return result
