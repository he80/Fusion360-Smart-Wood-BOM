"""Autodesk Fusion 360 Add-In: Smart Beam BOM Workbench & Dedicated 'SMART BEAM' Ribbon Tab (v2.3).

Creates a dedicated top-level 'SMART BEAM' Ribbon Tab inside Fusion 360's Design Workspace
with 4 organized panels:
  1. BOM & EXPORT   -> Smart Beam BOM & Drawings (full dialog), Quick Export (1-click)
  2. FLAT LAYOUT    -> Flatten Beams (3D Layout)
  3. REVISION DIFF  -> Revision Delta Check (compare vs. prior snapshot.json)
  4. TOOLS          -> Units, Stock & Pricing, Check for Updates
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import traceback
import urllib.request
from typing import Any, List

# Ensure local add-in folder is on sys.path before importing beam_bom
_ADDIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _ADDIN_DIR not in sys.path:
    sys.path.insert(0, _ADDIN_DIR)

import adsk.core  # type: ignore
import adsk.fusion  # type: ignore

from beam_bom import __version__
from beam_bom.adapters.fusion_adapter import (
    collect_target_bodies,
    extract_bodies_from_active_design,
)
from beam_bom.adapters.fusion_layout import create_flat_layout_document
from beam_bom.config import BOMConfig, default_settings_path
from beam_bom.pipeline import run_pipeline
from beam_bom.units import fmt_area, fmt_weight

# Global UI state
app: Any = None
ui: Any = None
handlers: List[Any] = []

TAB_ID = "SmartBeamBOM_RibbonTab"
TAB_NAME = "SMART BEAM"

PANEL_EXPORT_ID = "SmartBeamBOM_Panel_Export"
PANEL_FLAT_ID = "SmartBeamBOM_Panel_Flat"
PANEL_DIFF_ID = "SmartBeamBOM_Panel_Diff"
PANEL_TOOLS_ID = "SmartBeamBOM_Panel_Tools"

CMD_MAIN_ID = "SmartWoodBOM_v2_Btn"
CMD_QUICK_ID = "SmartWoodBOM_QuickExport_Btn"
CMD_FLATTEN_ID = "SmartWoodBOM_Flatten_Btn"
CMD_DIFF_ID = "SmartWoodBOM_Diff_Btn"
CMD_SETTINGS_ID = "SmartWoodBOM_Settings_Btn"
CMD_UPDATE_ID = "SmartWoodBOM_Update_Btn"

ALL_CMD_IDS = [
    CMD_MAIN_ID,
    CMD_QUICK_ID,
    CMD_FLATTEN_ID,
    CMD_DIFF_ID,
    CMD_SETTINGS_ID,
    CMD_UPDATE_ID,
]
ALL_PANEL_IDS = [
    PANEL_EXPORT_ID,
    PANEL_FLAT_ID,
    PANEL_DIFF_ID,
    PANEL_TOOLS_ID,
]

GITHUB_RELEASES_API = "https://api.github.com/repos/he80/Fusion360-Smart-Wood-BOM/releases/latest"
GITHUB_RELEASES_WEB = "https://github.com/he80/Fusion360-Smart-Wood-BOM/releases"


def _res_dir(name: str) -> str:
    p = os.path.join(_ADDIN_DIR, "resources", name)
    return p if os.path.isdir(p) else ""


def _load_config() -> BOMConfig:
    return BOMConfig.load(default_settings_path())


def _open_folder_in_os(path: str) -> None:
    if not path or not os.path.isdir(path):
        return
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def _apply_selection_filters(sel_inp: Any, mode_name: str) -> None:
    sel_inp.clearSelectionFilter()
    if mode_name == "Assemblies / Components (Recursive)":
        sel_inp.addSelectionFilter("Occurrences")
        sel_inp.addSelectionFilter("RootComponents")
    elif mode_name == "Bodies Only":
        sel_inp.addSelectionFilter("SolidBodies")
    else:
        sel_inp.addSelectionFilter("Occurrences")
        sel_inp.addSelectionFilter("SolidBodies")
        sel_inp.addSelectionFilter("RootComponents")


def _update_selection_status(inputs: Any) -> None:
    status_box = adsk.core.TextBoxCommandInput.cast(inputs.itemById("sel_status_txt"))
    sel_inp = adsk.core.SelectionCommandInput.cast(inputs.itemById("body_sel"))
    inc_hid = inputs.itemById("include_hidden_chk")
    if not status_box or not sel_inp:
        return
    design = adsk.fusion.Design.cast(app.activeProduct)
    if not design:
        return
    include_hidden = bool(inc_hid.value) if inc_hid else False
    selected = [sel_inp.selection(i).entity for i in range(sel_inp.selectionCount)]
    found = collect_target_bodies(design, include_hidden=include_hidden, selected_entities=selected or None)
    if not selected:
        status_box.formattedText = f"<b>Scope:</b> Entire design ({len(found)} solid beam/body found)"
    else:
        status_box.formattedText = (
            f"<b>Scope:</b> {len(selected)} selected item(s) &rarr; "
            f"<b>{len(found)} solid(s)</b> included (all sub-components auto-included)"
        )


def _format_completion_summary(result: Any, cfg: BOMConfig, layout_created: bool) -> str:
    out_dir = result.exported_files.get("output_dir", cfg.get_output_root())
    partial_count = sum(1 for g in result.groups if g.has_partial_end_feature)
    lh_rh_count = sum(1 for g in result.groups if g.handedness in ("LH", "RH"))
    sheet_line = ""
    if result.sheet_nesting and result.sheet_nesting.total_sheets > 0:
        sheet_line = (
            f"\n2D Sheet Goods: {result.sheet_nesting.total_sheets} sheet(s) "
            f"(Waste: {result.sheet_nesting.overall_waste_pct:.1f}%)"
        )
    diff_line = ""
    if result.revision_diff.has_prior:
        rd = result.revision_diff
        diff_line = (
            f"\nRevision Diff: +{len(rd.added)} Added | "
            f"~{len(rd.modified)} Modified | -{len(rd.removed)} Removed"
        )
    return (
        f"Smart Beam BOM v{__version__} Complete!\n\n"
        f"Project: {result.project_name} ({cfg.unit_system.capitalize()})\n"
        f"Beams: {result.total_beam_count} total ({result.total_unique_groups} unique types)\n"
        f"Chiral (LH/RH) Groups: {lh_rh_count} | Partial End Angles/Radii: {partial_count} groups\n"
        f"Total Assembly Weight: {fmt_weight(result.total_assembly_weight_kg, cfg.unit_system)}\n"
        f"Total Coating Surface Area: {fmt_area(result.total_surface_area_m2, cfg.unit_system)}\n"
        f"Stock Bars to Buy: {result.nesting.total_bars} (Waste: {result.nesting.overall_waste_pct:.1f}%)"
        f"{sheet_line}\n"
        f"Net Cost: {result.total_net_cost:,.2f} {result.currency} | "
        f"Gross Purchase: {result.total_purchase_cost:,.2f} {result.currency}"
        f"{diff_line}\n\n"
        f"New Flat Beam Layout Design: {'Created (Top View)' if layout_created else 'Skipped'}\n"
        f"Output Folder:\n{out_dir}"
    )


# ---------------------------------------------------------------------------
# 1. Main Smart Beam BOM & Drawings Dialog
# ---------------------------------------------------------------------------

class _InputChangedHandler(adsk.core.InputChangedEventHandler):
    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: Any) -> None:
        try:
            changed = args.input
            inputs = args.inputs
            if changed.id == "sel_mode_drop":
                sel_inp = adsk.core.SelectionCommandInput.cast(inputs.itemById("body_sel"))
                if sel_inp and changed.selectedItem:
                    sel_inp.clearSelection()
                    _apply_selection_filters(sel_inp, changed.selectedItem.name)
                _update_selection_status(inputs)
            elif changed.id in ("body_sel", "include_hidden_chk"):
                _update_selection_status(inputs)
            elif changed.id == "browse_out_btn":
                dlg = ui.createFolderDialog()
                dlg.title = "Select Output Folder for BOM & Shop Drawings"
                if dlg.showDialog() == adsk.core.DialogResults.DialogOK:
                    inputs.itemById("out_dir_str").value = dlg.folder
            elif changed.id == "browse_snap_btn":
                dlg = ui.createFileDialog()
                dlg.title = "Select Prior Project Snapshot (.json) for Revision Diff"
                dlg.filter = "JSON Snapshot (*.json)"
                if dlg.showDialog() == adsk.core.DialogResults.DialogOK:
                    inputs.itemById("prior_snap_str").value = dlg.filename
            elif changed.id == "use_rough_chk":
                allow_inp = inputs.itemById("rough_allow_val")
                if allow_inp:
                    allow_inp.isEnabled = changed.value
            elif changed.id == "filter_beams_chk":
                ar_inp = inputs.itemById("aspect_ratio_val")
                if ar_inp:
                    ar_inp.isEnabled = changed.value
            elif changed.id == "create_layout_chk":
                for cid in ("layout_unique_chk", "color_code_drop"):
                    ctrl = inputs.itemById(cid)
                    if ctrl:
                        ctrl.isEnabled = changed.value
        except Exception:
            if ui:
                ui.messageBox(f"Dialog update error:\n{traceback.format_exc()}")


class _CommandExecuteHandler(adsk.core.CommandEventHandler):
    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: Any) -> None:
        try:
            inputs = args.command.commandInputs
            design = adsk.fusion.Design.cast(app.activeProduct)
            if not design:
                ui.messageBox("Please open a Fusion 360 Design document before running Smart Beam BOM.")
                return

            cfg = _load_config()

            proj_name = inputs.itemById("project_name_str").value.strip()
            cfg.project_name = proj_name or app.activeDocument.name or "BeamProject"
            cfg.output_base_dir = inputs.itemById("out_dir_str").value.strip()
            cfg.currency = inputs.itemById("currency_str").value.strip() or "NIS"
            cfg.include_hidden_bodies = bool(inputs.itemById("include_hidden_chk").value)

            unit_drop = adsk.core.DropDownCommandInput.cast(inputs.itemById("unit_sys_drop"))
            if unit_drop and unit_drop.selectedItem:
                cfg.unit_system = "imperial" if "Imperial" in unit_drop.selectedItem.name else "metric"

            cfg.filter_beams_only = bool(inputs.itemById("filter_beams_chk").value)
            ar_val = float(inputs.itemById("aspect_ratio_val").value)
            cfg.min_aspect_ratio_width = ar_val
            cfg.min_aspect_ratio_thickness = ar_val
            cfg.use_rough_length = bool(inputs.itemById("use_rough_chk").value)
            cfg.rough_length_allowance_mm = float(inputs.itemById("rough_allow_val").value)
            cfg.use_snapping = bool(inputs.itemById("use_snap_chk").value)
            cfg.snap_interval_mm = float(inputs.itemById("snap_interval_val").value)
            cfg.saw_stop_block_sort = bool(inputs.itemById("stop_block_chk").value)

            kerf_mm = float(inputs.itemById("saw_kerf_val").value)
            cfg.default_saw_kerf_mm = kerf_mm
            cfg.custom_stock_lengths_str = inputs.itemById("custom_stock_str").value.strip()
            cfg.enable_sheet_nesting = bool(inputs.itemById("sheet_nest_chk").value)

            pine_price = float(inputs.itemById("pine_price_val").value)
            steel_price = float(inputs.itemById("steel_price_val").value)
            alu_price = float(inputs.itemById("alu_price_val").value)
            for _, spec in cfg.materials.items():
                spec.saw_kerf_mm = kerf_mm
            if "Pine" in cfg.materials:
                cfg.materials["Pine"].unit_price = pine_price
            if "Steel" in cfg.materials:
                cfg.materials["Steel"].unit_price = steel_price
            if "Aluminum" in cfg.materials:
                cfg.materials["Aluminum"].unit_price = alu_price

            cfg.create_fusion_flat_layout = bool(inputs.itemById("create_layout_chk").value)
            cfg.layout_unique_only = bool(inputs.itemById("layout_unique_chk").value)
            color_drop = adsk.core.DropDownCommandInput.cast(inputs.itemById("color_code_drop"))
            if color_drop and color_drop.selectedItem:
                sel_c = color_drop.selectedItem.name.lower()
                cfg.color_code_flat_layout = "material" if "material" in sel_c else ("length" if "length" in sel_c else "none")
            cfg.auto_open_output_folder = bool(inputs.itemById("auto_open_chk").value)

            cfg.export_xlsx = bool(inputs.itemById("exp_xlsx_chk").value)
            cfg.export_csv = bool(inputs.itemById("exp_csv_chk").value)
            cfg.export_pdf = bool(inputs.itemById("exp_pdf_chk").value)
            cfg.export_svg = bool(inputs.itemById("exp_svg_chk").value)
            cfg.export_po = bool(inputs.itemById("exp_po_chk").value)
            cfg.export_dxf = bool(inputs.itemById("exp_dxf_chk").value)
            cfg.prior_snapshot_path = inputs.itemById("prior_snap_str").value.strip()

            try:
                cfg.save(default_settings_path())
            except Exception:
                pass

            sel_inp = adsk.core.SelectionCommandInput.cast(inputs.itemById("body_sel"))
            selected_entities = [sel_inp.selection(i).entity for i in range(sel_inp.selectionCount)] if sel_inp else []

            raw_bodies = extract_bodies_from_active_design(
                design,
                cfg,
                selected_entities=selected_entities if selected_entities else None,
            )
            if not raw_bodies:
                ui.messageBox("No solid bodies or components found to analyze.")
                return

            result = run_pipeline(raw_bodies, cfg, cad_source="fusion", export_to_disk=True)
            if not result.groups:
                ui.messageBox(
                    f"Analyzed {len(raw_bodies)} solid(s), but none matched the active beam aspect-ratio filter "
                    f"(L/b >= {cfg.min_aspect_ratio_width:g}). Uncheck 'Filter Beams Only' to include all bodies."
                )
                return

            layout_created = False
            if cfg.create_fusion_flat_layout:
                new_doc = create_flat_layout_document(app, result, cfg)
                layout_created = new_doc is not None

            out_dir = result.exported_files.get("output_dir", cfg.get_output_root())
            if cfg.auto_open_output_folder:
                _open_folder_in_os(out_dir)

            ui.messageBox(_format_completion_summary(result, cfg, layout_created), "Smart Beam BOM & Shop Drawings")

        except Exception:
            if ui:
                ui.messageBox(f"Smart Beam BOM failed:\n{traceback.format_exc()}")


class _CommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: Any) -> None:
        try:
            cmd = args.command
            cmd.setDialogInitialSize(480, 600)
            inputs = cmd.commandInputs
            cfg = _load_config()

            try:
                default_proj = app.activeDocument.name
            except Exception:
                default_proj = cfg.project_name

            # --- TAB 1: Beam Analysis ---
            tab1 = inputs.addTabCommandInput("tab_general", "Beam Analysis").children
            tab1.addStringValueInput("project_name_str", "Project Name", default_proj or "BeamProject")

            unit_drop = tab1.addDropDownCommandInput(
                "unit_sys_drop", "Unit System", adsk.core.DropDownStyles.TextListDropDownStyle
            )
            unit_drop.listItems.add("Metric (mm / m / kg)", cfg.unit_system != "imperial", "")
            unit_drop.listItems.add("Imperial (in / ft / lb)", cfg.unit_system == "imperial", "")

            mode_drop = tab1.addDropDownCommandInput(
                "sel_mode_drop", "Selection Filter", adsk.core.DropDownStyles.TextListDropDownStyle
            )
            mode_drop.listItems.add("Assemblies / Components (Recursive)", True, "")
            mode_drop.listItems.add("Assemblies & Bodies (Mixed)", False, "")
            mode_drop.listItems.add("Bodies Only", False, "")

            sel_inp = tab1.addSelectionInput(
                "body_sel",
                "Select Assembly / Beams",
                "Click an assembly (all sub-components auto-included) or leave empty for entire design",
            )
            _apply_selection_filters(sel_inp, "Assemblies / Components (Recursive)")
            sel_inp.setSelectionLimits(0)

            tab1.addTextBoxCommandInput("sel_status_txt", "", "", 2, True)
            tab1.addBoolValueInput("include_hidden_chk", "Include Hidden Bodies", True, "", cfg.include_hidden_bodies)
            _update_selection_status(inputs)

            tab1.addBoolValueInput("filter_beams_chk", "Filter Beams Only (Aspect Ratio)", True, "", cfg.filter_beams_only)
            ar_inp = tab1.addFloatSpinnerCommandInput(
                "aspect_ratio_val", "Min Aspect Ratio (L/b & L/a)", "", 1.0, 20.0, 0.5, cfg.min_aspect_ratio_width
            )
            ar_inp.isEnabled = cfg.filter_beams_only

            tab1.addBoolValueInput("use_rough_chk", "Use Rough Stock Length (vs. Net)", True, "", cfg.use_rough_length)
            ra_inp = tab1.addFloatSpinnerCommandInput(
                "rough_allow_val", "Rough Length Allowance (mm)", "", 0.0, 200.0, 5.0, cfg.rough_length_allowance_mm
            )
            ra_inp.isEnabled = cfg.use_rough_length

            tab1.addBoolValueInput("use_snap_chk", "Smart Snap Section Sizes", True, "", cfg.use_snapping)
            tab1.addFloatSpinnerCommandInput(
                "snap_interval_val", "Snap Increment (mm)", "", 0.5, 50.0, 0.5, cfg.snap_interval_mm
            )
            tab1.addBoolValueInput("stop_block_chk", "Saw Stop-Block Sort Mode", True, "", cfg.saw_stop_block_sort)

            # --- TAB 2: Flat Layout & Exports ---
            tab2 = inputs.addTabCommandInput("tab_exports", "Layout & Exports").children
            tab2.addBoolValueInput(
                "create_layout_chk", "Create New Fusion Design (Flat Horizontal)", True, "", cfg.create_fusion_flat_layout
            )
            uniq_inp = tab2.addBoolValueInput(
                "layout_unique_chk", "Unique Beams Only with Qty Label", True, "", cfg.layout_unique_only
            )
            uniq_inp.isEnabled = cfg.create_fusion_flat_layout

            color_drop = tab2.addDropDownCommandInput(
                "color_code_drop", "Color-Code Flat Layout", adsk.core.DropDownStyles.TextListDropDownStyle
            )
            color_drop.listItems.add("By Material", cfg.color_code_flat_layout == "material", "")
            color_drop.listItems.add("By Cut Length", cfg.color_code_flat_layout == "length", "")
            color_drop.listItems.add("None", cfg.color_code_flat_layout not in ("material", "length"), "")
            color_drop.isEnabled = cfg.create_fusion_flat_layout

            tab2.addBoolValueInput("exp_xlsx_chk", "Excel Workbook (.xlsx with live formulas)", True, "", cfg.export_xlsx)
            tab2.addBoolValueInput("exp_csv_chk", "Cut List (.csv)", True, "", cfg.export_csv)
            tab2.addBoolValueInput("exp_pdf_chk", "Workshop Shop Packet (.pdf)", True, "", cfg.export_pdf)
            tab2.addBoolValueInput("exp_svg_chk", "Vector Drawings, Map, 2D Sheets & QR Tags (.svg)", True, "", cfg.export_svg)
            tab2.addBoolValueInput("exp_po_chk", "Supplier Purchase Order (.csv & .pdf)", True, "", cfg.export_po)
            tab2.addBoolValueInput("exp_dxf_chk", "1:1 CNC CAD Profiles (.dxf)", True, "", cfg.export_dxf)
            tab2.addBoolValueInput("sheet_nest_chk", "Enable 2D Sheet Goods Nesting (Plywood/MDF)", True, "", cfg.enable_sheet_nesting)
            tab2.addBoolValueInput("auto_open_chk", "Auto-Open Output Folder When Finished", True, "", cfg.auto_open_output_folder)

            tab2.addStringValueInput("out_dir_str", "Output Folder", cfg.get_output_root())
            tab2.addBoolValueInput("browse_out_btn", "Browse Output Folder...", False, "", False)

            # --- TAB 3: Stock, Pricing & Diff ---
            tab3 = inputs.addTabCommandInput("tab_pricing", "Stock, Pricing & Diff").children
            tab3.addStringValueInput("currency_str", "Currency", cfg.currency)
            tab3.addFloatSpinnerCommandInput("saw_kerf_val", "Saw Kerf (mm)", "", 0.0, 15.0, 0.5, cfg.default_saw_kerf_mm)
            tab3.addStringValueInput(
                "custom_stock_str",
                "Custom Stock Lengths (optional)",
                cfg.custom_stock_lengths_str,
            )
            tab3.addFloatSpinnerCommandInput(
                "pine_price_val", "Pine Price (/m3)", "", 0.0, 50000.0, 50.0, cfg.materials["Pine"].unit_price
            )
            tab3.addFloatSpinnerCommandInput(
                "steel_price_val", "Steel Price (/kg)", "", 0.0, 5000.0, 0.5, cfg.materials["Steel"].unit_price
            )
            tab3.addFloatSpinnerCommandInput(
                "alu_price_val", "Aluminum Price (/kg)", "", 0.0, 5000.0, 0.5, cfg.materials["Aluminum"].unit_price
            )
            tab3.addStringValueInput("prior_snap_str", "Prior Snapshot (.json)", cfg.prior_snapshot_path)
            tab3.addBoolValueInput("browse_snap_btn", "Browse Prior Snapshot...", False, "", False)

            on_changed = _InputChangedHandler()
            cmd.inputChanged.add(on_changed)
            handlers.append(on_changed)

            on_exec = _CommandExecuteHandler()
            cmd.execute.add(on_exec)
            handlers.append(on_exec)
        except Exception:
            if ui:
                ui.messageBox(f"Failed to create Smart Beam BOM dialog:\n{traceback.format_exc()}")


# ---------------------------------------------------------------------------
# 2. Dedicated Ribbon Quick Actions (Quick Export, Flatten Only, Diff, Settings, Update)
# ---------------------------------------------------------------------------

class _QuickExportExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args: Any) -> None:
        try:
            design = adsk.fusion.Design.cast(app.activeProduct)
            if not design:
                ui.messageBox("Open a Fusion 360 Design first.")
                return
            cfg = _load_config()
            try:
                cfg.project_name = app.activeDocument.name or cfg.project_name
            except Exception:
                pass
            raw_bodies = extract_bodies_from_active_design(design, cfg)
            if not raw_bodies:
                ui.messageBox("No solid bodies found in the active design.")
                return
            result = run_pipeline(raw_bodies, cfg, cad_source="fusion", export_to_disk=True)
            out_dir = result.exported_files.get("output_dir", cfg.get_output_root())
            if cfg.auto_open_output_folder:
                _open_folder_in_os(out_dir)
            ui.messageBox(_format_completion_summary(result, cfg, layout_created=False), "Quick BOM Export Complete")
        except Exception:
            if ui:
                ui.messageBox(f"Quick Export failed:\n{traceback.format_exc()}")


class _FlattenOnlyExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args: Any) -> None:
        try:
            design = adsk.fusion.Design.cast(app.activeProduct)
            if not design:
                ui.messageBox("Open a Fusion 360 Design first.")
                return
            cfg = _load_config()
            try:
                cfg.project_name = app.activeDocument.name or cfg.project_name
            except Exception:
                pass
            raw_bodies = extract_bodies_from_active_design(design, cfg)
            if not raw_bodies:
                ui.messageBox("No solid bodies found to flatten.")
                return
            result = run_pipeline(raw_bodies, cfg, cad_source="fusion", export_to_disk=False)
            if not result.groups:
                ui.messageBox("No matching beams found to flatten.")
                return
            new_doc = create_flat_layout_document(app, result, cfg)
            if new_doc:
                ui.messageBox(
                    f"Created Flat Horizontal Beam Layout with {result.total_unique_groups} unique beam(s) "
                    f"({result.total_beam_count} total) — Top View ready!",
                    "Flatten Beams (3D Layout)",
                )
        except Exception:
            if ui:
                ui.messageBox(f"Flatten Beams failed:\n{traceback.format_exc()}")


class _DiffExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args: Any) -> None:
        try:
            design = adsk.fusion.Design.cast(app.activeProduct)
            if not design:
                ui.messageBox("Open a Fusion 360 Design first.")
                return
            dlg = ui.createFileDialog()
            dlg.title = "Select Prior Project Snapshot (.json) to Compare Against"
            dlg.filter = "JSON Snapshot (*.json)"
            if dlg.showDialog() != adsk.core.DialogResults.DialogOK:
                return
            cfg = _load_config()
            cfg.prior_snapshot_path = dlg.filename
            raw_bodies = extract_bodies_from_active_design(design, cfg)
            if not raw_bodies:
                ui.messageBox("No solid bodies found in the active design.")
                return
            result = run_pipeline(raw_bodies, cfg, cad_source="fusion", export_to_disk=False)
            rd = result.revision_diff
            lines = [
                f"Revision Delta vs. {rd.prior_project_name} ({rd.prior_timestamp})",
                f"Added: {len(rd.added)} | Modified: {len(rd.modified)} | Removed: {len(rd.removed)} | Unchanged: {rd.unchanged_count}",
                "",
            ]
            for item in (rd.added + rd.modified + rd.removed)[:20]:
                lines.append(f"[{item.status}] {item.part_id} {item.part_name}: {item.summary}")
            if not (rd.added or rd.modified or rd.removed):
                lines.append("No differences detected — BOM matches the prior snapshot!")
            ui.messageBox("\n".join(lines), "Revision Delta Check")
        except Exception:
            if ui:
                ui.messageBox(f"Revision Diff failed:\n{traceback.format_exc()}")


class _SettingsExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args: Any) -> None:
        try:
            inputs = args.command.commandInputs
            cfg = _load_config()
            u_drop = adsk.core.DropDownCommandInput.cast(inputs.itemById("set_unit_drop"))
            if u_drop and u_drop.selectedItem:
                cfg.unit_system = "imperial" if "Imperial" in u_drop.selectedItem.name else "metric"
            cfg.currency = inputs.itemById("set_currency_str").value.strip() or "NIS"
            cfg.default_saw_kerf_mm = float(inputs.itemById("set_kerf_val").value)
            cfg.custom_stock_lengths_str = inputs.itemById("set_stock_str").value.strip()
            cfg.enable_sheet_nesting = bool(inputs.itemById("set_sheet_chk").value)
            cfg.sheet_length_mm = float(inputs.itemById("set_sh_l_val").value)
            cfg.sheet_width_mm = float(inputs.itemById("set_sh_w_val").value)
            cfg.auto_open_output_folder = bool(inputs.itemById("set_open_chk").value)
            c_drop = adsk.core.DropDownCommandInput.cast(inputs.itemById("set_color_drop"))
            if c_drop and c_drop.selectedItem:
                sel_c = c_drop.selectedItem.name.lower()
                cfg.color_code_flat_layout = "material" if "material" in sel_c else ("length" if "length" in sel_c else "none")
            cfg.save(default_settings_path())
            ui.messageBox("Smart Beam BOM settings saved!", "Units, Stock & Pricing")
        except Exception:
            if ui:
                ui.messageBox(f"Failed to save settings:\n{traceback.format_exc()}")


class _SettingsCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def notify(self, args: Any) -> None:
        try:
            cmd = args.command
            inputs = cmd.commandInputs
            cfg = _load_config()
            u_drop = inputs.addDropDownCommandInput("set_unit_drop", "Unit System", adsk.core.DropDownStyles.TextListDropDownStyle)
            u_drop.listItems.add("Metric (mm / m / kg)", cfg.unit_system != "imperial", "")
            u_drop.listItems.add("Imperial (in / ft / lb)", cfg.unit_system == "imperial", "")
            inputs.addStringValueInput("set_currency_str", "Currency", cfg.currency)
            inputs.addFloatSpinnerCommandInput("set_kerf_val", "Saw Kerf (mm)", "", 0.0, 15.0, 0.5, cfg.default_saw_kerf_mm)
            inputs.addStringValueInput("set_stock_str", "Custom Stock Lengths (e.g. 2400,3000,4800 or 8ft,10ft,12ft)", cfg.custom_stock_lengths_str)
            inputs.addBoolValueInput("set_sheet_chk", "Enable 2D Sheet Goods Nesting", True, "", cfg.enable_sheet_nesting)
            inputs.addFloatSpinnerCommandInput("set_sh_l_val", "Sheet Length (mm)", "", 600.0, 4000.0, 20.0, cfg.sheet_length_mm)
            inputs.addFloatSpinnerCommandInput("set_sh_w_val", "Sheet Width (mm)", "", 400.0, 2500.0, 20.0, cfg.sheet_width_mm)
            c_drop = inputs.addDropDownCommandInput("set_color_drop", "Flat Layout Color-Coding", adsk.core.DropDownStyles.TextListDropDownStyle)
            c_drop.listItems.add("By Material", cfg.color_code_flat_layout == "material", "")
            c_drop.listItems.add("By Cut Length", cfg.color_code_flat_layout == "length", "")
            c_drop.listItems.add("None", cfg.color_code_flat_layout not in ("material", "length"), "")
            inputs.addBoolValueInput("set_open_chk", "Auto-Open Output Folder", True, "", cfg.auto_open_output_folder)
            ex = _SettingsExecuteHandler()
            cmd.execute.add(ex)
            handlers.append(ex)
        except Exception:
            if ui:
                ui.messageBox(f"Settings dialog error:\n{traceback.format_exc()}")


class _UpdateCheckExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args: Any) -> None:
        try:
            req = urllib.request.Request(
                GITHUB_RELEASES_API,
                headers={"User-Agent": f"SmartBeamBOM/{__version__}"},
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            latest_tag = str(data.get("tag_name", "")).lstrip("vV")
            html_url = str(data.get("html_url", GITHUB_RELEASES_WEB))
            if latest_tag and latest_tag != __version__:
                ui.messageBox(
                    f"A new version of Smart Beam BOM is available!\n\n"
                    f"Installed: v{__version__}\n"
                    f"Latest:    v{latest_tag}\n\n"
                    f"Download / 1-line update:\n{html_url}",
                    "Smart Beam BOM Update Available",
                )
            else:
                ui.messageBox(
                    f"You are running the latest version (v{__version__})!\n\n{GITHUB_RELEASES_WEB}",
                    "Smart Beam BOM is Up to Date",
                )
        except Exception as exc:
            ui.messageBox(
                f"Could not reach GitHub right now ({exc}).\n\n"
                f"Current version: v{__version__}\nCheck manually at:\n{GITHUB_RELEASES_WEB}",
                "Check for Updates",
            )


class _SimpleTriggerCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def __init__(self, exec_cls: Any) -> None:
        super().__init__()
        self._exec_cls = exec_cls

    def notify(self, args: Any) -> None:
        ex = self._exec_cls()
        args.command.execute.add(ex)
        handlers.append(ex)


# ---------------------------------------------------------------------------
# 3. Add-In Lifecycle: Build Dedicated 'SMART BEAM' Ribbon Tab + 4 Panels
# ---------------------------------------------------------------------------

def _register_btn(cmd_id: str, name: str, tooltip: str, icon_name: str, created_handler: Any) -> Any:
    cmd_def = ui.commandDefinitions.itemById(cmd_id)
    if cmd_def:
        cmd_def.deleteMe()
    cmd_def = ui.commandDefinitions.addButtonDefinition(cmd_id, name, tooltip, _res_dir(icon_name))
    cmd_def.commandCreated.add(created_handler)
    handlers.append(created_handler)
    return cmd_def


def _add_promoted(panel: Any, cmd_def: Any) -> None:
    if not panel or not cmd_def:
        return
    ctrl = panel.controls.itemById(cmd_def.id)
    if not ctrl:
        ctrl = panel.controls.addCommand(cmd_def)
    ctrl.isPromoted = True
    ctrl.isPromotedByDefault = True


def run(context: Any) -> None:
    global app, ui
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface

        # 1. Register all 6 commands with custom crisp icons
        c_main = _register_btn(
            CMD_MAIN_ID,
            "Smart Beam BOM\n& Drawings",
            "Full Smart Beam BOM dialog: Cut-List, Flat Horizontal Layout, 1D & 2D Nesting, Weight/CoG, PDF/SVG/DXF/PO.",
            "bom",
            _CommandCreatedHandler(),
        )
        c_quick = _register_btn(
            CMD_QUICK_ID,
            "Quick Export\n(Saved Settings)",
            "1-click export of the entire active design using your saved Smart Beam BOM preferences.",
            "quick_export",
            _SimpleTriggerCreatedHandler(_QuickExportExecuteHandler),
        )
        c_flat = _register_btn(
            CMD_FLATTEN_ID,
            "Flatten Beams\n(3D Layout)",
            "Create a new color-coded Fusion Design with every beam laid flat on its wide side & horizontal + end callouts.",
            "flatten",
            _SimpleTriggerCreatedHandler(_FlattenOnlyExecuteHandler),
        )
        c_diff = _register_btn(
            CMD_DIFF_ID,
            "Revision Delta\nCheck",
            "Compare the active design against a prior project_snapshot.json to flag Added, Modified, and Removed beams.",
            "diff",
            _SimpleTriggerCreatedHandler(_DiffExecuteHandler),
        )
        c_settings = _register_btn(
            CMD_SETTINGS_ID,
            "Units, Stock\n& Pricing",
            "Configure Metric/Imperial units, custom supplier stock lengths, 2D sheet dimensions, and flat layout colors.",
            "settings",
            _SettingsCreatedHandler(),
        )
        c_update = _register_btn(
            CMD_UPDATE_ID,
            "Check for\nUpdates",
            "Check GitHub for a newer release of Smart Beam BOM.",
            "update",
            _SimpleTriggerCreatedHandler(_UpdateCheckExecuteHandler),
        )

        # 2. Build dedicated top-level 'SMART BEAM' Ribbon Tab in the Design Workspace!
        design_ws = ui.workspaces.itemById("FusionSolidEnvironment")
        if design_ws:
            ribbon_tab = design_ws.toolbarTabs.itemById(TAB_ID)
            if not ribbon_tab:
                ribbon_tab = design_ws.toolbarTabs.add(TAB_ID, TAB_NAME)

            p_exp = ribbon_tab.toolbarPanels.itemById(PANEL_EXPORT_ID) or ribbon_tab.toolbarPanels.add(PANEL_EXPORT_ID, "BOM & EXPORT")
            _add_promoted(p_exp, c_main)
            _add_promoted(p_exp, c_quick)

            p_flat = ribbon_tab.toolbarPanels.itemById(PANEL_FLAT_ID) or ribbon_tab.toolbarPanels.add(PANEL_FLAT_ID, "FLAT LAYOUT")
            _add_promoted(p_flat, c_flat)

            p_diff = ribbon_tab.toolbarPanels.itemById(PANEL_DIFF_ID) or ribbon_tab.toolbarPanels.add(PANEL_DIFF_ID, "REVISION DIFF")
            _add_promoted(p_diff, c_diff)

            p_tools = ribbon_tab.toolbarPanels.itemById(PANEL_TOOLS_ID) or ribbon_tab.toolbarPanels.add(PANEL_TOOLS_ID, "TOOLS & UPDATES")
            _add_promoted(p_tools, c_settings)
            _add_promoted(p_tools, c_update)

    except Exception:
        if ui:
            ui.messageBox(f"Smart Beam BOM failed to start:\n{traceback.format_exc()}")


def stop(context: Any) -> None:
    try:
        design_ws = ui.workspaces.itemById("FusionSolidEnvironment") if ui else None
        if design_ws:
            ribbon_tab = design_ws.toolbarTabs.itemById(TAB_ID)
            if ribbon_tab:
                for pid in ALL_PANEL_IDS:
                    panel = ribbon_tab.toolbarPanels.itemById(pid)
                    if panel:
                        panel.deleteMe()
                ribbon_tab.deleteMe()

        # Also clean up legacy Utilities button if upgrading from v2.0-v2.2
        legacy_panel = ui.allToolbarPanels.itemById("SolidScriptsAddinsPanel") if ui else None
        if legacy_panel:
            old_btn = legacy_panel.controls.itemById(CMD_MAIN_ID)
            if old_btn:
                old_btn.deleteMe()

        if ui:
            for cid in ALL_CMD_IDS:
                cmd_def = ui.commandDefinitions.itemById(cid)
                if cmd_def:
                    cmd_def.deleteMe()
        handlers.clear()
    except Exception:
        if ui:
            ui.messageBox(f"Smart Beam BOM failed to stop:\n{traceback.format_exc()}")
