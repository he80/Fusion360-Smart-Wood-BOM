"""Autodesk Fusion 360 B-Rep Adapter — extracts CAD-agnostic geometry from active design components & bodies.

All coordinates, lengths, areas, and volumes are converted from Fusion's internal cm units
to mm / mm^2 / mm^3 at the adapter boundary.
"""

from __future__ import annotations

import math
from typing import Any, List, Optional, Tuple

from ..config import BOMConfig
from ..schema import RawBodyGeometry, RawEdge, RawFace, Vec3

CM_TO_MM = 10.0
CM2_TO_MM2 = 100.0
CM3_TO_MM3 = 1000.0


def _pt_mm(pt: Any) -> Vec3:
    return (pt.x * CM_TO_MM, pt.y * CM_TO_MM, pt.z * CM_TO_MM)


def _vec(v: Any) -> Vec3:
    return (float(v.x), float(v.y), float(v.z))


def _extract_edge(edge: Any, adsk_core: Any) -> RawEdge:
    geom = edge.geometry
    ct = geom.curveType
    p_start = _pt_mm(edge.startVertex.geometry) if edge.startVertex else (0.0, 0.0, 0.0)
    p_end = _pt_mm(edge.endVertex.geometry) if edge.endVertex else p_start
    length_mm = float(edge.length) * CM_TO_MM

    # Evaluate true curve midpoint via curve evaluator
    mid = (
        (p_start[0] + p_end[0]) * 0.5,
        (p_start[1] + p_end[1]) * 0.5,
        (p_start[2] + p_end[2]) * 0.5,
    )
    try:
        ev = edge.evaluator
        ok, t0, t1 = ev.getParameterExtents()
        if ok:
            ok_m, pt_m = ev.getPointAtParameter((t0 + t1) * 0.5)
            if ok_m and pt_m:
                mid = _pt_mm(pt_m)
    except Exception:
        pass

    radius_mm: Optional[float] = None
    center: Optional[Vec3] = None
    axis: Optional[Vec3] = None
    is_closed = False

    if ct == adsk_core.Curve3DTypes.Line3DCurveType:
        ctype = "line"
    elif ct == adsk_core.Curve3DTypes.Arc3DCurveType:
        ctype = "arc"
        radius_mm = float(geom.radius) * CM_TO_MM
        center = _pt_mm(geom.center)
        axis = _vec(geom.normal)
    elif ct == adsk_core.Curve3DTypes.Circle3DCurveType:
        ctype = "circle"
        radius_mm = float(geom.radius) * CM_TO_MM
        center = _pt_mm(geom.center)
        axis = _vec(geom.normal)
        is_closed = True
    elif ct == adsk_core.Curve3DTypes.Ellipse3DCurveType:
        ctype = "ellipse"
    else:
        ctype = "spline"

    return RawEdge(
        curve_type=ctype,
        start=p_start,
        end=p_end,
        midpoint=mid,
        length_mm=length_mm,
        radius_mm=radius_mm,
        center=center,
        axis=axis,
        is_closed=is_closed,
    )


def _extract_face(face: Any, adsk_core: Any) -> RawFace:
    geom = face.geometry
    obj_type = geom.objectType
    area_mm2 = float(face.area) * CM2_TO_MM2

    # Face centroid via pointOnFace or bounding box midpoint
    try:
        pt_on = face.pointOnFace
        centroid = _pt_mm(pt_on)
    except Exception:
        bb = face.boundingBox
        centroid = (
            (bb.minPoint.x + bb.maxPoint.x) * 0.5 * CM_TO_MM,
            (bb.minPoint.y + bb.maxPoint.y) * 0.5 * CM_TO_MM,
            (bb.minPoint.z + bb.maxPoint.z) * 0.5 * CM_TO_MM,
        )

    # Collect outer loop vertices & count inner loops
    outer_verts: List[Vec3] = []
    all_verts: List[Vec3] = []
    inner_loops = 0
    try:
        for loop in face.loops:
            if not loop.isOuter:
                inner_loops += 1
                continue
            for coedge in loop.coEdges:
                e = coedge.edge
                if not e or not e.startVertex:
                    continue
                v_pt = _pt_mm(e.endVertex.geometry if coedge.isOpposedToEdge else e.startVertex.geometry)
                outer_verts.append(v_pt)
                # For curved outer loop edges, also sample midpoint so silhouette captures arcs
                if e.geometry.curveType != adsk_core.Curve3DTypes.Line3DCurveType:
                    try:
                        ev = e.evaluator
                        ok, t0, t1 = ev.getParameterExtents()
                        if ok:
                            for frac in (0.25, 0.5, 0.75):
                                ok_p, pm = ev.getPointAtParameter(t0 + (t1 - t0) * frac)
                                if ok_p and pm:
                                    outer_verts.append(_pt_mm(pm))
                    except Exception:
                        pass
    except Exception:
        pass

    try:
        for v in face.vertices:
            all_verts.append(_pt_mm(v.geometry))
    except Exception:
        all_verts = list(outer_verts)

    normal: Optional[Vec3] = None
    axis: Optional[Vec3] = None
    origin: Optional[Vec3] = None
    radius_mm: Optional[float] = None
    half_angle_deg: Optional[float] = None
    is_concave = False

    if obj_type == adsk_core.Plane.classType():
        stype = "plane"
        # Respect face.isParamReversed so normal ALWAYS points outward from the solid!
        n = geom.normal.copy()
        n.normalize()
        try:
            ev = face.evaluator
            ok, n_eval = ev.getNormalAtPoint(face.pointOnFace)
            if ok and n_eval:
                n_eval.normalize()
                n = n_eval
        except Exception:
            if getattr(face, "isParamReversed", False):
                n.scaleBy(-1.0)
        normal = _vec(n)
        origin = _pt_mm(geom.origin)

    elif obj_type == adsk_core.Cylinder.classType():
        stype = "cylinder"
        radius_mm = float(geom.radius) * CM_TO_MM
        origin = _pt_mm(geom.origin)
        ax = geom.axis.copy()
        ax.normalize()
        axis = _vec(ax)
        # Concavity test: compare outward surface normal at pointOnFace vs vector from axis -> point
        try:
            p_on = face.pointOnFace
            ok, n_eval = face.evaluator.getNormalAtPoint(p_on)
            if ok and n_eval:
                # Radial vector from axis to p_on
                o = geom.origin
                dx, dy, dz = p_on.x - o.x, p_on.y - o.y, p_on.z - o.z
                proj = dx * ax.x + dy * ax.y + dz * ax.z
                rx, ry, rz = dx - proj * ax.x, dy - proj * ax.y, dz - proj * ax.z
                dot_rn = rx * n_eval.x + ry * n_eval.y + rz * n_eval.z
                # If outward normal points INWARD toward cylinder axis -> concave (hole / inner fillet)!
                is_concave = dot_rn < 0.0
        except Exception:
            is_concave = False

    elif obj_type == adsk_core.Cone.classType():
        stype = "cone"
        radius_mm = float(geom.radius) * CM_TO_MM
        origin = _pt_mm(geom.origin)
        ax = geom.axis.copy()
        ax.normalize()
        axis = _vec(ax)
        half_angle_deg = round(math.degrees(float(geom.halfAngle)), 2)
        is_concave = True

    elif obj_type == adsk_core.Torus.classType():
        stype = "torus"
        radius_mm = float(geom.minorRadius) * CM_TO_MM
        origin = _pt_mm(geom.origin)
        axis = _vec(geom.axis)

    elif obj_type == adsk_core.Sphere.classType():
        stype = "sphere"
        radius_mm = float(geom.radius) * CM_TO_MM
        origin = _pt_mm(geom.origin)

    else:
        stype = "other"

    return RawFace(
        surface_type=stype,
        area_mm2=area_mm2,
        centroid=centroid,
        normal=normal,
        axis=axis,
        origin=origin,
        radius_mm=radius_mm,
        half_angle_deg=half_angle_deg,
        is_concave=is_concave,
        vertices=all_verts,
        outer_loop_vertices=outer_verts,
        inner_loop_count=inner_loops,
    )


def extract_body_from_fusion(
    body: Any,
    display_name: str,
    source_type: str,
    source_id: str,
) -> Optional[RawBodyGeometry]:
    """Convert a single Fusion 360 BRepBody (or occurrence proxy BRepBody) to RawBodyGeometry."""
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore

    if not body or not body.isSolid:
        return None

    faces = [_extract_face(f, adsk.core) for f in body.faces]
    edges = [_extract_edge(e, adsk.core) for e in body.edges]
    verts = [_pt_mm(v.geometry) for v in body.vertices]

    # Exact solid volume, surface area, centroid & principal axes
    vol_mm3 = float(body.volume) * CM3_TO_MM3 if hasattr(body, "volume") else 0.0
    area_mm2 = float(body.area) * CM2_TO_MM2 if hasattr(body, "area") else sum(f.area_mm2 for f in faces)
    centroid_mm: Vec3 = (0.0, 0.0, 0.0)
    principal_axes: Optional[Tuple[Vec3, Vec3, Vec3]] = None

    try:
        phys = body.getPhysicalProperties(adsk.fusion.CalculationAccuracy.MediumCalculationAccuracy)
        if phys:
            vol_mm3 = float(phys.volume) * CM3_TO_MM3
            area_mm2 = float(phys.area) * CM2_TO_MM2
            centroid_mm = _pt_mm(phys.centerOfMass)
            ok_pa, x_ax, y_ax, z_ax = phys.getPrincipalAxes()
            if ok_pa and x_ax and y_ax and z_ax:
                principal_axes = (_vec(x_ax), _vec(y_ax), _vec(z_ax))
    except Exception:
        pass

    bb = body.boundingBox
    bb_min = _pt_mm(bb.minPoint) if bb else None
    bb_max = _pt_mm(bb.maxPoint) if bb else None

    mat_name = ""
    try:
        if body.material:
            mat_name = body.material.name
    except Exception:
        pass

    app_name = ""
    try:
        if body.appearance:
            app_name = body.appearance.name
    except Exception:
        pass

    return RawBodyGeometry(
        source_id=source_id,
        name=display_name,
        source_type=source_type,
        cad_source="fusion",
        material_raw=mat_name,
        appearance_name=app_name,
        volume_mm3=vol_mm3,
        surface_area_mm2=area_mm2,
        centroid_mm=centroid_mm,
        faces=faces,
        edges=edges,
        vertices=verts,
        bbox_min_mm=bb_min,
        bbox_max_mm=bb_max,
        principal_axes=principal_axes,
        native_ref=body,
    )


def extract_bodies_from_active_design(
    design: Any,
    config: BOMConfig,
    selected_entities: Optional[List[Any]] = None,
) -> List[RawBodyGeometry]:
    """Traverse active Fusion 360 design (or explicit user selection) for all solid bodies & components.

    Uses `occ.bRepBodies` (world-space proxy bodies) so every tilted/rotated beam in nested
    sub-assemblies is extracted with its true world transform and accurate B-Rep geometry!
    """
    import adsk.fusion  # type: ignore

    results: List[RawBodyGeometry] = []
    seen_tokens = set()
    root = design.rootComponent

    def _add_body(body: Any, name: str, src_type: str, idx: int) -> None:
        if not body or not body.isSolid:
            return
        if not config.include_hidden_bodies and not body.isVisible:
            return
        tok = getattr(body, "entityToken", None) or f"{src_type}_{name}_{idx}"
        if tok in seen_tokens:
            return
        seen_tokens.add(tok)
        raw = extract_body_from_fusion(body, name, src_type, str(tok))
        if raw:
            results.append(raw)

    # Mode 1: Explicit user selection (BRepBodies and/or Occurrences)
    if selected_entities:
        for i, ent in enumerate(selected_entities):
            if isinstance(ent, adsk.fusion.BRepBody):
                occ = ent.assemblyContext
                if occ:
                    bname = occ.name if occ.bRepBodies.count == 1 else f"{occ.name} - {ent.name}"
                    _add_body(ent, bname, "Component", i)
                else:
                    _add_body(ent, ent.name or f"Body_{i + 1}", "Body", i)
            elif isinstance(ent, adsk.fusion.Occurrence):
                if not config.include_hidden_bodies and not ent.isVisible:
                    continue
                multi = ent.bRepBodies.count > 1
                for bi, body in enumerate(ent.bRepBodies):
                    bname = f"{ent.name} - {body.name}" if multi else ent.name
                    _add_body(body, bname, "Component", i * 100 + bi)
        return results

    # Mode 2: Full Design Traversal (Standalone Root Bodies + All Component Occurrences)
    for bi, body in enumerate(root.bRepBodies):
        if not config.include_hidden_bodies and not body.isLightBulbOn:
            continue
        _add_body(body, body.name or f"Body_{bi + 1}", "Body", bi)

    for oi, occ in enumerate(root.allOccurrences):
        if not config.include_hidden_bodies and not occ.isVisible:
            continue
        # Use occ.bRepBodies (world-space proxy bodies!) — automatically applies nested transforms
        bodies = occ.bRepBodies
        multi = bodies.count > 1
        for bi in range(bodies.count):
            body = bodies.item(bi)
            if not config.include_hidden_bodies and not body.isVisible:
                continue
            bname = f"{occ.name} - {body.name}" if multi else occ.name
            _add_body(body, bname, "Component", (oi + 1) * 1000 + bi)

    return results
