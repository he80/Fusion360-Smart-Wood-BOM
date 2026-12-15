"""New Fusion 360 Design Flat-Layout Generator.

Creates a new Fusion 360 Design document ("Beam Flat Layout") and places every beam
(unique representatives with Qty labels by default, or all instances if toggled):
  - Laid FLAT on its widest planar face (b along +Y, resting at Z = 0, thickness a along +Z)
  - Long side (L) HORIZONTAL along +X
  - Stacked cleanly one beneath the other along -Y
  - Annotated via a crisp XY Sketch showing Part ID, Qty, LH/RH, Dimensions, Weight,
    CoG marker (>25 kg), and Left/Right end angles & radii ('partial') ON THE EXACT SIDE
    AND CORNER WHERE THEY APPEAR!
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from ..config import BOMConfig
from ..schema import BeamGroup, BeamOrientation, BeamRecord, EndFeature, ProjectBOMResult
from ..units import fmt_length, fmt_weight

MM_TO_CM = 0.1


def _build_world_to_flat_matrix(
    orient: BeamOrientation,
    target_x_mm: float,
    target_y_mm: float,
    target_z_mm: float,
) -> Any:
    """Build Fusion Matrix3D mapping beam's World frame -> Flat Horizontal Slot in cm.

    In World coords (cm):
      p_local = R * (p_world - origin_world)
      p_target = p_local + target_offset
    where rows of R are (x_axis_world, y_axis_world, z_axis_world).
    """
    import adsk.core  # type: ignore

    ox, oy, oz = (c * MM_TO_CM for c in orient.origin_world)
    tx, ty, tz = target_x_mm * MM_TO_CM, target_y_mm * MM_TO_CM, target_z_mm * MM_TO_CM
    ux, uy, uz = orient.x_axis_world
    vx, vy, vz = orient.y_axis_world
    wx, wy, wz = orient.z_axis_world

    # Translation component t = target - R * origin
    rx_o = ux * ox + uy * oy + uz * oz
    ry_o = vx * ox + vy * oy + vz * oz
    rz_o = wx * ox + wy * oy + wz * oz

    mat = adsk.core.Matrix3D.create()
    mat.setWithArray([
        ux, uy, uz, tx - rx_o,
        vx, vy, vz, ty - ry_o,
        wx, wy, wz, tz - rz_o,
        0.0, 0.0, 0.0, 1.0,
    ])
    return mat


def _add_sketch_label(
    sketch: Any,
    text: str,
    x_mm: float,
    y_mm: float,
    height_mm: float,
    align_right: bool = False,
) -> None:
    import adsk.core  # type: ignore

    texts = sketch.sketchTexts
    h_cm = max(0.3, height_mm * MM_TO_CM)
    est_w_cm = max(2.0, len(text) * h_cm * 0.72)
    x_cm = x_mm * MM_TO_CM
    y_cm = y_mm * MM_TO_CM

    t_input = texts.createInput2(text, h_cm)
    if align_right:
        p1 = adsk.core.Point3D.create(x_cm - est_w_cm, y_cm, 0.0)
        p2 = adsk.core.Point3D.create(x_cm, y_cm + h_cm * 1.6, 0.0)
        h_align = adsk.core.HorizontalAlignments.RightHorizontalAlignment
    else:
        p1 = adsk.core.Point3D.create(x_cm, y_cm, 0.0)
        p2 = adsk.core.Point3D.create(x_cm + est_w_cm, y_cm + h_cm * 1.6, 0.0)
        h_align = adsk.core.HorizontalAlignments.LeftHorizontalAlignment

    t_input.setAsMultiLine(
        p1,
        p2,
        h_align,
        adsk.core.VerticalAlignments.MiddleVerticalAlignment,
        0.0,
    )
    texts.add(t_input)


def _draw_end_feature_callout_in_sketch(
    sketch: Any,
    ef: EndFeature,
    y_base_mm: float,
    L_mm: float,
    b_mm: float,
    idx_offset: int,
) -> None:
    """Draw leader line + label on the exact Left/Right side and Top/Bottom corner in the XY sketch."""
    import adsk.core  # type: ignore

    lines = sketch.sketchLines
    is_left = ef.end_side == "Left"
    text_h = max(10.0, min(22.0, b_mm * 0.22))

    ax_mm = ef.anchor_x_mm
    ay_mm = y_base_mm + ef.anchor_y_mm

    if ef.corner_position == "top":
        ty_mm = y_base_mm + b_mm - text_h * (0.4 + idx_offset * 1.4)
    elif ef.corner_position == "bottom":
        ty_mm = y_base_mm + text_h * (0.4 + idx_offset * 1.4)
    else:
        ty_mm = y_base_mm + b_mm * 0.5 + idx_offset * text_h * 1.4

    gap = max(35.0, b_mm * 0.45)
    lx_mm = (-gap) if is_left else (L_mm + gap)

    p_anchor = adsk.core.Point3D.create(ax_mm * MM_TO_CM, ay_mm * MM_TO_CM, 0.0)
    p_end = adsk.core.Point3D.create(lx_mm * MM_TO_CM, ty_mm * MM_TO_CM, 0.0)
    if p_anchor.distanceTo(p_end) > 0.05:
        lines.addByTwoPoints(p_anchor, p_end)

    lbl = ef.short_label()
    _add_sketch_label(
        sketch,
        lbl,
        (lx_mm - 6.0) if is_left else (lx_mm + 6.0),
        ty_mm - text_h * 0.65,
        text_h,
        align_right=is_left,
    )


def create_flat_layout_document(
    app: Any,
    result: ProjectBOMResult,
    config: BOMConfig,
) -> Optional[Any]:
    """Create a new Fusion 360 Design placing all beams flat (wide face on XY, long side along +X)."""
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore

    # Collect items to place: (BeamRecord, BeamGroup, label_title)
    placements: List[Tuple[BeamRecord, BeamGroup, str]] = []
    for g in result.groups:
        if config.layout_unique_only:
            if g.representative and g.representative.native_ref and g.representative.orientation:
                hand_tag = f" [{g.handedness}]" if g.handedness in ("LH", "RH") else ""
                title = f"{g.part_id}{hand_tag} - {g.part_name} (x{g.qty})"
                placements.append((g.representative, g, title))
        else:
            for idx, m in enumerate(g.members, start=1):
                if m.native_ref and m.orientation:
                    hand_tag = f" [{g.handedness}]" if g.handedness in ("LH", "RH") else ""
                    title = f"{g.part_id}{hand_tag} #{idx} - {g.part_name}"
                    placements.append((m, g, title))

    if not placements:
        return None

    # Copy all source bodies into memory BEFORE switching active document!
    temp_mgr = adsk.fusion.TemporaryBRepManager.get()
    copied_items: List[Tuple[Any, BeamRecord, BeamGroup, str]] = []
    for rec, grp, title in placements:
        try:
            temp_copy = temp_mgr.copy(rec.native_ref)
            if temp_copy:
                copied_items.append((temp_copy, rec, grp, title))
        except Exception:
            continue

    if not copied_items:
        return None

    # Create a brand-new Fusion 360 Design document
    new_doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    new_doc.name = f"{result.project_name}_Flat_Beam_Layout"
    new_design = adsk.fusion.Design.cast(app.activeProduct)
    new_design.designType = adsk.fusion.DesignTypes.ParametricDesignType
    new_root = new_design.rootComponent

    # Single BaseFeature for clean timeline & fast batch insertion
    base_feat = new_root.features.baseFeatures.add()
    base_feat.startEdit()

    placed_metadata: List[Tuple[BeamRecord, BeamGroup, str, float]] = []
    y_cursor_mm = 0.0
    spacing_mm = max(80.0, config.layout_spacing_mm)

    try:
        for temp_body, rec, grp, title in copied_items:
            y_base_mm = y_cursor_mm - rec.width_b_mm
            mat = _build_world_to_flat_matrix(rec.orientation, 0.0, y_base_mm, 0.0)
            ok = temp_mgr.transform(temp_body, mat)
            if ok:
                new_body = new_root.bRepBodies.add(temp_body, base_feat)
                if new_body:
                    new_body.name = title
                    placed_metadata.append((rec, grp, title, y_base_mm))
                    y_cursor_mm = y_base_mm - spacing_mm
    finally:
        base_feat.finishEdit()

    # Optional color-coding by Material or Cut Length using native Fusion appearances
    color_mode = (config.color_code_flat_layout or "none").strip().lower()
    if color_mode in ("material", "length"):
        try:
            palette_rgb = [
                (205, 164, 110),  # Warm pine
                (168, 116, 68),   # Cedar/Oak
                (120, 144, 168),  # Structural steel blue-grey
                (186, 198, 210),  # Aluminum silver
                (112, 168, 132),  # Sage green
                (198, 134, 128),  # Terracotta
                (156, 132, 188),  # Soft violet
                (212, 182, 92),   # Amber gold
            ]
            app_cache: dict = {}
            base_app = None
            mat_libs = app.materialLibraries
            for li in range(mat_libs.count):
                lib = mat_libs.item(li)
                if lib.appearances.count > 0:
                    base_app = lib.appearances.item(0)
                    break

            if base_app:
                body_by_name = {new_root.bRepBodies.item(i).name: new_root.bRepBodies.item(i) for i in range(new_root.bRepBodies.count)}
                for _, grp, title, _ in placed_metadata:
                    bdy = body_by_name.get(title)
                    if not bdy:
                        continue
                    key = grp.material if color_mode == "material" else f"{round(grp.cut_length_mm, 0):g}"
                    if key not in app_cache:
                        idx_c = len(app_cache) % len(palette_rgb)
                        r, g_c, b_c = palette_rgb[idx_c]
                        aname = f"SmartBeam_{color_mode}_{len(app_cache) + 1}"
                        ap = new_design.appearances.itemByName(aname)
                        if not ap:
                            ap = new_design.appearances.addByCopy(base_app, aname)
                            for pi in range(ap.appearanceProperties.count):
                                prop = ap.appearanceProperties.item(pi)
                                if prop.objectType == adsk.core.ColorProperty.classType():
                                    cprop = adsk.core.ColorProperty.cast(prop)
                                    if cprop and not cprop.isReadOnly:
                                        cprop.value = adsk.core.Color.create(r, g_c, b_c, 255)
                                        break
                        app_cache[key] = ap
                    bdy.appearance = app_cache[key]
        except Exception:
            pass

    # Create clean XY Annotation Sketch with Part Info, Left/Right End Callouts ('partial'), and CoG Markers
    try:
        sketch = new_root.sketches.add(new_root.xYConstructionPlane)
        sketch.name = "Beam_Callouts_And_End_Labels"
        sketch.isComputeDeferred = True

        us = config.unit_system
        for rec, grp, title, y_base_mm in placed_metadata:
            L = rec.net_length_mm
            b = rec.width_b_mm
            a = rec.thickness_a_mm
            text_h = max(12.0, min(26.0, b * 0.25))

            header_txt = (
                f"{title}  |  {grp.material}  |  "
                f"L={fmt_length(grp.cut_length_mm, us)} x b={fmt_length(grp.width_b_mm, us)} x a={fmt_length(grp.thickness_a_mm, us)}  |  "
                f"{fmt_weight(grp.unit_weight_kg, us)}"
            )
            _add_sketch_label(sketch, header_txt, 0.0, y_base_mm + b + 12.0, text_h, align_right=False)

            # Left & Right End Angle / Radius Callouts on the side & corner where they appear
            for idx_l, ef in enumerate(rec.left_end_features):
                if ef.feature_type == "angle" and ef.cut_kind == "square" and len(rec.left_end_features) == 1:
                    _draw_end_feature_callout_in_sketch(sketch, ef, y_base_mm, L, b, idx_l)
                else:
                    _draw_end_feature_callout_in_sketch(sketch, ef, y_base_mm, L, b, idx_l)

            for idx_r, ef in enumerate(rec.right_end_features):
                _draw_end_feature_callout_in_sketch(sketch, ef, y_base_mm, L, b, idx_r)

            # CoG crosshair for heavy beams (> 25 kg)
            if grp.show_cog_marker:
                cgx_cm = grp.cog_x_mm * MM_TO_CM
                cgy_cm = (y_base_mm + b * 0.5) * MM_TO_CM
                r_cm = max(0.8, b * 0.14 * MM_TO_CM)
                sketch.sketchCurves.sketchCircles.addByCenterRadius(
                    adsk.core.Point3D.create(cgx_cm, cgy_cm, 0.0), r_cm
                )
                sketch.sketchCurves.sketchLines.addByTwoPoints(
                    adsk.core.Point3D.create(cgx_cm - r_cm * 1.5, cgy_cm, 0.0),
                    adsk.core.Point3D.create(cgx_cm + r_cm * 1.5, cgy_cm, 0.0),
                )
                sketch.sketchCurves.sketchLines.addByTwoPoints(
                    adsk.core.Point3D.create(cgx_cm, cgy_cm - r_cm * 1.5, 0.0),
                    adsk.core.Point3D.create(cgx_cm, cgy_cm + r_cm * 1.5, 0.0),
                )
                _add_sketch_label(
                    sketch,
                    f"CoG @{fmt_length(grp.cog_x_mm, us)} ({fmt_weight(grp.unit_weight_kg, us)})",
                    grp.cog_x_mm + 12.0,
                    y_base_mm - text_h * 1.4,
                    text_h * 0.85,
                )

        sketch.isComputeDeferred = False
    except Exception:
        pass

    # Orient viewport straight down (+Z Top View) so user sees every beam flat & horizontal
    try:
        vp = app.activeViewport
        cam = vp.camera
        cam.viewOrientation = adsk.core.ViewOrientations.TopViewOrientation
        cam.isFitView = True
        vp.camera = cam
        vp.refresh()
    except Exception:
        pass

    return new_doc
