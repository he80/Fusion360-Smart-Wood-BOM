"""Feature extraction: End angles & radii (with Full vs. Partial detection), chirality (LH/RH),
internal cutouts/notches/lap joints, drill holes, countersinks, and fastener schedule."""

from __future__ import annotations

import hashlib
import math
from typing import Dict, List, Optional, Tuple

from .config import BOMConfig
from .geometry import v_norm, world_to_local_point, world_to_local_vec
from .schema import (
    BeamOrientation,
    CutoutFeature,
    EndFeature,
    HoleFeature,
    RawBodyGeometry,
    RawFace,
)


def _face_local_bounds(face: RawFace, orient: BeamOrientation) -> Tuple[float, float, float, float, float, float]:
    pts = face.vertices or face.outer_loop_vertices or [face.centroid]
    lpts = [world_to_local_point(p, orient) for p in pts]
    xs = [p[0] for p in lpts]
    ys = [p[1] for p in lpts]
    zs = [p[2] for p in lpts]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def _corner_position(center_y: float, b: float, is_partial: bool) -> str:
    if not is_partial or b <= 0.1:
        return "full"
    ratio = center_y / b
    if ratio < 0.35:
        return "bottom"
    if ratio > 0.65:
        return "top"
    return "center"


# ---------------------------------------------------------------------------
# 1. End Angles & End Radii Detection (with Full vs. Partial Width Coverage)
# ---------------------------------------------------------------------------

def detect_end_features(
    body: RawBodyGeometry,
    orient: BeamOrientation,
    L: float,
    b: float,
    a: float,
    config: BOMConfig,
) -> Tuple[List[EndFeature], List[EndFeature]]:
    """Detect planar angles (square/miter/bevel/compound) and radii (fillet/bullnose) at Left & Right ends.

    Any angle or radius whose width span along the flat side (Y) is < config.partial_span_threshold * b
    is flagged `is_partial = True` and formatted with `(partial)` in Excel & drawings.
    """
    left_features: List[EndFeature] = []
    right_features: List[EndFeature] = []
    if L <= 1.0 or b <= 0.1 or a <= 0.1:
        return left_features, right_features

    # Generous end zone so deep miters or large end radii are always captured
    end_zone = min(max(b * 1.75, a * 1.75, 25.0), L * 0.42)
    partial_thresh = config.partial_span_threshold

    seen_angles = set()
    seen_radii = set()

    for face in body.faces:
        fx0, fx1, fy0, fy1, fz0, fz1 = _face_local_bounds(face, orient)
        fc = world_to_local_point(face.centroid, orient)
        span_y = max(0.0, fy1 - fy0)
        span_z = max(0.0, fz1 - fz0)

        # Determine if face belongs to Left End or Right End
        touches_left = fx0 <= end_zone and fc[0] < L * 0.5
        touches_right = fx1 >= (L - end_zone) and fc[0] >= L * 0.5

        if not touches_left and not touches_right:
            continue
        end_side = "Left" if touches_left else "Right"

        # --- Case A: Planar End Face (Square / Miter / Bevel / Compound) ---
        if face.surface_type == "plane" and face.normal:
            nl = world_to_local_vec(v_norm(face.normal), orient)
            # Ignore long side walls parallel to X (|nx| < 0.08)
            if abs(nl[0]) < 0.08:
                continue
            # Outward end faces on Left end point generally -X; on Right end point generally +X
            if end_side == "Left" and nl[0] > 0.05:
                continue
            if end_side == "Right" and nl[0] < -0.05:
                continue
            # Ignore tiny internal step faces far from the actual beam end tips
            if end_side == "Left" and fx0 > max(b * 0.6, 15.0) and abs(nl[0]) > 0.99:
                continue
            if end_side == "Right" and (L - fx1) > max(b * 0.6, 15.0) and abs(nl[0]) > 0.99:
                continue

            miter_deg = math.degrees(math.atan2(abs(nl[1]), abs(nl[0])))
            bevel_deg = math.degrees(math.atan2(abs(nl[2]), math.hypot(nl[0], nl[1])))
            miter_r = round(miter_deg * 2.0) / 2.0
            bevel_r = round(bevel_deg * 2.0) / 2.0

            width_ratio = min(1.0, span_y / b) if b > 0 else 1.0
            is_partial = width_ratio < partial_thresh

            if miter_r <= 0.5 and bevel_r <= 0.5:
                cut_kind = "square"
                angle_val: Optional[float] = 90.0
                bevel_val: Optional[float] = 0.0
                # Square reference face is not "partial" as a standalone cut — partial only applies to angles/radii
                is_partial_flag = False
            elif miter_r > 0.5 and bevel_r <= 0.5:
                cut_kind = "miter"
                angle_val = miter_r
                bevel_val = 0.0
                is_partial_flag = is_partial
            elif bevel_r > 0.5 and miter_r <= 0.5:
                cut_kind = "bevel"
                angle_val = 0.0
                bevel_val = bevel_r
                is_partial_flag = is_partial
            else:
                cut_kind = "compound"
                angle_val = miter_r
                bevel_val = bevel_r
                is_partial_flag = is_partial

            corner = _corner_position((fy0 + fy1) * 0.5, b, is_partial_flag)
            dedup_key = (end_side, cut_kind, angle_val, bevel_val, corner, is_partial_flag)
            if dedup_key in seen_angles:
                continue
            seen_angles.add(dedup_key)

            ef = EndFeature(
                end_side=end_side,
                feature_type="angle",
                cut_kind=cut_kind,
                angle_deg=angle_val,
                bevel_deg=bevel_val,
                radius_mm=None,
                span_y_mm=round(span_y, 2),
                span_z_mm=round(span_z, 2),
                beam_width_mm=round(b, 2),
                width_coverage_ratio=round(width_ratio, 3),
                is_partial=is_partial_flag,
                corner_position=corner,
                anchor_x_mm=round(fc[0], 2),
                anchor_y_mm=round((fy0 + fy1) * 0.5, 2),
                normal_local=(round(nl[0], 4), round(nl[1], 4), round(nl[2], 4)),
            )
            if end_side == "Left":
                left_features.append(ef)
            else:
                right_features.append(ef)

        # --- Case B: Cylindrical End Radius (Corner Fillet / Bullnose / Rounded End) ---
        elif face.surface_type == "cylinder" and face.radius_mm and face.axis:
            # Skip concave internal drill holes (handled by detect_holes)
            if face.is_concave:
                continue
            ax_l = world_to_local_vec(v_norm(face.axis), orient)
            # Only consider end radii whose axis is along Z (flat corner fillet/bullnose)
            # or along Y (end-edge thickness rounding)
            if abs(ax_l[2]) < 0.90 and abs(ax_l[1]) < 0.90:
                continue
            # Must actually touch near the beam end extremity
            if end_side == "Left" and fx0 > max(face.radius_mm * 1.15, 10.0):
                continue
            if end_side == "Right" and (L - fx1) > max(face.radius_mm * 1.15, 10.0):
                continue
            # Filter out tiny deburr radii (< 1.0 mm)
            if face.radius_mm < 1.0:
                continue

            r_val = round(face.radius_mm, 1)
            width_ratio = min(1.0, span_y / b) if b > 0 else 1.0
            is_partial = width_ratio < partial_thresh
            cut_kind = "fillet" if is_partial else "bullnose"
            corner = _corner_position((fy0 + fy1) * 0.5, b, is_partial)

            dedup_key = (end_side, "radius", r_val, corner, is_partial)
            if dedup_key in seen_radii:
                continue
            seen_radii.add(dedup_key)

            ef = EndFeature(
                end_side=end_side,
                feature_type="radius",
                cut_kind=cut_kind,
                angle_deg=None,
                bevel_deg=None,
                radius_mm=r_val,
                span_y_mm=round(span_y, 2),
                span_z_mm=round(span_z, 2),
                beam_width_mm=round(b, 2),
                width_coverage_ratio=round(width_ratio, 3),
                is_partial=is_partial,
                corner_position=corner,
                anchor_x_mm=round(fc[0], 2),
                anchor_y_mm=round((fy0 + fy1) * 0.5, 2),
                normal_local=(0.0, 0.0, 1.0) if abs(ax_l[2]) >= 0.90 else (0.0, 1.0, 0.0),
            )
            if end_side == "Left":
                left_features.append(ef)
            else:
                right_features.append(ef)

    # Clean up: if an end has non-square angles or radii, drop redundant square 90° flat stub
    # unless it's the only feature on that end.
    left_features = _prune_and_sort_end_features(left_features, "Left")
    right_features = _prune_and_sort_end_features(right_features, "Right")
    return left_features, right_features


def _prune_and_sort_end_features(features: List[EndFeature], end_side: str) -> List[EndFeature]:
    non_square = [f for f in features if not (f.feature_type == "angle" and f.cut_kind == "square")]
    if non_square:
        # Sort consistently: full features first, then top -> center -> bottom, angles before radii
        pos_rank = {"full": 0, "top": 1, "center": 2, "bottom": 3}
        non_square.sort(key=lambda f: (0 if not f.is_partial else 1,
                                       0 if f.feature_type == "angle" else 1,
                                       pos_rank.get(f.corner_position, 9)))
        return non_square
    if features:
        return [features[0]]
    return [
        EndFeature(
            end_side=end_side,
            feature_type="angle",
            cut_kind="square",
            angle_deg=90.0,
            bevel_deg=0.0,
            is_partial=False,
            corner_position="full",
        )
    ]


def summarize_end_features(
    left_features: List[EndFeature],
    right_features: List[EndFeature],
) -> Tuple[str, str, bool, str]:
    """Return (left_summary, right_summary, has_partial, partial_status)."""
    def _fmt(feats: List[EndFeature]) -> str:
        if not feats:
            return "90°"
        labels: List[str] = []
        for f in feats:
            lbl = f.short_label()
            if f.is_partial and f.corner_position in ("top", "bottom"):
                lbl_with_pos = f"{lbl} [{f.corner_position}]"
                if lbl_with_pos not in labels:
                    labels.append(lbl_with_pos)
            else:
                if lbl not in labels:
                    labels.append(lbl)
        return ", ".join(labels) if labels else "90°"

    left_str = _fmt(left_features)
    right_str = _fmt(right_features)

    all_non_sq = [
        f for f in (left_features + right_features)
        if not (f.feature_type == "angle" and f.cut_kind == "square")
    ]
    any_partial = any(f.is_partial for f in all_non_sq)
    any_full = any(not f.is_partial for f in all_non_sq)

    if any_partial and any_full:
        status = "Full + partial"
    elif any_partial:
        status = "partial"
    elif any_full:
        status = "Full"
    else:
        status = "Square"

    return left_str, right_str, any_partial, status


# ---------------------------------------------------------------------------
# 2. Holes, Countersinks & Fastener Detection
# ---------------------------------------------------------------------------

def detect_holes(
    body: RawBodyGeometry,
    orient: BeamOrientation,
    L: float,
    b: float,
    a: float,
) -> List[HoleFeature]:
    """Detect through-holes, blind holes, countersinks, and counterbores along the beam."""
    holes: List[HoleFeature] = []
    if L <= 1.0:
        return holes

    # Gather conical faces (potential countersinks)
    cones: List[Tuple[Tuple[float, float, float], Tuple[float, float, float], float]] = []
    for f in body.faces:
        if f.surface_type == "cone" and f.axis and f.origin:
            ax_l = world_to_local_vec(v_norm(f.axis), orient)
            org_l = world_to_local_point(f.origin, orient)
            fx0, fx1, fy0, fy1, fz0, fz1 = _face_local_bounds(f, orient)
            max_d = max(fx1 - fx0, fy1 - fy0, fz1 - fz0)
            cones.append((org_l, ax_l, max_d))

    # Gather concave cylindrical faces (holes)
    cyl_entries: List[Dict[str, object]] = []
    for f in body.faces:
        if f.surface_type != "cylinder" or not f.radius_mm or not f.axis:
            continue
        if not f.is_concave:
            continue
        # Ignore huge hollow-tube inner walls (span ~ full length L)
        fx0, fx1, fy0, fy1, fz0, fz1 = _face_local_bounds(f, orient)
        ax_l = world_to_local_vec(v_norm(f.axis), orient)
        if abs(ax_l[0]) > 0.90 and (fx1 - fx0) > L * 0.5:
            continue
        # Determine orientation of hole
        if abs(ax_l[2]) > 0.90:
            face_side = "flat"
            depth = fz1 - fz0
            ref_thick = a
        elif abs(ax_l[1]) > 0.90:
            face_side = "edge"
            depth = fy1 - fy0
            ref_thick = b
        elif abs(ax_l[0]) > 0.90:
            face_side = "end"
            depth = fx1 - fx0
            ref_thick = L
        else:
            continue

        origin_l = world_to_local_point(f.origin if f.origin else f.centroid, orient)
        fc = world_to_local_point(f.centroid, orient)
        # Project axis point onto beam coordinates
        hx = origin_l[0] if face_side in ("flat", "edge") else fc[0]
        hy = origin_l[1] if face_side in ("flat", "end") else fc[1]
        hz = origin_l[2] if face_side in ("edge", "end") else fc[2]
        dia = round(f.radius_mm * 2.0, 2)

        cyl_entries.append({
            "x": hx,
            "y": hy,
            "z": hz,
            "dia": dia,
            "depth": depth,
            "ref_thick": ref_thick,
            "face_side": face_side,
            "ax": ax_l,
        })

    # Cluster coaxial cylinders (detect counterbores or split cylinder faces)
    clusters: List[List[Dict[str, object]]] = []
    for entry in cyl_entries:
        placed = False
        for cl in clusters:
            ref = cl[0]
            if ref["face_side"] != entry["face_side"]:
                continue
            if ref["face_side"] == "flat":
                dist = math.hypot(entry["x"] - ref["x"], entry["y"] - ref["y"])  # type: ignore
            elif ref["face_side"] == "edge":
                dist = math.hypot(entry["x"] - ref["x"], entry["z"] - ref["z"])  # type: ignore
            else:
                dist = math.hypot(entry["y"] - ref["y"], entry["z"] - ref["z"])  # type: ignore
            if dist < 1.5:
                cl.append(entry)
                placed = True
                break
        if not placed:
            clusters.append([entry])

    for cl in clusters:
        dias = sorted(set(round(e["dia"], 1) for e in cl))  # type: ignore
        main_dia = dias[0]
        has_cbore = len(dias) > 1 and (dias[-1] - dias[0]) >= 1.5
        total_depth = min(cl[0]["ref_thick"], sum(e["depth"] for e in cl))  # type: ignore
        # If split halves of same cylinder, take max instead of sum if diameters equal
        if len(dias) == 1:
            total_depth = max(e["depth"] for e in cl)  # type: ignore
        ref_thick = cl[0]["ref_thick"]  # type: ignore
        is_through = total_depth >= (ref_thick - 0.8) if ref_thick > 0 else False

        hx = sum(e["x"] for e in cl) / len(cl)  # type: ignore
        hy = sum(e["y"] for e in cl) / len(cl)  # type: ignore
        hz = sum(e["z"] for e in cl) / len(cl)  # type: ignore
        face_side = str(cl[0]["face_side"])

        # Check coaxial countersink cone
        has_csink = False
        csink_dia = None
        for org_l, ax_l, max_d in cones:
            if face_side == "flat" and abs(ax_l[2]) > 0.90:
                if math.hypot(org_l[0] - hx, org_l[1] - hy) < 2.0:
                    has_csink = True
                    csink_dia = round(max_d, 1)
                    break
            elif face_side == "edge" and abs(ax_l[1]) > 0.90:
                if math.hypot(org_l[0] - hx, org_l[2] - hz) < 2.0:
                    has_csink = True
                    csink_dia = round(max_d, 1)
                    break

        holes.append(
            HoleFeature(
                x_mm=round(hx, 1),
                y_mm=round(hy, 1),
                z_mm=round(hz, 1),
                diameter_mm=round(main_dia, 1),
                depth_mm=round(total_depth, 1),
                is_through=is_through,
                has_countersink=has_csink,
                has_counterbore=has_cbore,
                countersink_diameter_mm=csink_dia,
                face_side=face_side,
            )
        )

    holes.sort(key=lambda h: (h.x_mm, h.y_mm, h.diameter_mm))
    return holes


# ---------------------------------------------------------------------------
# 3. Internal Cutouts, Lap Joints, Dados, Notches & Mortises
# ---------------------------------------------------------------------------

def detect_cutouts(
    body: RawBodyGeometry,
    orient: BeamOrientation,
    L: float,
    b: float,
    a: float,
) -> List[CutoutFeature]:
    """Detect recessed internal cutouts, lap joints, dados, mortises, and edge notches."""
    cutouts: List[CutoutFeature] = []
    if L <= 1.0 or b <= 0.1 or a <= 0.1:
        return cutouts

    # Collect interior recessed planar faces (shelf faces strictly between 0..a or 0..b)
    recess_boxes: List[Tuple[float, float, float, float, float, float, str]] = []
    tol = 0.8

    for f in body.faces:
        if f.surface_type != "plane" or not f.normal:
            continue
        nl = world_to_local_vec(v_norm(f.normal), orient)
        fx0, fx1, fy0, fy1, fz0, fz1 = _face_local_bounds(f, orient)

        # Case 1: Horizontal recessed shelf (dado / lap joint / mortise bottom) -> |n_z| > 0.95
        if abs(nl[2]) > 0.95 and (tol < fz0 < a - tol) and (fx1 - fx0) >= 2.0:
            z_depth = (a - fz0) if nl[2] > 0 else fz0
            z0 = fz0 if nl[2] > 0 else 0.0
            z1 = a if nl[2] > 0 else fz0
            recess_boxes.append((fx0, fx1, fy0, fy1, z0, z1, "z_recess"))

        # Case 2: Vertical side notch (cut into beam width b) -> |n_y| > 0.95
        elif abs(nl[1]) > 0.95 and (tol < fy0 < b - tol) and (fx1 - fx0) >= 2.0:
            # Skip inner walls of hollow tubes spanning nearly the entire length
            if (fx1 - fx0) > L * 0.75:
                continue
            y0 = fy0 if nl[1] > 0 else 0.0
            y1 = b if nl[1] > 0 else fy0
            recess_boxes.append((fx0, fx1, y0, y1, fz0, fz1, "y_notch"))

    # Merge overlapping recess boxes along X
    merged: List[List[float]] = []
    kinds: List[str] = []
    for bx0, bx1, by0, by1, bz0, bz1, kind in sorted(recess_boxes, key=lambda r: r[0]):
        found = False
        for i, m in enumerate(merged):
            if kinds[i] == kind and bx0 <= m[1] + 2.0 and bx1 >= m[0] - 2.0:
                m[0] = min(m[0], bx0)
                m[1] = max(m[1], bx1)
                m[2] = min(m[2], by0)
                m[3] = max(m[3], by1)
                m[4] = min(m[4], bz0)
                m[5] = max(m[5], bz1)
                found = True
                break
        if not found:
            merged.append([bx0, bx1, by0, by1, bz0, bz1])
            kinds.append(kind)

    for m, kind in zip(merged, kinds):
        x0, x1, y0, y1, z0, z1 = m
        clen = round(x1 - x0, 1)
        cwid = round(y1 - y0, 1)
        cdep = round(z1 - z0, 1)
        if clen < 2.0 or cwid < 1.0 or cdep < 0.5:
            continue

        at_end = (x0 <= 2.0) or (x1 >= L - 2.0)
        full_width = cwid >= b * 0.92
        full_depth = cdep >= a * 0.92

        if kind == "z_recess":
            if at_end and full_width:
                ctype = "Lap Joint"
            elif full_width:
                ctype = "Dado"
            else:
                ctype = "Mortise"
            varies_depth = not full_depth
        else:
            ctype = "Notch" if (y0 <= 1.0 or y1 >= b - 1.0) else "Slot / Pocket"
            varies_depth = not full_depth

        cutouts.append(
            CutoutFeature(
                cutout_type=ctype,
                x_start_mm=round(x0, 1),
                x_end_mm=round(x1, 1),
                y_start_mm=round(y0, 1),
                y_end_mm=round(y1, 1),
                z_start_mm=round(z0, 1),
                z_end_mm=round(z1, 1),
                length_mm=clen,
                width_mm=cwid,
                depth_mm=cdep,
                varies_in_depth=varies_depth,
            )
        )

    cutouts.sort(key=lambda c: c.x_start_mm)
    return cutouts


# ---------------------------------------------------------------------------
# 4. Chirality (LH / RH Mirror Detection) via Proper Rigid Symmetry Group
# ---------------------------------------------------------------------------

def _transform_feature_signature(
    L: float,
    b: float,
    a: float,
    end_features: List[EndFeature],
    holes: List[HoleFeature],
    cutouts: List[CutoutFeature],
    rot_code: int,
    mirror_y: bool,
) -> str:
    """Compute a deterministic quantized feature tuple under rigid box symmetry + optional Y-mirror.

    Proper rotations preserving [0, L] x [0, b] x [0, a]:
      0: (x,     y,     z)      Identity
      1: (L - x, b - y, z)      180° about Z (flat end-to-end flip)
      2: (x,     b - y, a - z)  180° about X (roll upside down)
      3: (L - x, y,     a - z)  180° about Y (end-to-end + roll)
    Improper mirror (det = -1):
      mirror_y=True applies y -> b - y (and ny -> -ny) before rotation.
    """
    def map_pt(x: float, y: float, z: float) -> Tuple[float, float, float]:
        if mirror_y:
            y = b - y
        if rot_code == 0:
            return (x, y, z)
        if rot_code == 1:
            return (L - x, b - y, z)
        if rot_code == 2:
            return (x, b - y, a - z)
        return (L - x, y, a - z)

    def map_vec(vx: float, vy: float, vz: float) -> Tuple[float, float, float]:
        if mirror_y:
            vy = -vy
        if rot_code == 0:
            return (vx, vy, vz)
        if rot_code == 1:
            return (-vx, -vy, vz)
        if rot_code == 2:
            return (vx, -vy, -vz)
        return (-vx, vy, -vz)

    def q(val: float, step: float = 1.0) -> int:
        return int(round(val / step))

    tokens: List[Tuple] = []

    for ef in end_features:
        if ef.feature_type == "angle" and ef.cut_kind == "square":
            continue
        px, py, pz = map_pt(ef.anchor_x_mm, ef.anchor_y_mm, a * 0.5)
        nx, ny, nz = map_vec(*ef.normal_local)
        tokens.append((
            "E",
            ef.feature_type,
            ef.cut_kind,
            q(ef.angle_deg or 0.0, 0.5),
            q(ef.bevel_deg or 0.0, 0.5),
            q(ef.radius_mm or 0.0, 0.5),
            1 if ef.is_partial else 0,
            q(px, 2.0),
            q(py, 2.0),
            q(nx, 0.05),
            q(ny, 0.05),
            q(nz, 0.05),
        ))

    for h in holes:
        px, py, pz = map_pt(h.x_mm, h.y_mm, h.z_mm)
        tokens.append((
            "H",
            h.face_side,
            q(h.diameter_mm, 0.5),
            q(h.depth_mm, 1.0),
            1 if h.has_countersink else 0,
            1 if h.has_counterbore else 0,
            q(px, 2.0),
            q(py, 2.0),
            q(pz, 2.0),
        ))

    for c in cutouts:
        p0 = map_pt(c.x_start_mm, c.y_start_mm, c.z_start_mm)
        p1 = map_pt(c.x_end_mm, c.y_end_mm, c.z_end_mm)
        tokens.append((
            "C",
            c.cutout_type,
            q(min(p0[0], p1[0]), 2.0),
            q(max(p0[0], p1[0]), 2.0),
            q(min(p0[1], p1[1]), 2.0),
            q(max(p0[1], p1[1]), 2.0),
            q(min(p0[2], p1[2]), 2.0),
            q(max(p0[2], p1[2]), 2.0),
        ))

    tokens.sort()
    raw = repr(tokens).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:14]


def compute_chirality(
    L: float,
    b: float,
    a: float,
    left_features: List[EndFeature],
    right_features: List[EndFeature],
    holes: List[HoleFeature],
    cutouts: List[CutoutFeature],
) -> Tuple[str, str, str, str]:
    """Compute (handedness, chirality_family_key, proper_sig, mirror_sig).

    Returns:
      handedness: "SYM" if achiral (identical to its mirror image),
                  "LH" or "RH" if chiral (mirrored counterpart cannot be rotated to match).
    """
    all_ends = left_features + right_features
    proper_sigs = [
        _transform_feature_signature(L, b, a, all_ends, holes, cutouts, rot, False)
        for rot in (0, 1, 2, 3)
    ]
    mirror_sigs = [
        _transform_feature_signature(L, b, a, all_ends, holes, cutouts, rot, True)
        for rot in (0, 1, 2, 3)
    ]
    best_proper = min(proper_sigs)
    best_mirror = min(mirror_sigs)

    if best_proper == best_mirror:
        return ("SYM", best_proper, best_proper, best_mirror)
    family_key = min(best_proper, best_mirror)
    handedness = "LH" if best_proper < best_mirror else "RH"
    return (handedness, family_key, best_proper, best_mirror)
