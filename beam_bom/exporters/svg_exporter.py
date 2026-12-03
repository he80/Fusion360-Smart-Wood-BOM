"""Vector SVG Workshop Cut-Sheet, 1D Stock Cutting Map, and Printable Part ID / QR Cut Tags."""

from __future__ import annotations

import math
from typing import Dict, List, Tuple
from xml.sax.saxutils import escape

from ..schema import BeamGroup, EndFeature, ProjectBOMResult
from .qr_mini import encode_qr

# Palette colors for distinct materials/bars
_BAR_COLORS = [
    "#2563EB", "#0891B2", "#059669", "#D97706", "#7C3AED",
    "#DB2777", "#EA580C", "#4F46E5", "#0D9488", "#65A30D",
]


def _fmt_num(val: float) -> str:
    return f"{val:.1f}".rstrip("0").rstrip(".")


def _qr_svg_group(text: str, x: float, y: float, size_px: float) -> str:
    matrix = encode_qr(text)
    n = len(matrix)
    cell = size_px / (n + 2)
    rects = [f'<rect x="{x:.1f}" y="{y:.1f}" width="{size_px:.1f}" height="{size_px:.1f}" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="0.6"/>']
    ox = x + cell
    oy = y + cell
    for r in range(n):
        for c in range(n):
            if matrix[r][c]:
                rects.append(
                    f'<rect x="{ox + c * cell:.2f}" y="{oy + r * cell:.2f}" '
                    f'width="{cell + 0.08:.2f}" height="{cell + 0.08:.2f}" fill="#0F172A"/>'
                )
    return "".join(rects)


def _render_end_callout_svg(
    ef: EndFeature,
    beam_x0: float,
    beam_y0: float,
    beam_L_px: float,
    beam_b_px: float,
    scale: float,
    idx_offset: int,
) -> str:
    """Draw an end angle or radius callout ON THE EXACT SIDE & CORNER where it appears."""
    lbl = ef.short_label()
    is_left = ef.end_side == "Left"
    # Map local Y (0=bottom, b=top) into SVG Y (beam_y0=top, beam_y0+beam_b_px=bottom)
    anchor_sx = beam_x0 + ef.anchor_x_mm * scale
    anchor_sy = beam_y0 + (beam_b_px - ef.anchor_y_mm * scale)

    # Place callout badge cleanly outside the Left or Right end at matching vertical corner
    if is_left:
        tx = beam_x0 - 18.0
        anchor_align = "end"
        leader_end_x = tx + 4.0
    else:
        tx = beam_x0 + beam_L_px + 18.0
        anchor_align = "start"
        leader_end_x = tx - 4.0

    if ef.corner_position == "top":
        ty = beam_y0 + 10.0 + idx_offset * 15.0
    elif ef.corner_position == "bottom":
        ty = beam_y0 + beam_b_px - 4.0 - idx_offset * 15.0
    else:
        ty = beam_y0 + beam_b_px * 0.5 + 4.0 + (idx_offset * 15.0)

    stroke_col = "#B45309" if ef.is_partial else "#1D4ED8"
    fill_col = "#FEF3C7" if ef.is_partial else "#DBEAFE"
    text_col = "#92400E" if ef.is_partial else "#1E3A8A"

    # Estimate badge pill width
    pill_w = max(46.0, len(lbl) * 6.4 + 12.0)
    pill_x = (tx - pill_w) if is_left else tx
    pill_y = ty - 11.0

    parts = [
        f'<line x1="{anchor_sx:.1f}" y1="{anchor_sy:.1f}" x2="{leader_end_x:.1f}" y2="{ty - 3.5:.1f}" '
        f'stroke="{stroke_col}" stroke-width="1.1" stroke-dasharray="3,2"/>',
        f'<circle cx="{anchor_sx:.1f}" cy="{anchor_sy:.1f}" r="2.6" fill="{stroke_col}"/>',
        f'<rect x="{pill_x:.1f}" y="{pill_y:.1f}" width="{pill_w:.1f}" height="15" rx="3" '
        f'fill="{fill_col}" stroke="{stroke_col}" stroke-width="0.9"/>',
        f'<text x="{pill_x + pill_w * 0.5:.1f}" y="{ty:.1f}" font-size="9.5" font-weight="bold" '
        f'fill="{text_col}" text-anchor="middle">{escape(lbl)}</text>',
    ]
    return "".join(parts)


def export_workshop_cutsheet_svg(result: ProjectBOMResult, filepath: str) -> str:
    """Export stacked 2D Workshop Cut-Sheet SVG (unique parts laid flat horizontally + side profiles)."""
    page_w = 1400.0
    margin_x = 40.0
    draw_area_x = 185.0
    draw_area_w = 960.0

    # Pre-calculate row heights so total SVG height fits cleanly
    row_blocks: List[Tuple[BeamGroup, float]] = []
    for g in result.groups:
        rep = g.representative
        needs_side = bool(rep and rep.needs_side_profile)
        h = 215.0 if needs_side else 150.0
        row_blocks.append((g, h))

    header_h = 105.0
    total_h = header_h + sum(h + 16.0 for _, h in row_blocks) + 60.0
    total_h = max(total_h, 300.0)

    svg: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{page_w:.0f}" height="{total_h:.0f}" '
        f'viewBox="0 0 {page_w:.0f} {total_h:.0f}" font-family="Segoe UI, Arial, Helvetica, sans-serif">',
        f'<rect width="{page_w:.0f}" height="{total_h:.0f}" fill="#F8FAFC"/>',
        # Header banner
        f'<rect x="0" y="0" width="{page_w:.0f}" height="82" fill="#0F172A"/>',
        f'<text x="{margin_x}" y="34" font-size="22" font-weight="bold" fill="#FFFFFF">'
        f'WORKSHOP BEAM CUT-SHEET — {escape(result.project_name)}</text>',
        f'<text x="{margin_x}" y="58" font-size="12" fill="#CBD5E1">'
        f'Unique Beams: {result.total_unique_groups} | Total Qty: {result.total_beam_count} | '
        f'Assembly Weight: {result.total_assembly_weight_kg:.2f} kg | '
        f'Coating Area: {result.total_surface_area_m2:.2f} m² | Generated: {escape(result.timestamp_iso)}</text>',
        f'<text x="{page_w - margin_x}" y="34" font-size="11" fill="#93C5FD" text-anchor="end">'
        f'ALL BEAMS LAID FLAT ON WIDE FACE (b) • LONG SIDE (L) HORIZONTAL</text>',
        f'<text x="{page_w - margin_x}" y="56" font-size="10.5" fill="#FDE68A" text-anchor="end">'
        f'AMBER TAGS = PARTIAL END ANGLE / RADIUS (does not span full beam width)</text>',
    ]

    y_cur = header_h
    for g, block_h in row_blocks:
        rep = g.representative
        L = max(g.net_length_mm, 1.0)
        b = max(g.width_b_mm, 1.0)
        a = max(g.thickness_a_mm, 1.0)
        needs_side = bool(rep and rep.needs_side_profile)

        # Card background
        border_col = "#CBD5E1"
        if g.revision_status == "ADDED":
            border_col = "#16A34A"
        elif g.revision_status == "MODIFIED":
            border_col = "#D97706"

        svg.append(
            f'<rect x="{margin_x:.1f}" y="{y_cur:.1f}" width="{page_w - 2 * margin_x:.1f}" '
            f'height="{block_h:.1f}" rx="8" fill="#FFFFFF" stroke="{border_col}" stroke-width="1.4"/>'
        )

        # Top info bar inside card
        svg.append(
            f'<rect x="{margin_x:.1f}" y="{y_cur:.1f}" width="{page_w - 2 * margin_x:.1f}" '
            f'height="30" rx="8" fill="#F1F5F9"/>'
        )
        # Part ID badge
        svg.append(
            f'<rect x="{margin_x + 10:.1f}" y="{y_cur + 4:.1f}" width="78" height="22" rx="4" fill="#1E3A5F"/>'
            f'<text x="{margin_x + 49:.1f}" y="{y_cur + 19:.1f}" font-size="12" font-weight="bold" '
            f'fill="#FFFFFF" text-anchor="middle">{escape(g.part_id)}</text>'
        )
        hand_txt = f" [{g.handedness}]" if g.handedness in ("LH", "RH") else ""
        rev_txt = f" • {g.revision_status}" if g.revision_status != "UNCHANGED" else ""
        title_line = (
            f"{g.part_name}{hand_txt}   |   QTY: {g.qty}   |   {g.material} ({g.profile_label})   |   "
            f"L={_fmt_num(g.cut_length_mm)} × b={_fmt_num(g.width_b_mm)} × a={_fmt_num(g.thickness_a_mm)} mm"
            f"   |   Unit Wt: {g.unit_weight_kg:.2f} kg{rev_txt}"
        )
        svg.append(
            f'<text x="{margin_x + 100:.1f}" y="{y_cur + 19:.1f}" font-size="11.5" font-weight="600" fill="#0F172A">'
            f'{escape(title_line)}</text>'
        )
        # Show-Face badge
        svg.append(
            f'<text x="{page_w - margin_x - 12:.1f}" y="{y_cur + 19:.1f}" font-size="10" font-weight="bold" '
            f'fill="#0369A1" text-anchor="end">▲ SHOW FACE UP (FLAT SIDE b)</text>'
        )

        # Compute scale to fit nicely in drawing area
        max_flat_h = 54.0
        scale = min(draw_area_w / L, max_flat_h / b)
        # Ensure slender beams remain visually legible while preserving accurate length proportion
        beam_L_px = L * scale
        beam_b_px = max(18.0, b * scale)
        scale_y = beam_b_px / b
        beam_x0 = draw_area_x + (draw_area_w - beam_L_px) * 0.5
        beam_y0 = y_cur + 56.0

        # Draw flat XY outline polygon(s)
        mat_fill = "#FEF3C7" if g.material_category == "wood" else ("#E2E8F0" if g.material_category == "steel" else "#E0F2FE")
        contours = rep.flat_outline_2d if (rep and rep.flat_outline_2d) else [[(0, 0), (L, 0), (L, b), (0, b)]]
        for poly in contours:
            pts_str = " ".join(
                f"{beam_x0 + px * scale:.1f},{beam_y0 + (beam_b_px - py * scale_y):.1f}"
                for px, py in poly
            )
            svg.append(
                f'<polygon points="{pts_str}" fill="{mat_fill}" stroke="#0F172A" stroke-width="1.5"/>'
            )

        # Draw cutouts on flat view
        if rep:
            for c in rep.cutouts:
                cx = beam_x0 + c.x_start_mm * scale
                cw = max(3.0, c.length_mm * scale)
                cy = beam_y0 + (beam_b_px - c.y_end_mm * scale_y)
                ch = max(3.0, c.width_mm * scale_y)
                svg.append(
                    f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cw:.1f}" height="{ch:.1f}" '
                    f'fill="#CBD5E1" fill-opacity="0.65" stroke="#475569" stroke-width="1" stroke-dasharray="3,2"/>'
                )
                svg.append(
                    f'<text x="{cx + cw * 0.5:.1f}" y="{beam_y0 - 4:.1f}" font-size="8.5" fill="#475569" text-anchor="middle">'
                    f'{escape(c.cutout_type)} {c.length_mm:g}×{c.depth_mm:g} @{c.x_start_mm:g}</text>'
                )

            # Draw holes on flat view
            for h in rep.holes:
                if h.face_side == "flat":
                    hx = beam_x0 + h.x_mm * scale
                    hy = beam_y0 + (beam_b_px - h.y_mm * scale_y)
                    hr = max(2.8, (h.diameter_mm * 0.5) * scale)
                    svg.append(f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="{hr:.1f}" fill="#FFFFFF" stroke="#0F172A" stroke-width="1.2"/>')
                    if h.has_countersink or h.has_counterbore:
                        svg.append(f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="{hr + 2.2:.1f}" fill="none" stroke="#64748B" stroke-width="0.8" stroke-dasharray="2,1"/>')
                    svg.append(
                        f'<text x="{hx:.1f}" y="{beam_y0 + beam_b_px + 12:.1f}" font-size="8" fill="#334155" text-anchor="middle">'
                        f'Ø{h.diameter_mm:g}@{h.x_mm:g}</text>'
                    )

        # CoG balance marker for heavy beams (> 25 kg)
        if g.show_cog_marker:
            cog_sx = beam_x0 + g.cog_x_mm * scale
            cog_sy = beam_y0 + beam_b_px * 0.5
            svg.append(
                f'<circle cx="{cog_sx:.1f}" cy="{cog_sy:.1f}" r="6" fill="none" stroke="#DC2626" stroke-width="1.6"/>'
                f'<line x1="{cog_sx - 9:.1f}" y1="{cog_sy:.1f}" x2="{cog_sx + 9:.1f}" y2="{cog_sy:.1f}" stroke="#DC2626" stroke-width="1.3"/>'
                f'<line x1="{cog_sx:.1f}" y1="{cog_sy - 9:.1f}" x2="{cog_sx:.1f}" y2="{cog_sy + 9:.1f}" stroke="#DC2626" stroke-width="1.3"/>'
                f'<text x="{cog_sx:.1f}" y="{beam_y0 - 6:.1f}" font-size="9" font-weight="bold" fill="#DC2626" text-anchor="middle">'
                f'⊕ CoG @ {g.cog_x_mm:.0f}mm ({g.unit_weight_kg:.1f}kg)</text>'
            )

        # Overall Length Dimension line (above flat view)
        dim_y = beam_y0 - 15.0
        svg.append(
            f'<line x1="{beam_x0:.1f}" y1="{dim_y:.1f}" x2="{beam_x0 + beam_L_px:.1f}" y2="{dim_y:.1f}" stroke="#334155" stroke-width="0.9"/>'
            f'<line x1="{beam_x0:.1f}" y1="{dim_y - 4:.1f}" x2="{beam_x0:.1f}" y2="{beam_y0 - 1:.1f}" stroke="#334155" stroke-width="0.8"/>'
            f'<line x1="{beam_x0 + beam_L_px:.1f}" y1="{dim_y - 4:.1f}" x2="{beam_x0 + beam_L_px:.1f}" y2="{beam_y0 - 1:.1f}" stroke="#334155" stroke-width="0.8"/>'
            f'<rect x="{beam_x0 + beam_L_px * 0.5 - 32:.1f}" y="{dim_y - 8:.1f}" width="64" height="13" fill="#FFFFFF"/>'
            f'<text x="{beam_x0 + beam_L_px * 0.5:.1f}" y="{dim_y + 2:.1f}" font-size="9.5" font-weight="bold" fill="#0F172A" text-anchor="middle">'
            f'L = {_fmt_num(g.net_length_mm)} mm</text>'
        )

        # Width b dimension indicator on flat view
        svg.append(
            f'<text x="{beam_x0 + beam_L_px * 0.5:.1f}" y="{beam_y0 + beam_b_px * 0.5 + 3.5:.1f}" '
            f'font-size="9.5" fill="#475569" text-anchor="middle">b = {_fmt_num(g.width_b_mm)} mm (flat)</text>'
        )

        # Left & Right End Angle / Radius Callouts ON THE SIDE WHERE THEY APPEAR
        if rep:
            for i_l, ef in enumerate(rep.left_end_features):
                svg.append(_render_end_callout_svg(ef, beam_x0, beam_y0, beam_L_px, beam_b_px, scale, i_l))
            for i_r, ef in enumerate(rep.right_end_features):
                svg.append(_render_end_callout_svg(ef, beam_x0, beam_y0, beam_L_px, beam_b_px, scale, i_r))

        # Projected Side-Thickness Profile (a) directly below if bevel / depth-varying notch / edge hole
        if needs_side and rep:
            side_h_px = max(14.0, a * scale)
            scale_z = side_h_px / a
            side_y0 = beam_y0 + beam_b_px + 28.0
            svg.append(
                f'<text x="{beam_x0 - 8:.1f}" y="{side_y0 + side_h_px * 0.5 + 3:.1f}" '
                f'font-size="8.5" font-weight="bold" fill="#475569" text-anchor="end">SIDE (a={_fmt_num(a)})</text>'
            )
            side_contours = rep.side_outline_2d or [[(0, 0), (L, 0), (L, a), (0, a)]]
            for spoly in side_contours:
                pts_str = " ".join(
                    f"{beam_x0 + px * scale:.1f},{side_y0 + (side_h_px - pz * scale_z):.1f}"
                    for px, pz in spoly
                )
                svg.append(f'<polygon points="{pts_str}" fill="#E2E8F0" stroke="#0F172A" stroke-width="1.3"/>')
            for c in rep.cutouts:
                if c.varies_in_depth:
                    cx = beam_x0 + c.x_start_mm * scale
                    cw = max(3.0, c.length_mm * scale)
                    cz = side_y0 + (side_h_px - c.z_end_mm * scale_z)
                    ch = max(2.5, c.depth_mm * scale_z)
                    svg.append(f'<rect x="{cx:.1f}" y="{cz:.1f}" width="{cw:.1f}" height="{ch:.1f}" fill="#94A3B8" stroke="#1E293B" stroke-width="0.9"/>')
            for h in rep.holes:
                if h.face_side == "edge":
                    hx = beam_x0 + h.x_mm * scale
                    hz = side_y0 + (side_h_px - h.z_mm * scale_z)
                    svg.append(f'<circle cx="{hx:.1f}" cy="{hz:.1f}" r="2.8" fill="#FFFFFF" stroke="#0F172A" stroke-width="1.1"/>')

        # Right-side mini summary box
        info_x = page_w - margin_x - 210.0
        info_y = y_cur + 44.0
        svg.append(
            f'<rect x="{info_x:.1f}" y="{info_y:.1f}" width="198" height="{block_h - 54:.1f}" rx="5" fill="#F8FAFC" stroke="#E2E8F0" stroke-width="1"/>'
            f'<text x="{info_x + 8:.1f}" y="{info_y + 16:.1f}" font-size="9.5" font-weight="bold" fill="#334155">Left End: {escape(g.left_end_summary[:24])}</text>'
            f'<text x="{info_x + 8:.1f}" y="{info_y + 32:.1f}" font-size="9.5" font-weight="bold" fill="#334155">Right End: {escape(g.right_end_summary[:24])}</text>'
            f'<text x="{info_x + 8:.1f}" y="{info_y + 48:.1f}" font-size="9" fill="#475569">Partial: {escape(g.partial_status)}</text>'
            f'<text x="{info_x + 8:.1f}" y="{info_y + 64:.1f}" font-size="9" fill="#475569">Holes: {escape(g.holes_summary[:26])}</text>'
            f'<text x="{info_x + 8:.1f}" y="{info_y + 80:.1f}" font-size="9" fill="#475569">Total Wt: {g.total_weight_kg:.2f} kg ({g.qty} pcs)</text>'
        )

        y_cur += block_h + 16.0

    svg.append("</svg>")
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(svg))
    return filepath


def export_nesting_map_svg(result: ProjectBOMResult, filepath: str) -> str:
    """Export visual 1D Stock Cutting Map SVG (bar-by-bar layout, kerfs, reusable offcuts, waste)."""
    page_w = 1400.0
    margin_x = 40.0
    bar_x0 = 260.0
    bar_max_w = 1040.0
    row_h = 46.0
    header_h = 95.0
    total_h = header_h + max(1, len(result.nesting.bars)) * row_h + 70.0

    max_stock = max((b.stock_length_mm for b in result.nesting.bars), default=6000)
    part_color_map: Dict[str, str] = {}
    for idx, g in enumerate(result.groups):
        part_color_map[g.part_id] = _BAR_COLORS[idx % len(_BAR_COLORS)]

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{page_w:.0f}" height="{total_h:.0f}" '
        f'viewBox="0 0 {page_w:.0f} {total_h:.0f}" font-family="Segoe UI, Arial, Helvetica, sans-serif">',
        f'<rect width="{page_w:.0f}" height="{total_h:.0f}" fill="#F8FAFC"/>',
        f'<rect x="0" y="0" width="{page_w:.0f}" height="76" fill="#0F172A"/>',
        f'<text x="{margin_x}" y="32" font-size="20" font-weight="bold" fill="#FFFFFF">'
        f'1D LINEAR STOCK CUTTING MAP — {escape(result.project_name)}</text>',
        f'<text x="{margin_x}" y="54" font-size="12" fill="#CBD5E1">'
        f'Total Bars: {result.nesting.total_bars} | Stock Used: {result.nesting.total_stock_length_m:.2f} m | '
        f'Overall Waste: {result.nesting.overall_waste_pct:.1f}% | '
        f'Reusable Offcuts: {result.nesting.total_reusable_offcut_m:.2f} m</text>',
    ]

    y = header_h
    for bar in result.nesting.bars:
        bar_w = (bar.stock_length_mm / max_stock) * bar_max_w
        svg.append(
            f'<text x="{margin_x}" y="{y + 15}" font-size="11" font-weight="bold" fill="#0F172A">'
            f'BAR-{bar.bar_index:02d} ({escape(bar.material)})</text>'
            f'<text x="{margin_x}" y="{y + 30}" font-size="9.5" fill="#475569">'
            f'{_fmt_num(bar.width_b_mm)}×{_fmt_num(bar.thickness_a_mm)} | L={bar.stock_length_mm}mm | Waste {bar.waste_pct:.1f}%</text>'
        )
        # Background stock bar
        svg.append(
            f'<rect x="{bar_x0:.1f}" y="{y + 4:.1f}" width="{bar_w:.1f}" height="28" rx="3" '
            f'fill="#E2E8F0" stroke="#64748B" stroke-width="1"/>'
        )
        # Draw cut segments
        cur_mm = 0.0
        for ci, cut in enumerate(bar.cuts):
            cx = bar_x0 + (cur_mm / max_stock) * bar_max_w
            cw = max(2.0, (cut.length_mm / max_stock) * bar_max_w)
            col = part_color_map.get(cut.part_id, "#2563EB")
            svg.append(
                f'<rect x="{cx:.1f}" y="{y + 4:.1f}" width="{cw:.1f}" height="28" '
                f'fill="{col}" stroke="#FFFFFF" stroke-width="1.2"/>'
            )
            if cw > 48:
                svg.append(
                    f'<text x="{cx + cw * 0.5:.1f}" y="{y + 22:.1f}" font-size="9.5" font-weight="bold" '
                    f'fill="#FFFFFF" text-anchor="middle">{escape(cut.part_id)} ({cut.length_mm:g})</text>'
                )
            cur_mm += cut.length_mm + bar.kerf_mm

        # Offcut label
        if bar.offcut_length_mm >= 10.0:
            ox = bar_x0 + ((bar.stock_length_mm - bar.offcut_length_mm) / max_stock) * bar_max_w
            ow = (bar.offcut_length_mm / max_stock) * bar_max_w
            oc_fill = "#BBF7D0" if bar.is_reusable_offcut else "#FECACA"
            oc_txt = "#166534" if bar.is_reusable_offcut else "#991B1B"
            svg.append(f'<rect x="{ox:.1f}" y="{y + 4:.1f}" width="{ow:.1f}" height="28" fill="{oc_fill}" stroke="#64748B" stroke-width="0.8"/>')
            if ow > 45:
                tag = "REUSE" if bar.is_reusable_offcut else "SCRAP"
                svg.append(
                    f'<text x="{ox + ow * 0.5:.1f}" y="{y + 21:.1f}" font-size="8.5" font-weight="bold" '
                    f'fill="{oc_txt}" text-anchor="middle">{tag} {bar.offcut_length_mm:g}</text>'
                )
        y += row_h

    svg.append("</svg>")
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(svg))
    return filepath


def export_qr_tags_svg(result: ProjectBOMResult, filepath: str) -> str:
    """Export printable grid of Workshop Part ID / QR Cut Tags."""
    cols = 3
    tag_w = 340.0
    tag_h = 132.0
    gap = 18.0
    margin = 30.0
    rows = max(1, math.ceil(len(result.groups) / cols))
    page_w = margin * 2 + cols * tag_w + (cols - 1) * gap
    page_h = margin * 2 + 50.0 + rows * tag_h + (rows - 1) * gap

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{page_w:.0f}" height="{page_h:.0f}" '
        f'viewBox="0 0 {page_w:.0f} {page_h:.0f}" font-family="Segoe UI, Arial, Helvetica, sans-serif">',
        f'<rect width="{page_w:.0f}" height="{page_h:.0f}" fill="#FFFFFF"/>',
        f'<text x="{margin}" y="{margin + 22}" font-size="18" font-weight="bold" fill="#0F172A">'
        f'PRINTABLE PART ID / QR CUT TAGS — {escape(result.project_name)}</text>',
    ]

    for idx, g in enumerate(result.groups):
        r = idx // cols
        c = idx % cols
        x = margin + c * (tag_w + gap)
        y = margin + 44.0 + r * (tag_h + gap)
        qr_payload = f"{g.part_id}|{g.part_name[:12]}|{g.cut_length_mm:g}x{g.width_b_mm:g}x{g.thickness_a_mm:g}|Q{g.qty}"

        svg.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{tag_w:.1f}" height="{tag_h:.1f}" rx="6" '
            f'fill="#FFFFFF" stroke="#334155" stroke-width="1.3" stroke-dasharray="5,3"/>'
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{tag_w:.1f}" height="28" rx="6" fill="#1E3A5F"/>'
            f'<text x="{x + 12:.1f}" y="{y + 19:.1f}" font-size="13" font-weight="bold" fill="#FFFFFF">'
            f'{escape(g.part_id)}  —  QTY: {g.qty} ({escape(g.handedness)})</text>'
        )
        svg.append(_qr_svg_group(qr_payload, x + tag_w - 94.0, y + 34.0, 86.0))
        svg.append(
            f'<text x="{x + 12:.1f}" y="{y + 48:.1f}" font-size="11.5" font-weight="bold" fill="#0F172A">'
            f'{escape(g.part_name[:26])}</text>'
            f'<text x="{x + 12:.1f}" y="{y + 65:.1f}" font-size="10.5" fill="#1E293B">'
            f'L={_fmt_num(g.cut_length_mm)} × b={_fmt_num(g.width_b_mm)} × a={_fmt_num(g.thickness_a_mm)} mm</text>'
            f'<text x="{x + 12:.1f}" y="{y + 82:.1f}" font-size="9.5" fill="#475569">'
            f'{escape(g.material)} | Wt: {g.unit_weight_kg:.2f} kg</text>'
            f'<text x="{x + 12:.1f}" y="{y + 98:.1f}" font-size="9.5" fill="#92400E">'
            f'L: {escape(g.left_end_summary[:26])}</text>'
            f'<text x="{x + 12:.1f}" y="{y + 114:.1f}" font-size="9.5" fill="#92400E">'
            f'R: {escape(g.right_end_summary[:26])}</text>'
        )

    svg.append("</svg>")
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(svg))
    return filepath
