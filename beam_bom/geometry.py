"""Pure-Python 3D geometry engine: OBB alignment, flat-side orientation, and 2D profile projection."""

from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Tuple

from .config import BOMConfig
from .schema import BeamOrientation, RawBodyGeometry, RawEdge, RawFace, Vec2, Vec3

EPS = 1e-6


# ---------------------------------------------------------------------------
# Basic 3D Vector Math (zero external dependencies)
# ---------------------------------------------------------------------------

def v_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len(a: Vec3) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def v_norm(a: Vec3) -> Vec3:
    l = v_len(a)
    if l < 1e-12:
        return (1.0, 0.0, 0.0)
    return (a[0] / l, a[1] / l, a[2] / l)


def v_dist(a: Vec3, b: Vec3) -> float:
    return v_len(v_sub(a, b))


def world_to_local_point(pt: Vec3, orient: BeamOrientation) -> Vec3:
    d = v_sub(pt, orient.origin_world)
    return (
        v_dot(d, orient.x_axis_world),
        v_dot(d, orient.y_axis_world),
        v_dot(d, orient.z_axis_world),
    )


def world_to_local_vec(vec: Vec3, orient: BeamOrientation) -> Vec3:
    return (
        v_dot(vec, orient.x_axis_world),
        v_dot(vec, orient.y_axis_world),
        v_dot(vec, orient.z_axis_world),
    )


def clean_part_name(name: str) -> str:
    """Strip Fusion occurrence indices, version tags, and trailing copy numbers."""
    if not name:
        return "Unnamed Beam"
    s = name.split(":")[0]
    s = re.sub(r"\s+v\d+$", "", s)
    s = re.sub(r"\s*\(\d+\)$", "", s)
    s = re.sub(r"[_-]\d+$", "", s) if re.search(r"[_-]\d+$", s) and len(s) > 4 else s
    return s.strip() or name.strip()


def smart_snap(value: float, interval: float, enabled: bool) -> float:
    if not enabled or interval <= 0:
        return round(value, 1)
    snapped = round(value / interval) * interval
    return float(int(snapped)) if snapped == int(snapped) else round(snapped, 1)


def compute_rough_length(net_length_mm: float, config: BOMConfig) -> float:
    """Compute rough stock length from net finish length + optional allowance + ceiling snap."""
    target = net_length_mm + max(0.0, config.rough_length_allowance_mm)
    if config.use_snapping and config.snap_interval_mm > 0:
        step = config.snap_interval_mm
        return float(math.ceil((target - 1e-4) / step) * step)
    return float(math.ceil(target - 1e-4))


# ---------------------------------------------------------------------------
# PCA / Covariance Fallback (3x3 Jacobi Eigen-Solver in pure Python)
# ---------------------------------------------------------------------------

def _pca_axes(points: List[Vec3]) -> Tuple[Vec3, Vec3, Vec3]:
    """Return principal axes sorted from largest variance to smallest variance."""
    if len(points) < 3:
        return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

    n = float(len(points))
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    mz = sum(p[2] for p in points) / n

    c00 = c01 = c02 = c11 = c12 = c22 = 0.0
    for p in points:
        dx, dy, dz = p[0] - mx, p[1] - my, p[2] - mz
        c00 += dx * dx
        c01 += dx * dy
        c02 += dx * dz
        c11 += dy * dy
        c12 += dy * dz
        c22 += dz * dz

    a = [[c00, c01, c02], [c01, c11, c12], [c02, c12, c22]]
    v = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]

    for _ in range(30):
        # Find largest off-diagonal element
        p_idx, q_idx = 0, 1
        max_val = abs(a[0][1])
        for i, j in ((0, 2), (1, 2)):
            if abs(a[i][j]) > max_val:
                max_val = abs(a[i][j])
                p_idx, q_idx = i, j
        if max_val < 1e-12:
            break
        diff = a[q_idx][q_idx] - a[p_idx][p_idx]
        if abs(diff) < 1e-15:
            theta = math.pi / 4.0
        else:
            theta = 0.5 * math.atan2(2.0 * a[p_idx][q_idx], diff)
        c = math.cos(theta)
        s = math.sin(theta)
        # Rotate A
        for k in range(3):
            if k != p_idx and k != q_idx:
                akp = a[k][p_idx]
                akq = a[k][q_idx]
                a[k][p_idx] = a[p_idx][k] = c * akp - s * akq
                a[k][q_idx] = a[q_idx][k] = s * akp + c * akq
        app_v = a[p_idx][p_idx]
        aqq_v = a[q_idx][q_idx]
        apq_v = a[p_idx][q_idx]
        a[p_idx][p_idx] = c * c * app_v - 2.0 * s * c * apq_v + s * s * aqq_v
        a[q_idx][q_idx] = s * s * app_v + 2.0 * s * c * apq_v + c * c * aqq_v
        a[p_idx][q_idx] = a[q_idx][p_idx] = 0.0
        # Rotate eigenvectors
        for k in range(3):
            vkp = v[k][p_idx]
            vkq = v[k][q_idx]
            v[k][p_idx] = c * vkp - s * vkq
            v[k][q_idx] = s * vkp + c * vkq

    evals = [a[0][0], a[1][1], a[2][2]]
    order = sorted([0, 1, 2], key=lambda idx: evals[idx], reverse=True)
    e0 = v_norm((v[0][order[0]], v[1][order[0]], v[2][order[0]]))
    e1 = v_norm((v[0][order[1]], v[1][order[1]], v[2][order[1]]))
    e2 = v_norm(v_cross(e0, e1))
    e1 = v_norm(v_cross(e2, e0))
    return (e0, e1, e2)


# ---------------------------------------------------------------------------
# Oriented Bounding Box (OBB) & Flat-Side Alignment
# ---------------------------------------------------------------------------

def _collect_sample_points(body: RawBodyGeometry) -> List[Vec3]:
    """Collect all vertices + edge midpoints/arc samples for tight OBB bounds."""
    pts: List[Vec3] = []
    if body.vertices:
        pts.extend(body.vertices)
    for edge in body.edges:
        pts.append(edge.start)
        pts.append(edge.end)
        pts.append(edge.midpoint)
        # For circular/arc edges, also include extreme radial points along edge plane
        if edge.curve_type in ("arc", "circle") and edge.center and edge.radius_mm and edge.axis:
            ax = v_norm(edge.axis)
            r_vec = v_sub(edge.start, edge.center)
            if v_len(r_vec) > EPS:
                u = v_norm(r_vec)
                w = v_norm(v_cross(ax, u))
                if edge.curve_type == "circle":
                    for k in range(8):
                        ang = (2.0 * math.pi * k) / 8.0
                        pts.append(v_add(edge.center, v_add(v_scale(u, edge.radius_mm * math.cos(ang)),
                                                            v_scale(w, edge.radius_mm * math.sin(ang)))))
    for face in body.faces:
        if face.vertices:
            pts.extend(face.vertices)
        elif face.outer_loop_vertices:
            pts.extend(face.outer_loop_vertices)
    if not pts and body.bbox_min_mm and body.bbox_max_mm:
        mn, mx = body.bbox_min_mm, body.bbox_max_mm
        for x in (mn[0], mx[0]):
            for y in (mn[1], mx[1]):
                for z in (mn[2], mx[2]):
                    pts.append((x, y, z))
    return pts


def _project_extents(pts: List[Vec3], u: Vec3, v: Vec3, w: Vec3) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]:
    if not pts:
        return ((0.0, 0.0), (0.0, 0.0), (0.0, 0.0))
    xs = [v_dot(p, u) for p in pts]
    ys = [v_dot(p, v) for p in pts]
    zs = [v_dot(p, w) for p in pts]
    return ((min(xs), max(xs)), (min(ys), max(ys)), (min(zs), max(zs)))


def _any_perpendicular(u: Vec3) -> Vec3:
    ref = (1.0, 0.0, 0.0) if abs(u[0]) < 0.9 else (0.0, 1.0, 0.0)
    return v_norm(v_cross(u, ref))


def compute_beam_obb(body: RawBodyGeometry) -> Tuple[BeamOrientation, float, float, float]:
    """Align body to local flat beam coordinates: X=Length(L), Y=Width(b flat), Z=Thickness(a).

    Algorithm:
    1. Detect primary Length axis u_L from longest straight edges (clustered by parallel direction)
       with PCA / CAD principal-axes fallback for curved/bbox-only parts.
    2. Detect planar side faces perpendicular to u_L (|n . u_L| < 0.08) and weight directions
       by total planar area to lock onto the true flat wide side of the beam.
    3. Project all geometry vertices/arc samples onto (u_L, v1, v2) to get exact extents.
    4. Guarantee L >= b >= a? Specifically: keep the longest-edge direction as L (even for
       stubby blocks, if another axis is longer only swap when no clear beam edges exist),
       and ALWAYS place the WIDER cross-sectional dimension b along +Y (flat on XY) and the
       THINNER cross-sectional dimension a along +Z (vertical thickness).
    5. Optionally flip 180° around X so the side with more recessed features / holes faces UP (+Z).
    """
    pts = _collect_sample_points(body)

    # Step 1: Primary Length Axis u_L
    u_L: Optional[Vec3] = None
    line_clusters: List[Dict[str, object]] = []
    for edge in body.edges:
        if edge.curve_type != "line" or edge.length_mm < 1.0:
            continue
        d = v_sub(edge.end, edge.start)
        if v_len(d) < EPS:
            continue
        dn = v_norm(d)
        matched = False
        for cl in line_clusters:
            ref_dir: Vec3 = cl["dir"]  # type: ignore
            if abs(v_dot(dn, ref_dir)) > 0.9985:  # ~3 deg
                cl["total_len"] = cl["total_len"] + edge.length_mm  # type: ignore
                if edge.length_mm > cl["max_len"]:  # type: ignore
                    cl["max_len"] = edge.length_mm
                    cl["dir"] = dn
                matched = True
                break
        if not matched:
            line_clusters.append({"dir": dn, "max_len": edge.length_mm, "total_len": edge.length_mm})

    if line_clusters:
        # Favor longest individual straight edge, breaking ties by total parallel edge length
        best_cl = max(line_clusters, key=lambda c: (round(c["max_len"], 1), c["total_len"]))  # type: ignore
        u_L = best_cl["dir"]  # type: ignore

    # Also check cylinder axes for pure round tubes/pipes
    if u_L is None:
        cyl_faces = [f for f in body.faces if f.surface_type == "cylinder" and f.axis]
        if cyl_faces:
            biggest_cyl = max(cyl_faces, key=lambda f: f.area_mm2)
            u_L = v_norm(biggest_cyl.axis)  # type: ignore

    if u_L is None and body.principal_axes:
        # Pick axis with largest projected extent
        best_ext = -1.0
        for ax in body.principal_axes:
            an = v_norm(ax)
            xs = [v_dot(p, an) for p in pts] if pts else [0.0]
            ext = max(xs) - min(xs)
            if ext > best_ext:
                best_ext = ext
                u_L = an

    if u_L is None:
        e0, _, _ = _pca_axes(pts)
        u_L = e0

    # Canonicalize u_L sign deterministically (prefer +X, then +Y, then +Z)
    if abs(u_L[0]) > 0.1:
        if u_L[0] < 0:
            u_L = v_scale(u_L, -1.0)
    elif abs(u_L[1]) > 0.1:
        if u_L[1] < 0:
            u_L = v_scale(u_L, -1.0)
    elif u_L[2] < 0:
        u_L = v_scale(u_L, -1.0)

    # Step 2: Find planar face normals perpendicular to u_L, weighted by total area
    normal_clusters: List[Dict[str, object]] = []
    for face in body.faces:
        if face.surface_type != "plane" or not face.normal:
            continue
        n = v_norm(face.normal)
        if abs(v_dot(n, u_L)) > 0.08:
            continue
        # Remove tiny component along u_L to keep strictly orthogonal
        n_perp = v_norm(v_sub(n, v_scale(u_L, v_dot(n, u_L))))
        matched = False
        for cl in normal_clusters:
            ref_n: Vec3 = cl["dir"]  # type: ignore
            if abs(v_dot(n_perp, ref_n)) > 0.996:  # ~5 deg
                cl["area"] = cl["area"] + face.area_mm2  # type: ignore
                matched = True
                break
        if not matched:
            normal_clusters.append({"dir": n_perp, "area": face.area_mm2})

    if normal_clusters:
        best_normal_cl = max(normal_clusters, key=lambda c: c["area"])  # type: ignore
        v1 = best_normal_cl["dir"]  # type: ignore
        v2 = v_norm(v_cross(u_L, v1))
        v1 = v_norm(v_cross(v2, u_L))
    else:
        # Fallback: rotate around u_L in 3-deg increments to minimize cross-section area
        base_a = _any_perpendicular(u_L)
        base_b = v_norm(v_cross(u_L, base_a))
        best_area = float("inf")
        v1, v2 = base_a, base_b
        for deg in range(0, 90, 3):
            rad = math.radians(deg)
            ca, sa = math.cos(rad), math.sin(rad)
            cand1 = v_add(v_scale(base_a, ca), v_scale(base_b, sa))
            cand2 = v_norm(v_cross(u_L, cand1))
            _, (y0, y1), (z0, z1) = _project_extents(pts, u_L, cand1, cand2)
            area = (y1 - y0) * (z1 - z0)
            if area < best_area:
                best_area = area
                v1, v2 = cand1, cand2

    # Step 3: Measure extents along (u_L, v1, v2)
    (xmin, xmax), (y1min, y1max), (y2min, y2max) = _project_extents(pts, u_L, v1, v2)
    ext_L = xmax - xmin
    ext_1 = y1max - y1min
    ext_2 = y2max - y2min

    # If bounding-box-only (no edges), ensure longest axis is L
    if not body.edges:
        dims = [(ext_L, u_L), (ext_1, v1), (ext_2, v2)]
        dims.sort(key=lambda item: item[0], reverse=True)
        u_L = dims[0][1]
        v1 = dims[1][1]
        v2 = v_norm(v_cross(u_L, v1))
        (xmin, xmax), (y1min, y1max), (y2min, y2max) = _project_extents(pts, u_L, v1, v2)
        ext_L, ext_1, ext_2 = xmax - xmin, y1max - y1min, y2max - y2min

    # Step 4: Flat-Side Guarantee — assign WIDER cross-section (b) to +Y, THINNER (a) to +Z
    if ext_1 >= ext_2 - 1e-3:
        y_axis = v1
        z_axis = v_norm(v_cross(u_L, y_axis))
    else:
        y_axis = v2
        z_axis = v_norm(v_cross(u_L, y_axis))

    # Recompute exact extents in right-handed (u_L, y_axis, z_axis)
    (xmin, xmax), (ymin, ymax), (zmin, zmax) = _project_extents(pts, u_L, y_axis, z_axis)
    L = max(0.0, xmax - xmin)
    b = max(0.0, ymax - ymin)
    a = max(0.0, zmax - zmin)

    origin_world = v_add(
        v_add(v_scale(u_L, xmin), v_scale(y_axis, ymin)),
        v_scale(z_axis, zmin),
    )
    orient = BeamOrientation(
        origin_world=origin_world,
        x_axis_world=u_L,
        y_axis_world=y_axis,
        z_axis_world=z_axis,
        show_face_flipped=False,
    )

    # Step 5: Show-face preference — if more recessed pockets/countersinks face -Z than +Z,
    # roll 180° around X so the machined/show face faces UP (+Z) on the flat layout!
    if body.faces and a > 1.0:
        top_features = 0
        bot_features = 0
        for f in body.faces:
            fc = world_to_local_point(f.centroid, orient)
            if f.surface_type == "cone":
                if fc[2] > a * 0.5:
                    top_features += 3
                else:
                    bot_features += 3
            elif f.surface_type == "plane" and f.normal:
                nl = world_to_local_vec(v_norm(f.normal), orient)
                # Recessed horizontal shelf inside thickness (dado/lap joint/mortise bottom)
                if abs(nl[2]) > 0.95 and (0.5 < fc[2] < a - 0.5):
                    if nl[2] > 0:
                        top_features += 2
                    else:
                        bot_features += 2
        if bot_features > top_features:
            # Flip 180° around X: y' = -y, z' = -z (still right-handed!)
            y_axis = v_scale(y_axis, -1.0)
            z_axis = v_scale(z_axis, -1.0)
            (xmin, xmax), (ymin, ymax), (zmin, zmax) = _project_extents(pts, u_L, y_axis, z_axis)
            origin_world = v_add(
                v_add(v_scale(u_L, xmin), v_scale(y_axis, ymin)),
                v_scale(z_axis, zmin),
            )
            orient = BeamOrientation(
                origin_world=origin_world,
                x_axis_world=u_L,
                y_axis_world=y_axis,
                z_axis_world=z_axis,
                show_face_flipped=True,
            )

    return orient, L, b, a


def classify_beam(L: float, b: float, a: float, config: BOMConfig) -> bool:
    """Return True if dimensions meet configured beam aspect-ratio criteria."""
    if L <= 1.0 or b <= 0.1 or a <= 0.1:
        return False
    return (L / b) >= config.min_aspect_ratio_width and (L / a) >= config.min_aspect_ratio_thickness


def detect_hollow_profile(body: RawBodyGeometry, L: float, b: float, a: float) -> Tuple[bool, str]:
    """Detect whether the solid is a hollow tube (RHS/SHS/pipe) vs solid or notched beam."""
    obb_vol = L * b * a
    if obb_vol <= 1.0 or body.volume_mm3 <= 0.0:
        return False, "Solid"
    fill_ratio = body.volume_mm3 / obb_vol

    # Check if any end face has inner loops (classic hollow tube / RHS / SHS)
    has_inner_loop = any(f.inner_loop_count > 0 for f in body.faces)
    if has_inner_loop and fill_ratio < 0.72:
        if abs(b - a) <= max(1.5, 0.03 * b):
            return True, "Hollow Tube (SHS)"
        return True, "Hollow Tube (RHS)"
    if fill_ratio < 0.55:
        return True, "Hollow / Structural Profile"
    if fill_ratio < 0.90:
        return False, "Notched / Mitered Solid"
    return False, "Solid"


# ---------------------------------------------------------------------------
# 2D Projected Outlines (Flat XY View & Side-Thickness XZ View)
# ---------------------------------------------------------------------------

def _convex_hull_2d(points: List[Vec2]) -> List[Vec2]:
    """Monotone chain 2D convex hull (fallback when no planar face loop exists)."""
    pts = sorted(set((round(p[0], 2), round(p[1], 2)) for p in points))
    if len(pts) <= 2:
        return pts

    def cross(o: Vec2, a: Vec2, b: Vec2) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: List[Vec2] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: List[Vec2] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def extract_2d_profiles(
    body: RawBodyGeometry,
    orient: BeamOrientation,
    L: float,
    b: float,
    a: float,
) -> Tuple[List[List[Vec2]], List[List[Vec2]], List[Dict[str, object]]]:
    """Extract 2D flat-side (XY) and side-thickness (XZ) outlines + flat arcs for drawings/DXF."""
    flat_contours: List[List[Vec2]] = []
    side_contours: List[List[Vec2]] = []
    flat_arcs: List[Dict[str, object]] = []

    # 1. Extract outer loops from top/bottom flat faces (|n_z| > 0.98) for exact miter/notched XY shape
    top_faces = []
    for f in body.faces:
        if f.surface_type != "plane" or not f.normal:
            continue
        nl = world_to_local_vec(v_norm(f.normal), orient)
        if abs(nl[2]) > 0.98 and f.outer_loop_vertices and len(f.outer_loop_vertices) >= 3:
            top_faces.append(f)

    if top_faces:
        # Pick largest flat face (top or bottom) as primary outline; include secondary if bevel shifts it
        top_faces.sort(key=lambda f: f.area_mm2, reverse=True)
        seen_sigs = set()
        for f in top_faces[:2]:
            poly = [(round(world_to_local_point(p, orient)[0], 2),
                     round(world_to_local_point(p, orient)[1], 2)) for p in f.outer_loop_vertices]
            sig = tuple(sorted(poly))
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                flat_contours.append(poly)

    # 2. Extract exact arcs in XY plane (from edges whose axis is parallel to Z)
    seen_arcs = set()
    for edge in body.edges:
        if edge.curve_type in ("arc", "circle") and edge.center and edge.radius_mm and edge.axis:
            ax_l = world_to_local_vec(v_norm(edge.axis), orient)
            if abs(ax_l[2]) > 0.95:
                c_l = world_to_local_point(edge.center, orient)
                s_l = world_to_local_point(edge.start, orient)
                e_l = world_to_local_point(edge.end, orient)
                m_l = world_to_local_point(edge.midpoint, orient)
                key = (round(c_l[0], 1), round(c_l[1], 1), round(edge.radius_mm, 1), edge.curve_type)
                if key not in seen_arcs:
                    seen_arcs.add(key)
                    flat_arcs.append({
                        "type": edge.curve_type,
                        "cx": round(c_l[0], 2),
                        "cy": round(c_l[1], 2),
                        "r": round(edge.radius_mm, 2),
                        "sx": round(s_l[0], 2),
                        "sy": round(s_l[1], 2),
                        "ex": round(e_l[0], 2),
                        "ey": round(e_l[1], 2),
                        "mx": round(m_l[0], 2),
                        "my": round(m_l[1], 2),
                    })

    # Fallback flat contour if no planar face loop was available
    if not flat_contours:
        pts_all = _collect_sample_points(body)
        if pts_all:
            pts_xy = [(world_to_local_point(p, orient)[0], world_to_local_point(p, orient)[1]) for p in pts_all]
            hull = _convex_hull_2d(pts_xy)
            if len(hull) >= 3:
                flat_contours.append(hull)
        if not flat_contours:
            flat_contours.append([(0.0, 0.0), (L, 0.0), (L, b), (0.0, b)])

    # 3. Extract side-thickness (XZ) contours from front/back narrow faces (|n_y| > 0.98)
    side_faces = []
    for f in body.faces:
        if f.surface_type != "plane" or not f.normal:
            continue
        nl = world_to_local_vec(v_norm(f.normal), orient)
        if abs(nl[1]) > 0.98 and f.outer_loop_vertices and len(f.outer_loop_vertices) >= 3:
            side_faces.append(f)

    if side_faces:
        side_faces.sort(key=lambda f: f.area_mm2, reverse=True)
        seen_sigs = set()
        for f in side_faces[:2]:
            poly = [(round(world_to_local_point(p, orient)[0], 2),
                     round(world_to_local_point(p, orient)[2], 2)) for p in f.outer_loop_vertices]
            sig = tuple(sorted(poly))
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                side_contours.append(poly)

    if not side_contours:
        pts_all = _collect_sample_points(body)
        if pts_all:
            pts_xz = [(world_to_local_point(p, orient)[0], world_to_local_point(p, orient)[2]) for p in pts_all]
            hull = _convex_hull_2d(pts_xz)
            if len(hull) >= 3:
                side_contours.append(hull)
        if not side_contours:
            side_contours.append([(0.0, 0.0), (L, 0.0), (L, a), (0.0, a)])

    return flat_contours, side_contours, flat_arcs
