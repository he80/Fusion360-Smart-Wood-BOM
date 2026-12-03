"""SolidCraft Adapter — bridges SolidCraft CLI (.sc / script.json), MCP JSON, and STEP B-Rep files
into the exact same CAD-agnostic RawBodyGeometry pipeline as Autodesk Fusion 360.

Workflow:
  1. Invokes `solidcraft-cli eval <input> --json-out eval.json` for exact mass properties
     (volume_mm3, area_mm2, center_of_mass, material, name, bbox).
  2. For `.sc` or `script.json`, also exports STEP (`solidcraft-cli run <input> --out temp.step`)
     and parses ISO 10303-21 STEP B-Rep entities (MANIFOLD_SOLID_BREP, ADVANCED_FACE, PLANE,
     CYLINDRICAL_SURFACE, CONICAL_SURFACE, EDGE_CURVE, LINE, CIRCLE, CARTESIAN_POINT) in pure
     Python so SolidCraft parts receive FULL angle, partial-radius, hole, cutout, and chirality analysis!
  3. Also supports direct `.step` files and pre-evaluated SolidCraft/MCP JSON payloads.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from ..schema import RawBodyGeometry, RawEdge, RawFace, Vec3

DEFAULT_SOLIDCRAFT_CLI = r"C:\Program Files\SolidCraft\solidcraft-cli.exe"


# ---------------------------------------------------------------------------
# Pure-Python ISO 10303-21 STEP AP203/AP214 B-Rep Parser
# ---------------------------------------------------------------------------

_STEP_ENTITY_RE = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*;", re.S)
_REF_RE = re.compile(r"#(\d+)")


def _split_step_args(arg_str: str) -> List[str]:
    """Split top-level comma-separated STEP arguments respecting nested parentheses and quotes."""
    args: List[str] = []
    depth = 0
    in_str = False
    buf: List[str] = []
    for ch in arg_str:
        if ch == "'":
            in_str = not in_str
            buf.append(ch)
        elif not in_str and ch == "(":
            depth += 1
            buf.append(ch)
        elif not in_str and ch == ")":
            depth -= 1
            buf.append(ch)
        elif not in_str and ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        args.append("".join(buf).strip())
    return args


def _parse_step_tuple_floats(s: str) -> Vec3:
    inner = s.strip().strip("()")
    nums = [float(x.strip()) for x in inner.split(",") if x.strip()]
    while len(nums) < 3:
        nums.append(0.0)
    return (nums[0], nums[1], nums[2])


def _parse_step_refs(s: str) -> List[int]:
    return [int(m) for m in _REF_RE.findall(s)]


def _parse_step_string(s: str) -> str:
    return s.strip().strip("'")


def parse_step_brep(step_path: str) -> List[RawBodyGeometry]:
    """Parse MANIFOLD_SOLID_BREP solids from a STEP (.step/.stp) file into RawBodyGeometry list."""
    with open(step_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Strip STEP block comments /* ... */
    content = re.sub(r"/\*.*?\*/", "", content, flags=re.S)

    data_idx = content.find("DATA;")
    end_idx = content.find("ENDSEC;", data_idx if data_idx >= 0 else 0)
    data_block = content[data_idx + 5:end_idx] if (data_idx >= 0 and end_idx > data_idx) else content

    # Reconstruct semicolon-terminated statements
    entities: Dict[int, Tuple[str, str]] = {}
    for stmt in data_block.split(";"):
        stmt = stmt.strip()
        if not stmt.startswith("#"):
            continue
        m = _STEP_ENTITY_RE.match(stmt + ";")
        if m:
            entities[int(m.group(1))] = (m.group(2), m.group(3))

    def get_point(eid: int) -> Vec3:
        etype, raw = entities.get(eid, ("", ""))
        if etype == "CARTESIAN_POINT":
            args = _split_step_args(raw)
            if len(args) >= 2:
                return _parse_step_tuple_floats(args[1])
        if etype == "VERTEX_POINT":
            args = _split_step_args(raw)
            if len(args) >= 2:
                refs = _parse_step_refs(args[1])
                if refs:
                    return get_point(refs[0])
        return (0.0, 0.0, 0.0)

    def get_dir(eid: int) -> Vec3:
        etype, raw = entities.get(eid, ("", ""))
        if etype == "DIRECTION":
            args = _split_step_args(raw)
            if len(args) >= 2:
                return _parse_step_tuple_floats(args[1])
        return (0.0, 0.0, 1.0)

    def get_axis2(eid: int) -> Tuple[Vec3, Vec3]:
        """Return (origin, z_axis_direction) for AXIS2_PLACEMENT_3D."""
        etype, raw = entities.get(eid, ("", ""))
        if etype == "AXIS2_PLACEMENT_3D":
            args = _split_step_args(raw)
            org = get_point(_parse_step_refs(args[1])[0]) if len(args) > 1 and _parse_step_refs(args[1]) else (0.0, 0.0, 0.0)
            zdir = get_dir(_parse_step_refs(args[2])[0]) if len(args) > 2 and _parse_step_refs(args[2]) else (0.0, 0.0, 1.0)
            return org, zdir
        return ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))

    def extract_edge(ec_id: int) -> Optional[RawEdge]:
        etype, raw = entities.get(ec_id, ("", ""))
        if etype != "EDGE_CURVE":
            return None
        args = _split_step_args(raw)
        if len(args) < 4:
            return None
        r1 = _parse_step_refs(args[1])
        r2 = _parse_step_refs(args[2])
        rc = _parse_step_refs(args[3])
        p1 = get_point(r1[0]) if r1 else (0.0, 0.0, 0.0)
        p2 = get_point(r2[0]) if r2 else p1
        mid = ((p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5, (p1[2] + p2[2]) * 0.5)
        dist = math.sqrt((p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2 + (p2[2] - p1[2]) ** 2)

        ctype = "other"
        radius: Optional[float] = None
        center: Optional[Vec3] = None
        axis: Optional[Vec3] = None
        is_closed = False

        if rc:
            ge_type, ge_raw = entities.get(rc[0], ("", ""))
            if ge_type == "LINE":
                ctype = "line"
            elif ge_type == "CIRCLE":
                gargs = _split_step_args(ge_raw)
                ax_refs = _parse_step_refs(gargs[1]) if len(gargs) > 1 else []
                if ax_refs:
                    center, axis = get_axis2(ax_refs[0])
                radius = float(gargs[2]) if len(gargs) > 2 else 0.0
                if dist < 1e-4:
                    ctype = "circle"
                    is_closed = True
                    dist = 2.0 * math.pi * radius
                else:
                    ctype = "arc"
                    # Approximate arc midpoint on circle
                    if center and radius > 0:
                        vx, vy, vz = mid[0] - center[0], mid[1] - center[1], mid[2] - center[2]
                        vl = math.sqrt(vx * vx + vy * vy + vz * vz)
                        if vl > 1e-6:
                            mid = (center[0] + vx * radius / vl, center[1] + vy * radius / vl, center[2] + vz * radius / vl)
            elif "B_SPLINE" in ge_type:
                ctype = "spline"

        return RawEdge(
            curve_type=ctype,
            start=p1,
            end=p2,
            midpoint=mid,
            length_mm=dist,
            radius_mm=radius,
            center=center,
            axis=axis,
            is_closed=is_closed,
        )

    def extract_face(af_id: int) -> Tuple[Optional[RawFace], List[int]]:
        etype, raw = entities.get(af_id, ("", ""))
        if etype != "ADVANCED_FACE":
            return None, []
        args = _split_step_args(raw)
        if len(args) < 4:
            return None, []
        bound_ids = _parse_step_refs(args[1])
        surf_refs = _parse_step_refs(args[2])
        same_sense = args[3].strip().upper() == ".T."

        outer_verts: List[Vec3] = []
        all_verts: List[Vec3] = []
        edge_ids: List[int] = []
        inner_loops = 0

        for bid in bound_ids:
            btype, braw = entities.get(bid, ("", ""))
            bargs = _split_step_args(braw)
            is_outer = btype == "FACE_OUTER_BOUND"
            if not is_outer:
                inner_loops += 1
            loop_refs = _parse_step_refs(bargs[1]) if len(bargs) > 1 else []
            for lid in loop_refs:
                ltype, lraw = entities.get(lid, ("", ""))
                if ltype != "EDGE_LOOP":
                    continue
                largs = _split_step_args(lraw)
                oe_refs = _parse_step_refs(largs[1]) if len(largs) > 1 else []
                for oeid in oe_refs:
                    oetype, oeraw = entities.get(oeid, ("", ""))
                    if oetype != "ORIENTED_EDGE":
                        continue
                    oeargs = _split_step_args(oeraw)
                    ec_refs = _parse_step_refs(oeargs[3]) if len(oeargs) > 3 else []
                    orient_flag = oeargs[4].strip().upper() == ".T." if len(oeargs) > 4 else True
                    if ec_refs:
                        ecid = ec_refs[0]
                        edge_ids.append(ecid)
                        _, ecraw = entities.get(ecid, ("", ""))
                        ecargs = _split_step_args(ecraw)
                        vref = _parse_step_refs(ecargs[1] if orient_flag else ecargs[2]) if len(ecargs) > 2 else []
                        if vref:
                            pt = get_point(vref[0])
                            all_verts.append(pt)
                            if is_outer:
                                outer_verts.append(pt)

        if not outer_verts:
            outer_verts = list(all_verts)

        centroid: Vec3 = (0.0, 0.0, 0.0)
        if all_verts:
            n = float(len(all_verts))
            centroid = (
                sum(p[0] for p in all_verts) / n,
                sum(p[1] for p in all_verts) / n,
                sum(p[2] for p in all_verts) / n,
            )

        # Estimate planar polygon area via Newell/shoelace projection
        area_mm2 = _polygon_area_3d(outer_verts) if len(outer_verts) >= 3 else 0.0

        stype = "other"
        normal: Optional[Vec3] = None
        axis: Optional[Vec3] = None
        origin: Optional[Vec3] = None
        radius_mm: Optional[float] = None
        half_angle: Optional[float] = None
        is_concave = False

        if surf_refs:
            s_type, s_raw = entities.get(surf_refs[0], ("", ""))
            s_args = _split_step_args(s_raw)
            ax_refs = _parse_step_refs(s_args[1]) if len(s_args) > 1 else []
            org, zdir = get_axis2(ax_refs[0]) if ax_refs else ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
            if s_type == "PLANE":
                stype = "plane"
                origin = org
                normal = zdir if same_sense else (-zdir[0], -zdir[1], -zdir[2])
            elif s_type == "CYLINDRICAL_SURFACE":
                stype = "cylinder"
                origin = org
                axis = zdir
                radius_mm = float(s_args[2]) if len(s_args) > 2 else 0.0
                # In STEP, cylindrical surface normal points outward radially; same_sense=.F. => inward (hole)
                is_concave = not same_sense
            elif s_type == "CONICAL_SURFACE":
                stype = "cone"
                origin = org
                axis = zdir
                radius_mm = float(s_args[2]) if len(s_args) > 2 else 0.0
                half_angle = round(math.degrees(float(s_args[3])), 2) if len(s_args) > 3 else 45.0
                is_concave = True
            elif s_type == "TOROIDAL_SURFACE":
                stype = "torus"
                origin = org
                axis = zdir
                radius_mm = float(s_args[3]) if len(s_args) > 3 else 0.0

        face = RawFace(
            surface_type=stype,
            area_mm2=area_mm2,
            centroid=centroid,
            normal=normal,
            axis=axis,
            origin=origin,
            radius_mm=radius_mm,
            half_angle_deg=half_angle,
            is_concave=is_concave,
            vertices=all_verts,
            outer_loop_vertices=outer_verts,
            inner_loop_count=inner_loops,
        )
        return face, edge_ids

    # Extract each MANIFOLD_SOLID_BREP
    solids: List[RawBodyGeometry] = []
    solid_idx = 0
    for eid, (etype, raw) in entities.items():
        if etype != "MANIFOLD_SOLID_BREP":
            continue
        solid_idx += 1
        args = _split_step_args(raw)
        sname = _parse_step_string(args[0]) if args else ""
        if not sname:
            sname = f"Solid_{solid_idx}"
        shell_refs = _parse_step_refs(args[1]) if len(args) > 1 else []
        faces: List[RawFace] = []
        edge_id_set = set()
        for sh_id in shell_refs:
            sh_type, sh_raw = entities.get(sh_id, ("", ""))
            if sh_type != "CLOSED_SHELL":
                continue
            sh_args = _split_step_args(sh_raw)
            face_refs = _parse_step_refs(sh_args[1]) if len(sh_args) > 1 else []
            for fid in face_refs:
                face_obj, eids = extract_face(fid)
                if face_obj:
                    faces.append(face_obj)
                    edge_id_set.update(eids)

        edges: List[RawEdge] = []
        for ecid in sorted(edge_id_set):
            eobj = extract_edge(ecid)
            if eobj:
                edges.append(eobj)

        verts: List[Vec3] = []
        for f in faces:
            verts.extend(f.vertices)

        bb_min = bb_max = None
        if verts:
            bb_min = (min(p[0] for p in verts), min(p[1] for p in verts), min(p[2] for p in verts))
            bb_max = (max(p[0] for p in verts), max(p[1] for p in verts), max(p[2] for p in verts))

        solids.append(
            RawBodyGeometry(
                source_id=f"step_{eid}",
                name=sname,
                source_type="Body",
                cad_source="solidcraft",
                faces=faces,
                edges=edges,
                vertices=verts,
                bbox_min_mm=bb_min,
                bbox_max_mm=bb_max,
            )
        )

    return solids


def _polygon_area_3d(pts: List[Vec3]) -> float:
    if len(pts) < 3:
        return 0.0
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        p1 = pts[i]
        p2 = pts[(i + 1) % n]
        nx += (p1[1] - p2[1]) * (p1[2] + p2[2])
        ny += (p1[2] - p2[2]) * (p1[0] + p2[0])
        nz += (p1[0] - p2[0]) * (p1[1] + p2[1])
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


# ---------------------------------------------------------------------------
# SolidCraft CLI / MCP Bridge
# ---------------------------------------------------------------------------

def _find_solidcraft_cli(cli_path: Optional[str] = None) -> str:
    if cli_path and os.path.isfile(cli_path):
        return cli_path
    if os.path.isfile(DEFAULT_SOLIDCRAFT_CLI):
        return DEFAULT_SOLIDCRAFT_CLI
    return "solidcraft-cli"


def parse_solidcraft_eval_json(
    eval_data: Dict[str, Any],
    step_bodies: Optional[List[RawBodyGeometry]] = None,
) -> List[RawBodyGeometry]:
    """Merge SolidCraft `eval` JSON mass properties with optional parsed STEP B-Rep geometry."""
    eval_bodies = eval_data.get("bodies", [])
    results: List[RawBodyGeometry] = []

    for idx, eb in enumerate(eval_bodies):
        name = str(eb.get("name", f"Body{idx + 1}"))
        mat = str(eb.get("material", "Default"))
        if mat.lower() == "default":
            mat = ""
        vol = float(eb.get("volume_mm3", 0.0))
        area = float(eb.get("area_mm2", 0.0))
        com_raw = eb.get("center_of_mass", [0.0, 0.0, 0.0])
        com: Vec3 = (float(com_raw[0]), float(com_raw[1]), float(com_raw[2]))
        bbox = eb.get("bbox", {})
        bmin_r = bbox.get("min")
        bmax_r = bbox.get("max")
        bmin = (float(bmin_r[0]), float(bmin_r[1]), float(bmin_r[2])) if bmin_r else None
        bmax = (float(bmax_r[0]), float(bmax_r[1]), float(bmax_r[2])) if bmax_r else None

        # Pair with parsed STEP solid (by index or matching name) to attach full B-Rep faces/edges
        matched_step: Optional[RawBodyGeometry] = None
        if step_bodies:
            for sb in step_bodies:
                if sb.name == name:
                    matched_step = sb
                    break
            if matched_step is None and idx < len(step_bodies):
                matched_step = step_bodies[idx]

        if matched_step:
            matched_step.name = name
            matched_step.material_raw = mat or matched_step.material_raw
            matched_step.volume_mm3 = vol if vol > 0 else matched_step.volume_mm3
            matched_step.surface_area_mm2 = area if area > 0 else matched_step.surface_area_mm2
            matched_step.centroid_mm = com
            if bmin:
                matched_step.bbox_min_mm = bmin
            if bmax:
                matched_step.bbox_max_mm = bmax
            results.append(matched_step)
        else:
            results.append(
                RawBodyGeometry(
                    source_id=f"sc_body_{idx + 1}",
                    name=name,
                    source_type="Body",
                    cad_source="solidcraft",
                    material_raw=mat,
                    volume_mm3=vol,
                    surface_area_mm2=area,
                    centroid_mm=com,
                    bbox_min_mm=bmin,
                    bbox_max_mm=bmax,
                )
            )

    if not results and step_bodies:
        return step_bodies
    return results


def load_from_solidcraft(
    input_path: str,
    cli_path: Optional[str] = None,
    use_step_brep: bool = True,
) -> List[RawBodyGeometry]:
    """Load beams from a SolidCraft `.sc`, `script.json`, `.step`, or pre-exported `eval.json` file."""
    ext = os.path.splitext(input_path)[1].lower()
    cli = _find_solidcraft_cli(cli_path)

    # Direct pre-computed eval JSON check
    if ext == ".json":
        with open(input_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if isinstance(payload, dict) and "bodies" in payload:
            return parse_solidcraft_eval_json(payload)

    with tempfile.TemporaryDirectory(prefix="solidcraft_bom_") as tmpdir:
        eval_json_path = os.path.join(tmpdir, "eval.json")
        step_path = input_path if ext in (".step", ".stp") else os.path.join(tmpdir, "export.step")

        # 1. Run `solidcraft-cli eval` for exact mass properties (volume, area, CoG, material)
        eval_data: Dict[str, Any] = {}
        try:
            proc = subprocess.run(
                [cli, "eval", input_path, "--json-out", eval_json_path, "--quiet"],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if proc.returncode == 0 and os.path.isfile(eval_json_path):
                with open(eval_json_path, "r", encoding="utf-8") as f:
                    eval_data = json.load(f)
        except Exception:
            eval_data = {}

        # 2. Export STEP if input is .sc or script.json so we get full B-Rep faces/edges/angles/radii
        step_bodies: List[RawBodyGeometry] = []
        if use_step_brep:
            if ext not in (".step", ".stp"):
                try:
                    cmd = [cli, "run", input_path, "--out", step_path] if ext == ".json" else [cli, "eval", input_path]
                    if ext == ".json":
                        subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                    elif ext == ".sc":
                        # Export .sc to STEP via a 1-step empty run with --in <file.sc> --out <step>
                        empty_script = os.path.join(tmpdir, "noop.json")
                        with open(empty_script, "w", encoding="utf-8") as ef:
                            json.dump([], ef)
                        subprocess.run(
                            [cli, "run", empty_script, "--in", input_path, "--out", step_path],
                            capture_output=True,
                            text=True,
                            timeout=120,
                        )
                except Exception:
                    pass
            if os.path.isfile(step_path):
                try:
                    step_bodies = parse_step_brep(step_path)
                except Exception:
                    step_bodies = []

        return parse_solidcraft_eval_json(eval_data, step_bodies=step_bodies)
