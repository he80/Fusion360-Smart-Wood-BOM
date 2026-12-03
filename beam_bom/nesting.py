"""1D Linear Stock Nesting Optimizer with saw kerf, auto-downsizing, and reusable offcut tracking."""

from __future__ import annotations

from typing import Dict, List, Tuple

from .bom import calculate_unit_cost
from .config import BOMConfig
from .schema import (
    BeamGroup,
    NestingSummary,
    StockBarPlan,
    StockCutSegment,
    StockPurchaseLine,
)


def run_1d_stock_nesting(groups: List[BeamGroup], config: BOMConfig) -> NestingSummary:
    """Pack beam cuts into standard purchasable stock lengths per (Material, Section, Profile).

    Uses Best-Fit Decreasing (BFD) packing into max available stock length, then automatically
    downsizes each bar to the smallest standard stock length that fits its total cut + kerf length.
    """
    # Group cuts by (material, width_b, thickness_a, profile_label)
    section_cuts: Dict[Tuple[str, float, float, str], List[Tuple[StockCutSegment, BeamGroup]]] = {}
    for g in groups:
        key = (g.material, g.width_b_mm, g.thickness_a_mm, g.profile_label)
        bucket = section_cuts.setdefault(key, [])
        for _ in range(g.qty):
            seg = StockCutSegment(
                part_id=g.part_id,
                part_name=g.part_name,
                length_mm=g.cut_length_mm,
                left_end=g.left_end_summary,
                right_end=g.right_end_summary,
                handedness=g.handedness,
            )
            bucket.append((seg, g))

    all_bars: List[StockBarPlan] = []
    bar_counter = 1

    for (mat, width_b, thick_a, profile_label), items in sorted(section_cuts.items()):
        spec = config.resolve_material(mat)
        kerf = spec.saw_kerf_mm if spec.saw_kerf_mm >= 0 else config.default_saw_kerf_mm
        trim = max(0.0, config.end_trim_allowance_mm)
        std_lengths = sorted(spec.stock_lengths_mm) if spec.stock_lengths_mm else [6000]
        max_stock = std_lengths[-1]

        # Estimate linear density (kg/mm) & cross-section area (m^2) from actual B-Rep fill factor
        # so hollow tubes (RHS/SHS) report accurate raw stock bar weight!
        fill_ratios = []
        for _, grp in items:
            obb_vol = (grp.net_length_mm * grp.width_b_mm * grp.thickness_a_mm) / 1e9
            if obb_vol > 0 and grp.unit_volume_m3 > 0:
                fill_ratios.append(min(1.0, grp.unit_volume_m3 / obb_vol))
        # For hollow profiles use median fill factor; for solid beams use 1.0 (full raw board)
        is_hollow_prof = "Hollow" in profile_label
        eff_fill = (sorted(fill_ratios)[len(fill_ratios) // 2] if (is_hollow_prof and fill_ratios) else 1.0)

        # Sort cuts descending (BFD)
        items.sort(key=lambda pair: (-pair[0].length_mm, pair[0].part_id))

        open_bars: List[Dict[str, object]] = []
        for seg, _ in items:
            # Determine bar capacity: max standard stock, or custom oversize if part exceeds max stock
            req_cap = max(max_stock, int(seg.length_mm + trim))

            # Best-Fit Decreasing: choose existing bar with smallest remaining space >= needed
            best_idx = -1
            best_rem = float("inf")
            for idx, bar in enumerate(open_bars):
                used_so_far: float = bar["used"]  # type: ignore
                cap: int = bar["capacity"]  # type: ignore
                # First cut only needs length + trim; subsequent cuts add kerf
                add_len = seg.length_mm + (kerf if bar["cuts"] else trim)
                rem = cap - (used_so_far + add_len)
                if rem >= -1e-6 and rem < best_rem:
                    best_rem = rem
                    best_idx = idx

            if best_idx >= 0:
                bar = open_bars[best_idx]
                add_len = seg.length_mm + (kerf if bar["cuts"] else trim)
                bar["used"] = bar["used"] + add_len  # type: ignore
                bar["cuts"].append(seg)  # type: ignore
            else:
                open_bars.append({
                    "capacity": req_cap,
                    "used": trim + seg.length_mm,
                    "cuts": [seg],
                })

        # Downsize each bar to smallest purchasable stock length >= used
        for bar in open_bars:
            used_mm = round(float(bar["used"]), 1)  # type: ignore
            chosen_len = int(bar["capacity"])  # type: ignore
            for cand in std_lengths:
                if cand >= used_mm - 1e-6:
                    chosen_len = cand
                    break

            offcut_mm = max(0.0, round(chosen_len - used_mm, 1))
            is_reusable = offcut_mm >= config.min_reusable_offcut_mm
            cut_sum_mm = sum(c.length_mm for c in bar["cuts"])  # type: ignore
            waste_pct = round(max(0.0, (chosen_len - cut_sum_mm) / chosen_len * 100.0), 1) if chosen_len > 0 else 0.0

            bar_vol_m3 = (chosen_len * width_b * thick_a * eff_fill) / 1e9
            bar_wt_kg = bar_vol_m3 * spec.density_kg_m3
            bar_cost = calculate_unit_cost(spec, bar_vol_m3, bar_wt_kg, chosen_len)

            all_bars.append(
                StockBarPlan(
                    bar_index=bar_counter,
                    material=mat,
                    width_b_mm=width_b,
                    thickness_a_mm=thick_a,
                    profile_label=profile_label,
                    stock_length_mm=chosen_len,
                    kerf_mm=kerf,
                    used_length_mm=used_mm,
                    offcut_length_mm=offcut_mm,
                    is_reusable_offcut=is_reusable,
                    waste_pct=waste_pct,
                    bar_volume_m3=round(bar_vol_m3, 6),
                    bar_weight_kg=round(bar_wt_kg, 3),
                    bar_cost=round(bar_cost, 2),
                    cuts=list(bar["cuts"]),  # type: ignore
                )
            )
            bar_counter += 1

    # Aggregate Supplier Purchase Order Lines
    po_buckets: Dict[Tuple[str, str, float, float, int], List[StockBarPlan]] = {}
    for b in all_bars:
        k = (b.material, b.profile_label, b.width_b_mm, b.thickness_a_mm, b.stock_length_mm)
        po_buckets.setdefault(k, []).append(b)

    po_lines: List[StockPurchaseLine] = []
    for (mat, prof, wb, ta, slen), blist in sorted(po_buckets.items()):
        spec = config.resolve_material(mat)
        qty_b = len(blist)
        tot_lin_m = round((slen * qty_b) / 1000.0, 3)
        tot_vol = round(sum(b.bar_volume_m3 for b in blist), 5)
        tot_wt = round(sum(b.bar_weight_kg for b in blist), 3)
        unit_c = blist[0].bar_cost
        tot_c = round(sum(b.bar_cost for b in blist), 2)
        po_lines.append(
            StockPurchaseLine(
                material=mat,
                material_category=spec.category,
                profile_label=prof,
                width_b_mm=wb,
                thickness_a_mm=ta,
                stock_length_mm=slen,
                qty_bars=qty_b,
                total_linear_m=tot_lin_m,
                total_volume_m3=tot_vol,
                total_weight_kg=tot_wt,
                unit_bar_cost=unit_c,
                total_cost=tot_c,
            )
        )

    tot_stock_mm = sum(b.stock_length_mm for b in all_bars)
    tot_cut_mm = sum(sum(c.length_mm for c in b.cuts) for b in all_bars)
    tot_reusable_mm = sum(b.offcut_length_mm for b in all_bars if b.is_reusable_offcut)
    tot_scrap_mm = max(0.0, tot_stock_mm - tot_cut_mm - tot_reusable_mm)
    overall_waste = round((tot_stock_mm - tot_cut_mm) / tot_stock_mm * 100.0, 1) if tot_stock_mm > 0 else 0.0

    return NestingSummary(
        bars=all_bars,
        purchase_lines=po_lines,
        total_bars=len(all_bars),
        total_stock_length_m=round(tot_stock_mm / 1000.0, 3),
        total_used_length_m=round(tot_cut_mm / 1000.0, 3),
        total_reusable_offcut_m=round(tot_reusable_mm / 1000.0, 3),
        total_scrap_m=round(tot_scrap_mm / 1000.0, 3),
        overall_waste_pct=overall_waste,
        total_purchase_weight_kg=round(sum(b.bar_weight_kg for b in all_bars), 3),
        total_purchase_cost=round(sum(b.bar_cost for b in all_bars), 2),
    )
