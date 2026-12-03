"""Beam analysis, grouping (with LH/RH chirality split), weight/CoG, coating area, pricing, and fasteners."""

from __future__ import annotations

import math
from typing import Dict, List, Tuple

from .config import BOMConfig, MaterialSpec
from .features import (
    compute_chirality,
    detect_cutouts,
    detect_end_features,
    detect_holes,
    summarize_end_features,
)
from .geometry import (
    classify_beam,
    clean_part_name,
    compute_beam_obb,
    compute_rough_length,
    detect_hollow_profile,
    extract_2d_profiles,
    smart_snap,
    world_to_local_point,
)
from .schema import (
    BeamGroup,
    BeamRecord,
    FastenerScheduleItem,
    MaterialCoatingSummary,
    RawBodyGeometry,
)


def calculate_unit_cost(
    spec: MaterialSpec,
    volume_m3: float,
    weight_kg: float,
    length_mm: float,
) -> float:
    """Compute material cost using the material's configured pricing mode (per_m3 / per_kg / per_m)."""
    mode = spec.pricing_mode.lower()
    if mode == "per_kg":
        return weight_kg * spec.unit_price
    if mode == "per_m":
        return (length_mm / 1000.0) * spec.unit_price
    return volume_m3 * spec.unit_price


def analyze_raw_body(body: RawBodyGeometry, config: BOMConfig) -> BeamRecord:
    """Run full OBB alignment, feature detection, chirality, weight, CoG, and 2D profile extraction."""
    orient, L, b, a = compute_beam_obb(body)
    is_beam = classify_beam(L, b, a, config)
    is_hollow, profile_label = detect_hollow_profile(body, L, b, a)

    net_L = round(L, 1)
    rough_L = compute_rough_length(net_L, config)
    active_L = rough_L if config.use_rough_length else net_L

    b_disp = smart_snap(b, config.snap_interval_mm, config.use_snapping)
    a_disp = smart_snap(a, config.snap_interval_mm, config.use_snapping)

    mat_spec = config.resolve_material(body.material_raw or body.appearance_name)

    # True B-Rep solid volume & surface area (fallback to OBB if CAD didn't supply)
    vol_mm3 = body.volume_mm3 if body.volume_mm3 > 0 else (L * b * a)
    area_mm2 = body.surface_area_mm2 if body.surface_area_mm2 > 0 else 2.0 * (L * b + L * a + b * a)
    area_m2 = area_mm2 / 1e6

    unit_weight_kg = (vol_mm3 / 1e9) * mat_spec.density_kg_m3
    cog_local = world_to_local_point(body.centroid_mm, orient)
    # Clamp CoG nicely inside [0, L] x [0, b] x [0, a] in case centroid wasn't supplied
    if body.centroid_mm == (0.0, 0.0, 0.0) and (cog_local[0] < -1.0 or cog_local[0] > L + 1.0):
        cog_local = (L * 0.5, b * 0.5, a * 0.5)
    else:
        cog_local = (
            max(0.0, min(L, round(cog_local[0], 1))),
            max(0.0, min(b, round(cog_local[1], 1))),
            max(0.0, min(a, round(cog_local[2], 1))),
        )
    show_cog = unit_weight_kg > config.heavy_beam_cog_threshold_kg

    # End angles & radii (with Full vs. Partial width span detection)
    left_feats, right_feats = detect_end_features(body, orient, L, b, a, config)
    left_sum, right_sum, has_partial, partial_status = summarize_end_features(left_feats, right_feats)

    # Internal cutouts & drill holes
    holes = detect_holes(body, orient, L, b, a)
    cutouts = detect_cutouts(body, orient, L, b, a)

    # Trigger projected side-thickness profile if bevel, compound angle, depth-varying cutout, or edge hole
    has_bevel = any((ef.bevel_deg or 0.0) > 0.5 for ef in (left_feats + right_feats))
    has_depth_cutout = any(c.varies_in_depth for c in cutouts)
    has_edge_hole = any(h.face_side == "edge" for h in holes)
    needs_side = has_bevel or has_depth_cutout or has_edge_hole

    # Chirality (LH / RH)
    handedness, family_key, proper_sig, mirror_sig = compute_chirality(
        L, b, a, left_feats, right_feats, holes, cutouts
    )

    # 2D Outlines for SVG / PDF / DXF
    flat_out, side_out, flat_arcs = extract_2d_profiles(body, orient, L, b, a)

    return BeamRecord(
        source_id=body.source_id,
        raw_name=body.name,
        clean_name=clean_part_name(body.name),
        source_type=body.source_type,
        cad_source=body.cad_source,
        material_raw=body.material_raw or mat_spec.name,
        material_resolved=mat_spec.name,
        material_category=mat_spec.category,
        is_beam=is_beam,
        is_hollow=is_hollow,
        profile_label=profile_label,
        net_length_mm=net_L,
        rough_length_mm=rough_L,
        cut_length_mm=active_L,
        width_b_mm=round(b, 1),
        thickness_a_mm=round(a, 1),
        width_b_display_mm=b_disp,
        thickness_a_display_mm=a_disp,
        volume_mm3=vol_mm3,
        surface_area_mm2=area_mm2,
        surface_area_m2=round(area_m2, 4),
        density_kg_m3=mat_spec.density_kg_m3,
        unit_weight_kg=round(unit_weight_kg, 3),
        cog_local_mm=cog_local,
        show_cog_marker=show_cog,
        left_end_features=left_feats,
        right_end_features=right_feats,
        left_end_summary=left_sum,
        right_end_summary=right_sum,
        has_partial_end_feature=has_partial,
        partial_status=partial_status,
        holes=holes,
        cutouts=cutouts,
        needs_side_profile=needs_side,
        handedness=handedness,
        chirality_family_key=family_key,
        proper_signature=proper_sig,
        mirror_signature=mirror_sig,
        flat_outline_2d=flat_out,
        side_outline_2d=side_out,
        flat_arcs_2d=flat_arcs,
        orientation=orient,
        native_ref=body.native_ref,
    )


def _summarize_cutouts(beam: BeamRecord) -> str:
    if not beam.cutouts:
        return "None"
    parts = []
    for c in beam.cutouts:
        parts.append(f"{c.cutout_type} {c.length_mm:.0f}x{c.width_mm:.0f}x{c.depth_mm:.0f} @{c.x_start_mm:.0f}mm")
    return "; ".join(parts)


def _summarize_holes(beam: BeamRecord) -> str:
    if not beam.holes:
        return "None"
    counts: Dict[Tuple[float, bool, bool, str], int] = {}
    for h in beam.holes:
        k = (round(h.diameter_mm, 1), h.has_countersink, h.is_through, h.face_side)
        counts[k] = counts.get(k, 0) + 1
    parts = []
    for (dia, cs, thru, side), cnt in sorted(counts.items()):
        tag = "CSK" if cs else ("THRU" if thru else "BLIND")
        side_tag = "" if side == "flat" else f" [{side}]"
        parts.append(f"{cnt}x Ø{dia:g} ({tag}){side_tag}")
    return ", ".join(parts)


def _build_end_notes(beam: BeamRecord) -> str:
    notes: List[str] = []
    for side_label, feats in (("Left", beam.left_end_features), ("Right", beam.right_end_features)):
        non_sq = [f for f in feats if not (f.feature_type == "angle" and f.cut_kind == "square")]
        if non_sq:
            notes.append(f"{side_label}: " + ", ".join(f.detailed_label() for f in non_sq))
    return " | ".join(notes) if notes else "Square both ends"


def group_beams(beams: List[BeamRecord], config: BOMConfig) -> List[BeamGroup]:
    """Group identical beams by Material, Cross-Section (a x b), Length (L), and exact chirality signature.

    Asymmetric LH/RH mirrored beams are kept strictly separate and paired with `-LH` / `-RH` IDs.
    """
    buckets: Dict[str, List[BeamRecord]] = {}
    for beam in beams:
        # Quantized grouping key: identical geometry + proper rotation signature (keeps LH & RH separate!)
        gkey = "|".join([
            beam.material_resolved,
            beam.profile_label,
            f"{beam.width_b_display_mm:.1f}",
            f"{beam.thickness_a_display_mm:.1f}",
            f"{beam.cut_length_mm:.1f}",
            beam.proper_signature,
        ])
        buckets.setdefault(gkey, []).append(beam)

    # Identify chiral pairs that share the same material, section, length, and mirror-invariant family
    family_map: Dict[Tuple[str, str, float, float, float, str], List[str]] = {}
    for gkey, members in buckets.items():
        rep = members[0]
        if rep.handedness in ("LH", "RH"):
            fkey = (
                rep.material_resolved,
                rep.profile_label,
                rep.width_b_display_mm,
                rep.thickness_a_display_mm,
                rep.cut_length_mm,
                rep.chirality_family_key,
            )
            family_map.setdefault(fkey, []).append(gkey)

    groups: List[BeamGroup] = []
    for gkey, members in buckets.items():
        rep = members[0]
        qty = len(members)
        spec = config.resolve_material(rep.material_resolved)

        # Prefer most common clean name in the bucket
        name_counts: Dict[str, int] = {}
        for m in members:
            name_counts[m.clean_name] = name_counts.get(m.clean_name, 0) + 1
        best_name = max(name_counts.items(), key=lambda kv: kv[1])[0]

        unit_vol_m3 = rep.volume_mm3 / 1e9
        total_vol_m3 = unit_vol_m3 * qty
        unit_wt = rep.unit_weight_kg
        total_wt = round(unit_wt * qty, 3)
        unit_area = rep.surface_area_m2
        total_area = round(unit_area * qty, 4)

        unit_cost = calculate_unit_cost(spec, unit_vol_m3, unit_wt, rep.cut_length_mm)
        total_cost = round(unit_cost * qty, 2)

        groups.append(
            BeamGroup(
                part_id="",  # assigned after sorting
                part_name=best_name,
                source_type=rep.source_type,
                material=rep.material_resolved,
                material_category=rep.material_category,
                profile_label=rep.profile_label,
                qty=qty,
                handedness=rep.handedness,
                net_length_mm=rep.net_length_mm,
                rough_length_mm=rep.rough_length_mm,
                cut_length_mm=rep.cut_length_mm,
                width_b_mm=rep.width_b_display_mm,
                thickness_a_mm=rep.thickness_a_display_mm,
                left_end_summary=rep.left_end_summary,
                right_end_summary=rep.right_end_summary,
                has_partial_end_feature=rep.has_partial_end_feature,
                partial_status=rep.partial_status,
                end_notes=_build_end_notes(rep),
                cutouts_summary=_summarize_cutouts(rep),
                holes_summary=_summarize_holes(rep),
                unit_volume_m3=round(unit_vol_m3, 6),
                total_volume_m3=round(total_vol_m3, 6),
                unit_weight_kg=round(unit_wt, 3),
                total_weight_kg=total_wt,
                cog_x_mm=rep.cog_local_mm[0],
                show_cog_marker=rep.show_cog_marker,
                unit_surface_area_m2=round(unit_area, 4),
                total_surface_area_m2=total_area,
                pricing_mode=spec.pricing_mode,
                unit_price=spec.unit_price,
                unit_cost=round(unit_cost, 2),
                total_cost=total_cost,
                group_key=gkey,
                representative=rep,
                members=members,
            )
        )

    # Sort mode: Saw Stop-Block Sort vs. Standard Material/Section/Length Sort
    if config.saw_stop_block_sort:
        groups.sort(
            key=lambda g: (
                g.material,
                -g.cut_length_mm,
                g.left_end_summary,
                g.right_end_summary,
                -g.width_b_mm,
                -g.thickness_a_mm,
                g.handedness,
            )
        )
    else:
        groups.sort(
            key=lambda g: (
                g.material,
                -g.width_b_mm,
                -g.thickness_a_mm,
                -g.cut_length_mm,
                g.part_name.lower(),
                g.handedness,
            )
        )

    # Assign clean Part IDs (pairing chiral LH/RH twins under the same base number, e.g. B03-LH / B03-RH)
    assigned_family_num: Dict[Tuple, int] = {}
    seq = 1
    for g in groups:
        rep = g.representative
        assert rep is not None
        fkey = (
            g.material,
            g.profile_label,
            g.width_b_mm,
            g.thickness_a_mm,
            g.cut_length_mm,
            rep.chirality_family_key,
        )
        is_paired = rep.handedness in ("LH", "RH") and len(family_map.get(fkey, [])) > 1
        if is_paired:
            if fkey not in assigned_family_num:
                assigned_family_num[fkey] = seq
                seq += 1
            num = assigned_family_num[fkey]
            g.part_id = f"B{num:02d}-{g.handedness}"
            other = "RH" if g.handedness == "LH" else "LH"
            g.chirality_pair_id = f"B{num:02d}-{other}"
        else:
            if g.handedness in ("LH", "RH"):
                g.part_id = f"B{seq:02d}-{g.handedness}"
            else:
                g.part_id = f"B{seq:02d}"
            seq += 1

    return groups


# ---------------------------------------------------------------------------
# Material Coating & Weight Rollup + Fastener Schedule
# ---------------------------------------------------------------------------

def build_material_summaries(groups: List[BeamGroup], config: BOMConfig) -> List[MaterialCoatingSummary]:
    by_mat: Dict[str, List[BeamGroup]] = {}
    for g in groups:
        by_mat.setdefault(g.material, []).append(g)

    summaries: List[MaterialCoatingSummary] = []
    for mat_name, glist in sorted(by_mat.items()):
        spec = config.resolve_material(mat_name)
        tot_parts = sum(g.qty for g in glist)
        tot_wt = round(sum(g.total_weight_kg for g in glist), 3)
        tot_vol = round(sum(g.total_volume_m3 for g in glist), 5)
        tot_area = round(sum(g.total_surface_area_m2 for g in glist), 4)
        tot_cost = round(sum(g.total_cost for g in glist), 2)
        est_liters = (
            round(tot_area / spec.coating_coverage_m2_per_l, 2)
            if spec.coating_coverage_m2_per_l > 0
            else 0.0
        )
        summaries.append(
            MaterialCoatingSummary(
                material=mat_name,
                category=spec.category,
                coating_type=spec.coating_type,
                total_parts=tot_parts,
                total_weight_kg=tot_wt,
                total_volume_m3=tot_vol,
                total_surface_area_m2=tot_area,
                estimated_coating_liters=est_liters,
                net_material_cost=tot_cost,
            )
        )
    return summaries


def _standard_fastener_size(dia_mm: float, is_wood: bool, is_csk: bool, depth_mm: float) -> Tuple[str, int]:
    """Map detected hole diameter and depth to a standard structural bolt or wood screw."""
    # Round estimated fastener length up to standard 10 mm increment
    raw_len = depth_mm + (20.0 if not is_wood else 25.0)
    std_len = int(math.ceil(raw_len / 10.0) * 10)
    std_len = max(25, std_len)

    if is_csk and dia_mm <= 6.5:
        sz = "Ø4" if dia_mm <= 4.5 else ("Ø5" if dia_mm <= 5.5 else "Ø6")
        kind = "Countersunk Wood Screw" if is_wood else "CSK Machine Screw"
        return (f"{sz} x {std_len}mm {kind}", std_len)

    metric_table = [
        (4.8, "M4"),
        (5.8, "M5"),
        (7.0, "M6"),
        (9.2, "M8"),
        (11.5, "M10"),
        (14.0, "M12"),
        (18.5, "M16"),
        (22.5, "M20"),
    ]
    metric = "M24"
    for max_d, label in metric_table:
        if dia_mm <= max_d:
            metric = label
            break

    if is_csk:
        return (f"{metric} x {std_len}mm Countersunk Bolt + Nut", std_len)
    if is_wood:
        return (f"{metric} x {std_len}mm Carriage/Hex Bolt + Washers + Nut", std_len)
    return (f"{metric} x {std_len}mm Structural Hex Bolt + Washers + Nut", std_len)


def build_fastener_schedule(groups: List[BeamGroup]) -> List[FastenerScheduleItem]:
    """Aggregate estimated fasteners from all detected holes and countersinks across beam groups."""
    buckets: Dict[Tuple[str, float, str, int], Dict[str, object]] = {}
    for g in groups:
        rep = g.representative
        if not rep or not rep.holes:
            continue
        is_wood = g.material_category == "wood"
        for h in rep.holes:
            if h.has_countersink:
                htype = "Countersunk"
            elif h.has_counterbore:
                htype = "Counterbored"
            elif h.is_through:
                htype = "Through-Hole"
            else:
                htype = "Blind"
            spec_str, est_len = _standard_fastener_size(h.diameter_mm, is_wood, h.has_countersink, h.depth_mm)
            key = (spec_str, round(h.diameter_mm, 1), htype, est_len)
            if key not in buckets:
                buckets[key] = {"qty": 0, "parts": set()}
            buckets[key]["qty"] = int(buckets[key]["qty"]) + g.qty  # type: ignore
            buckets[key]["parts"].add(g.part_id)  # type: ignore

    items: List[FastenerScheduleItem] = []
    for (spec_str, dia, htype, est_len), info in sorted(buckets.items(), key=lambda kv: (-kv[1]["qty"], kv[0][1])):  # type: ignore
        items.append(
            FastenerScheduleItem(
                fastener_spec=spec_str,
                hole_diameter_mm=dia,
                hole_type=htype,
                estimated_length_mm=est_len,
                qty=int(info["qty"]),  # type: ignore
                used_in_parts=sorted(info["parts"]),  # type: ignore
            )
        )
    return items
