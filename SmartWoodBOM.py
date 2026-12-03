"""Autodesk Fusion 360 Add-In: Smart Beam Cut-List, Weight/Cost Estimator & Shop-Drawing Generator (v2.0).

Thin UI & lifecycle adapter wired directly into the CAD-agnostic `beam_bom` Core Engine.
"""

from __future__ import annotations

import os
import sys
import traceback
from typing import Any, List

# Ensure local add-in folder is on sys.path before importing beam_bom
_ADDIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _ADDIN_DIR not in sys.path:
    sys.path.insert(0, _ADDIN_DIR)

import adsk.core  # type: ignore
import adsk.fusion  # type: ignore

from beam_bom.adapters.fusion_adapter import (
    collect_target_bodies,
    extract_bodies_from_active_design,
)
from beam_bom.adapters.fusion_layout import create_flat_layout_document
from beam_bom.config import BOMConfig, default_settings_path
from beam_bom.pipeline import run_pipeline

# Global UI state
app: Any = None
ui: Any = None
handlers: List[Any] = []

CMD_ID = "SmartWoodBOM_v2_Btn"
CMD_NAME = "Smart Beam BOM & Drawings"
CMD_TOOLTIP = (
    "Generate Beam Cut-List (Excel/CSV), True Weight & CoG, 1D Stock Nesting, "
    "Flat Horizontal Layout Design, Workshop PDF/SVG Packet, Supplier PO & 1:1 DXF."
)


def _load_config() -> BOMConfig:
    return BOMConfig.load(default_settings_path())


def _apply_selection_filters(sel_inp: Any, mode_name: str) -> None:
    sel_inp.clearSelectionFilter()
    if mode_name == "Assemblies / Components (Recursive)":
        sel_inp.addSelectionFilter("Occurrences")
        sel_inp.addSelectionFilter("RootComponents")
    elif mode_name == "Bodies Only":
        sel_inp.addSelectionFilter("SolidBodies")
    else:
        # Mixed: clicking an assembly in Browser grabs all nested components; clicking a body grabs that body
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
                is_rough = changed.value
                allow_inp = inputs.itemById("rough_allow_val")
                if allow_inp:
                    allow_inp.isEnabled = is_rough
            elif changed.id == "filter_beams_chk":
                is_flt = changed.value
                ar_inp = inputs.itemById("aspect_ratio_val")
                if ar_inp:
                    ar_inp.isEnabled = is_flt
            elif changed.id == "create_layout_chk":
                uniq_inp = inputs.itemById("layout_unique_chk")
                if uniq_inp:
                    uniq_inp.isEnabled = changed.value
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

            # Read Project & Scope inputs
            proj_name = inputs.itemById("project_name_str").value.strip()
            cfg.project_name = proj_name or app.activeDocument.name or "BeamProject"
            cfg.output_base_dir = inputs.itemById("out_dir_str").value.strip()
            cfg.currency = inputs.itemById("currency_str").value.strip() or "NIS"
            cfg.include_hidden_bodies = bool(inputs.itemById("include_hidden_chk").value)

            # Beam detection & rounding
            cfg.filter_beams_only = bool(inputs.itemById("filter_beams_chk").value)
            ar_val = float(inputs.itemById("aspect_ratio_val").value)
            cfg.min_aspect_ratio_width = ar_val
            cfg.min_aspect_ratio_thickness = ar_val
            cfg.use_rough_length = bool(inputs.itemById("use_rough_chk").value)
            cfg.rough_length_allowance_mm = float(inputs.itemById("rough_allow_val").value)
            cfg.use_snapping = bool(inputs.itemById("use_snap_chk").value)
            cfg.snap_interval_mm = float(inputs.itemById("snap_interval_val").value)
            cfg.saw_stop_block_sort = bool(inputs.itemById("stop_block_chk").value)

            # Saw kerf & pricing quick overrides
            kerf_mm = float(inputs.itemById("saw_kerf_val").value)
            cfg.default_saw_kerf_mm = kerf_mm
            pine_price = float(inputs.itemById("pine_price_val").value)
            steel_price = float(inputs.itemById("steel_price_val").value)
            alu_price = float(inputs.itemById("alu_price_val").value)
            for mname, spec in cfg.materials.items():
                spec.saw_kerf_mm = kerf_mm
            if "Pine" in cfg.materials:
                cfg.materials["Pine"].unit_price = pine_price
            if "Steel" in cfg.materials:
                cfg.materials["Steel"].unit_price = steel_price
            if "Aluminum" in cfg.materials:
                cfg.materials["Aluminum"].unit_price = alu_price

            # Layout & Export toggles
            cfg.create_fusion_flat_layout = bool(inputs.itemById("create_layout_chk").value)
            cfg.layout_unique_only = bool(inputs.itemById("layout_unique_chk").value)
            cfg.export_xlsx = bool(inputs.itemById("exp_xlsx_chk").value)
            cfg.export_csv = bool(inputs.itemById("exp_csv_chk").value)
            cfg.export_pdf = bool(inputs.itemById("exp_pdf_chk").value)
            cfg.export_svg = bool(inputs.itemById("exp_svg_chk").value)
            cfg.export_po = bool(inputs.itemById("exp_po_chk").value)
            cfg.export_dxf = bool(inputs.itemById("exp_dxf_chk").value)
            cfg.prior_snapshot_path = inputs.itemById("prior_snap_str").value.strip()

            # Persist settings for next run
            try:
                cfg.save(default_settings_path())
            except Exception:
                pass

            # Optional explicit entity selection
            sel_inp = adsk.core.SelectionCommandInput.cast(inputs.itemById("body_sel"))
            selected_entities = [sel_inp.selection(i).entity for i in range(sel_inp.selectionCount)] if sel_inp else []

            # 1. Extract CAD-agnostic B-Rep geometry via Fusion Adapter
            raw_bodies = extract_bodies_from_active_design(
                design,
                cfg,
                selected_entities=selected_entities if selected_entities else None,
            )
            if not raw_bodies:
                ui.messageBox("No solid bodies or components found to analyze.")
                return

            # 2. Run Shared Core Engine + Multi-Format Export Suite
            result = run_pipeline(raw_bodies, cfg, cad_source="fusion", export_to_disk=True)
            if not result.groups:
                ui.messageBox(
                    f"Analyzed {len(raw_bodies)} solid(s), but none matched the active beam aspect-ratio filter "
                    f"(L/b >= {cfg.min_aspect_ratio_width:g}). Uncheck 'Filter Beams Only' to include all bodies."
                )
                return

            # 3. Create New Fusion Design with all beams laid flat & horizontal + end callouts
            layout_created = False
            if cfg.create_fusion_flat_layout:
                new_doc = create_flat_layout_document(app, result, cfg)
                layout_created = new_doc is not None

            # 4. Present crisp completion summary
            out_dir = result.exported_files.get("output_dir", cfg.get_output_root())
            partial_count = sum(1 for g in result.groups if g.has_partial_end_feature)
            lh_rh_count = sum(1 for g in result.groups if g.handedness in ("LH", "RH"))
            diff_line = ""
            if result.revision_diff.has_prior:
                rd = result.revision_diff
                diff_line = (
                    f"\nRevision Diff: +{len(rd.added)} Added | "
                    f"~{len(rd.modified)} Modified | -{len(rd.removed)} Removed"
                )

            msg = (
                f"Smart Beam BOM v2.0 Complete!\n\n"
                f"Project: {result.project_name}\n"
                f"Beams: {result.total_beam_count} total ({result.total_unique_groups} unique types)\n"
                f"Chiral (LH/RH) Groups: {lh_rh_count} | Partial End Angles/Radii: {partial_count} groups\n"
                f"Total Assembly Weight: {result.total_assembly_weight_kg:.2f} kg\n"
                f"Total Coating Surface Area: {result.total_surface_area_m2:.2f} m2\n"
                f"Stock Bars to Buy: {result.nesting.total_bars} (Waste: {result.nesting.overall_waste_pct:.1f}%)\n"
                f"Net Cost: {result.total_net_cost:,.2f} {result.currency} | "
                f"Gross Purchase: {result.total_purchase_cost:,.2f} {result.currency}"
                f"{diff_line}\n\n"
                f"New Flat Beam Layout Design: {'Created (Top View)' if layout_created else 'Skipped'}\n"
                f"Output Folder:\n{out_dir}"
            )
            ui.messageBox(msg, "Smart Beam BOM & Shop Drawings")

        except Exception:
            if ui:
                ui.messageBox(f"Smart Beam BOM failed:\n{traceback.format_exc()}")


class _CommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: Any) -> None:
        try:
            cmd = args.command
            cmd.setDialogInitialSize(460, 560)
            inputs = cmd.commandInputs
            cfg = _load_config()

            default_proj = ""
            try:
                default_proj = app.activeDocument.name
            except Exception:
                default_proj = cfg.project_name

            # --- TAB 1: General & Beam Analysis ---
            tab1 = inputs.addTabCommandInput("tab_general", "Beam Analysis").children
            tab1.addStringValueInput("project_name_str", "Project Name", default_proj or "BeamProject")

            mode_drop = tab1.addDropDownCommandInput(
                "sel_mode_drop",
                "Selection Filter",
                adsk.core.DropDownStyles.TextListDropDownStyle,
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

            # --- TAB 2: New Flat Layout & Exports ---
            tab2 = inputs.addTabCommandInput("tab_exports", "Layout & Exports").children
            tab2.addBoolValueInput(
                "create_layout_chk",
                "Create New Fusion Design (Flat Horizontal)",
                True,
                "",
                cfg.create_fusion_flat_layout,
            )
            uniq_inp = tab2.addBoolValueInput(
                "layout_unique_chk",
                "Unique Beams Only with Qty Label",
                True,
                "",
                cfg.layout_unique_only,
            )
            uniq_inp.isEnabled = cfg.create_fusion_flat_layout

            tab2.addBoolValueInput("exp_xlsx_chk", "Excel Workbook (.xlsx with live formulas)", True, "", cfg.export_xlsx)
            tab2.addBoolValueInput("exp_csv_chk", "Cut List (.csv)", True, "", cfg.export_csv)
            tab2.addBoolValueInput("exp_pdf_chk", "Workshop Shop Packet (.pdf)", True, "", cfg.export_pdf)
            tab2.addBoolValueInput("exp_svg_chk", "Vector Drawings, Map & QR Tags (.svg)", True, "", cfg.export_svg)
            tab2.addBoolValueInput("exp_po_chk", "Supplier Purchase Order (.csv & .pdf)", True, "", cfg.export_po)
            tab2.addBoolValueInput("exp_dxf_chk", "1:1 CNC CAD Profiles (.dxf)", True, "", cfg.export_dxf)

            tab2.addStringValueInput("out_dir_str", "Output Folder", cfg.get_output_root())
            tab2.addBoolValueInput("browse_out_btn", "Browse Output Folder...", False, "", False)

            # --- TAB 3: Pricing & Revision Diff ---
            tab3 = inputs.addTabCommandInput("tab_pricing", "Pricing & Diff").children
            tab3.addStringValueInput("currency_str", "Currency", cfg.currency)
            tab3.addFloatSpinnerCommandInput("saw_kerf_val", "Saw Kerf (mm)", "", 0.0, 15.0, 0.5, cfg.default_saw_kerf_mm)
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


def run(context: Any) -> None:
    global app, ui
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface

        cmd_def = ui.commandDefinitions.itemById(CMD_ID)
        if not cmd_def:
            cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, CMD_TOOLTIP, "")

        on_created = _CommandCreatedHandler()
        cmd_def.commandCreated.add(on_created)
        handlers.append(on_created)

        target_panel = ui.allToolbarPanels.itemById("SolidScriptsAddinsPanel")
        if target_panel and not target_panel.controls.itemById(CMD_ID):
            btn = target_panel.controls.addCommand(cmd_def)
            btn.isPromoted = True
            btn.isPromotedByDefault = True
    except Exception:
        if ui:
            ui.messageBox(f"Smart Beam BOM failed to start:\n{traceback.format_exc()}")


def stop(context: Any) -> None:
    try:
        target_panel = ui.allToolbarPanels.itemById("SolidScriptsAddinsPanel")
        if target_panel:
            btn = target_panel.controls.itemById(CMD_ID)
            if btn:
                btn.deleteMe()
        cmd_def = ui.commandDefinitions.itemById(CMD_ID)
        if cmd_def:
            cmd_def.deleteMe()
        handlers.clear()
    except Exception:
        if ui:
            ui.messageBox(f"Smart Beam BOM failed to stop:\n{traceback.format_exc()}")
