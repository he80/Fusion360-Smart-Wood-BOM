"""Pure-Python OpenXML (.xlsx) Excel Workbook generator with styling and live Excel formulas.

Zero external dependencies — works directly inside Autodesk Fusion 360's embedded Python.
Tabs:
  1. Executive Summary       (Project KPIs, Assembly Weight, Coating Area, Revision Delta)
  2. Grouped Cut List        (Unique beams, Left/Right End angles & radii with "partial", live formulas)
  3. Stock Shopping Plan     (1D nested bars, cut maps, reusable offcuts, waste %, live formulas)
  4. End Features Detail     (Per-end angle & radius table explicitly showing Full vs. partial)
  5. Fastener Schedule       (Estimated bolts/screws from detected holes & countersinks)
  6. Price & Density Table   (Editable unit prices & densities referenced live by sheets 1-3)
"""

from __future__ import annotations

import zipfile
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

from ..config import BOMConfig
from ..schema import ProjectBOMResult


def _col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letter (1->A, 27->AA)."""
    res = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res.append(chr(65 + rem))
    return "".join(reversed(res))


# Style IDs in xl/styles.xml:
# 0: Default body
# 1: Title banner (navy fill, white bold 14pt)
# 2: Section header (slate blue fill, white bold 11pt)
# 3: Table header (dark navy fill, white bold 10pt, centered, wrap)
# 4: Body text left
# 5: Body text center
# 6: Body integer (#,##0)
# 7: Body decimal 1dp (0.0)
# 8: Body decimal 2dp (#,##0.00)
# 9: Body decimal 4dp (0.0000)
# 10: Body percent (0.0"%")
# 11: Total row label (bold, light blue-gray fill, top border)
# 12: Total row number 2dp (bold, light blue-gray fill, top border)
# 13: Total row integer (bold, light blue-gray fill, top border)
# 14: Partial / Warning highlight (amber fill, dark amber bold text)
# 15: Heavy / Alert highlight (soft red fill, dark red bold text)
# 16: Added / Good highlight (soft green fill, dark green bold text)
# 17: Editable input cell (pale yellow fill, blue bold text, border)
# 18: Zebra body text left (very soft gray fill)
# 19: Zebra body number 2dp

_STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="5">
    <numFmt numFmtId="164" formatCode="#,##0"/>
    <numFmt numFmtId="165" formatCode="0.0"/>
    <numFmt numFmtId="166" formatCode="#,##0.00"/>
    <numFmt numFmtId="167" formatCode="0.0000"/>
    <numFmt numFmtId="168" formatCode="0.0&quot;%&quot;"/>
  </numFmts>
  <fonts count="8">
    <font><sz val="10"/><color rgb="FF1E293B"/><name val="Calibri"/></font>
    <font><b/><sz val="14"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
    <font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FF0F172A"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FF92400E"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FF991B1B"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FF166534"/><name val="Calibri"/></font>
  </fonts>
  <fills count="10">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1E3A5F"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF334155"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFE2E8F0"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFEF3C7"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFEE2E2"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFDCFCE7"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFFFBEB"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/></patternFill></fill>
  </fills>
  <borders count="3">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFCBD5E1"/></left>
      <right style="thin"><color rgb="FFCBD5E1"/></right>
      <top style="thin"><color rgb="FFCBD5E1"/></top>
      <bottom style="thin"><color rgb="FFCBD5E1"/></bottom>
      <diagonal/>
    </border>
    <border>
      <left style="thin"><color rgb="FF94A3B8"/></left>
      <right style="thin"><color rgb="FF94A3B8"/></right>
      <top style="medium"><color rgb="FF1E3A5F"/></top>
      <bottom style="double"><color rgb="FF1E3A5F"/></bottom>
      <diagonal/>
    </border>
  </borders>
  <cellStyleXfs count="1">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>
  </cellStyleXfs>
  <cellXfs count="20">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0" fontId="2" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0" fontId="3" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="166" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="167" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="168" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="4" fillId="4" borderId="2" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="166" fontId="4" fillId="4" borderId="2" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="4" fillId="4" borderId="2" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="5" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="0" fontId="6" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="0" fontId="7" fillId="7" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="166" fontId="4" fillId="8" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="0" fillId="9" borderId="1" xfId="0" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
    <xf numFmtId="166" fontId="0" fillId="9" borderId="1" xfId="0" applyNumberFormat="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
  </cellXfs>
</styleSheet>
"""


class _SheetBuilder:
    """Helper to assemble a single OpenXML worksheet with values, formulas, styles, and merges."""

    def __init__(self, name: str, freeze_row: int = 0) -> None:
        self.name = name[:31]
        self.freeze_row = freeze_row
        self.rows: List[Tuple[int, List[Tuple[int, Any, int, Optional[str]]], float]] = []
        self.merges: List[str] = []
        self.col_widths: Dict[int, float] = {}

    def add_row(
        self,
        row_idx: int,
        cells: List[Tuple[int, Any, int, Optional[str]]],
        height: float = 20.0,
    ) -> None:
        """cells: list of (1-based col_idx, value_or_cached, style_id, optional_formula_without_equals)."""
        self.rows.append((row_idx, cells, height))
        for col_idx, val, _st, _fm in cells:
            text_len = len(str(val)) if val is not None else 0
            cur = self.col_widths.get(col_idx, 10.0)
            self.col_widths[col_idx] = min(48.0, max(cur, text_len + 3.5))

    def merge(self, cell_range: str) -> None:
        self.merges.append(cell_range)

    def to_xml(self) -> str:
        parts = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        ]
        if self.freeze_row > 0:
            parts.append(
                f'<sheetViews><sheetView workbookViewId="0">'
                f'<pane ySplit="{self.freeze_row}" topLeftCell="A{self.freeze_row + 1}" '
                f'activePane="bottomLeft" state="frozen"/>'
                f'</sheetView></sheetViews>'
            )
        else:
            parts.append('<sheetViews><sheetView workbookViewId="0"/></sheetViews>')

        if self.col_widths:
            parts.append("<cols>")
            for col_idx in sorted(self.col_widths.keys()):
                w = round(self.col_widths[col_idx], 1)
                parts.append(f'<col min="{col_idx}" max="{col_idx}" width="{w}" customWidth="1"/>')
            parts.append("</cols>")

        parts.append("<sheetData>")
        for row_idx, cells, height in sorted(self.rows, key=lambda r: r[0]):
            parts.append(f'<row r="{row_idx}" ht="{height}" customHeight="1">')
            for col_idx, val, style_id, formula in cells:
                ref = f"{_col_letter(col_idx)}{row_idx}"
                if formula is not None:
                    f_esc = escape(formula)
                    if isinstance(val, (int, float)):
                        parts.append(f'<c r="{ref}" s="{style_id}"><f>{f_esc}</f><v>{val}</v></c>')
                    else:
                        parts.append(f'<c r="{ref}" s="{style_id}" t="str"><f>{f_esc}</f><v>{escape(str(val or ""))}</v></c>')
                elif val is None or val == "":
                    parts.append(f'<c r="{ref}" s="{style_id}"/>')
                elif isinstance(val, bool):
                    parts.append(f'<c r="{ref}" s="{style_id}" t="b"><v>{1 if val else 0}</v></c>')
                elif isinstance(val, (int, float)):
                    parts.append(f'<c r="{ref}" s="{style_id}"><v>{val}</v></c>')
                else:
                    parts.append(f'<c r="{ref}" s="{style_id}" t="inlineStr"><is><t>{escape(str(val))}</t></is></c>')
            parts.append("</row>")
        parts.append("</sheetData>")

        if self.merges:
            parts.append(f'<mergeCells count="{len(self.merges)}">')
            for rng in self.merges:
                parts.append(f'<mergeCell ref="{rng}"/>')
            parts.append("</mergeCells>")

        parts.append("</worksheet>")
        return "".join(parts)


def export_xlsx_workbook(result: ProjectBOMResult, config: BOMConfig, filepath: str) -> str:
    """Build and write a multi-tab formatted .xlsx workbook with live formulas."""
    # Ensure consistent material list for Tab 6 (Price & Density Table)
    used_mats = sorted({g.material for g in result.groups} | set(config.materials.keys()))
    mat_row_start = 4
    mat_row_end = mat_row_start + len(used_mats) - 1
    mat_table_range_name = f"'Price & Density'!$A${mat_row_start}:$A${mat_row_end}"
    mat_table_range_dens = f"'Price & Density'!$C${mat_row_start}:$C${mat_row_end}"
    mat_table_range_mode = f"'Price & Density'!$D${mat_row_start}:$D${mat_row_end}"
    mat_table_range_price = f"'Price & Density'!$E${mat_row_start}:$E${mat_row_end}"

    # ------------------------------------------------------------------
    # Tab 2: Grouped Cut List (built first to know exact row bounds for Summary)
    # ------------------------------------------------------------------
    s_cut = _SheetBuilder("Grouped Cut List", freeze_row=3)
    s_cut.add_row(1, [(1, f"GROUPED BEAM CUT LIST — {result.project_name}", 1, None)], height=28)
    s_cut.merge("A1:U1")
    s_cut.add_row(2, [(1, f"CAD Source: {result.cad_source.upper()} | Generated: {result.timestamp_iso} | Currency: {result.currency}", 2, None)], height=20)
    s_cut.merge("A2:U2")

    cut_headers = [
        "Part ID", "Part Name", "Source", "Qty", "LH/RH", "Material", "Profile",
        "Net L (mm)", "Cut L (mm)", "Width b (mm)", "Thick a (mm)",
        "Left End", "Right End", "Partial Status", "End Details",
        "Cutouts", "Holes", "Unit Vol (m3)", "Unit Wt (kg)", "Total Wt (kg)",
        f"Total Cost ({result.currency})",
    ]
    s_cut.add_row(3, [(i + 1, h, 3, None) for i, h in enumerate(cut_headers)], height=28)

    cut_start = 4
    r = cut_start
    for idx, g in enumerate(result.groups):
        row_text_st = 18 if idx % 2 == 1 else 4
        partial_st = 14 if g.has_partial_end_feature else 5
        wt_st = 15 if g.show_cog_marker else 8
        hand_st = 14 if g.handedness in ("LH", "RH") else 5

        # Live Excel formulas referencing editable 'Price & Density' tab:
        # Unit Weight (kg) = Unit Vol (R) * INDEX(Density, MATCH(Material(F), MatNames, 0))
        f_unit_wt = f"R{r}*INDEX({mat_table_range_dens},MATCH(F{r},{mat_table_range_name},0))"
        f_tot_wt = f"S{r}*D{r}"
        # Total Cost supports all 3 pricing modes dynamically via IF()
        f_mode = f"INDEX({mat_table_range_mode},MATCH(F{r},{mat_table_range_name},0))"
        f_price = f"INDEX({mat_table_range_price},MATCH(F{r},{mat_table_range_name},0))"
        f_tot_cost = (
            f'IF({f_mode}="per_kg",T{r}*{f_price},'
            f'IF({f_mode}="per_m",(I{r}/1000)*D{r}*{f_price},R{r}*D{r}*{f_price}))'
        )

        s_cut.add_row(r, [
            (1, g.part_id, 5, None),
            (2, g.part_name, row_text_st, None),
            (3, g.source_type, 5, None),
            (4, g.qty, 6, None),
            (5, g.handedness, hand_st, None),
            (6, g.material, row_text_st, None),
            (7, g.profile_label, row_text_st, None),
            (8, round(g.net_length_mm, 1), 7, None),
            (9, round(g.cut_length_mm, 1), 7, None),
            (10, round(g.width_b_mm, 1), 7, None),
            (11, round(g.thickness_a_mm, 1), 7, None),
            (12, g.left_end_summary, 14 if "partial" in g.left_end_summary else 5, None),
            (13, g.right_end_summary, 14 if "partial" in g.right_end_summary else 5, None),
            (14, g.partial_status, partial_st, None),
            (15, g.end_notes, row_text_st, None),
            (16, g.cutouts_summary, row_text_st, None),
            (17, g.holes_summary, row_text_st, None),
            (18, round(g.unit_volume_m3, 6), 9, None),
            (19, round(g.unit_weight_kg, 3), wt_st, f_unit_wt),
            (20, round(g.total_weight_kg, 3), 8, f_tot_wt),
            (21, round(g.total_cost, 2), 8, f_tot_cost),
        ], height=20)
        r += 1

    cut_end = max(cut_start, r - 1)
    cut_tot_row = r
    s_cut.add_row(cut_tot_row, [
        (1, "TOTALS", 11, None),
        (2, f"{len(result.groups)} unique beams", 11, None),
        (3, "", 11, None),
        (4, result.total_beam_count, 13, f"SUM(D{cut_start}:D{cut_end})" if result.groups else None),
        (5, "", 11, None), (6, "", 11, None), (7, "", 11, None),
        (8, "", 11, None), (9, "", 11, None), (10, "", 11, None), (11, "", 11, None),
        (12, "", 11, None), (13, "", 11, None), (14, "", 11, None), (15, "", 11, None),
        (16, "", 11, None), (17, "", 11, None), (18, "", 11, None), (19, "TOTAL:", 11, None),
        (20, round(result.total_assembly_weight_kg, 2), 12, f"SUM(T{cut_start}:T{cut_end})" if result.groups else None),
        (21, round(result.total_net_cost, 2), 12, f"SUM(U{cut_start}:U{cut_end})" if result.groups else None),
    ], height=24)

    # ------------------------------------------------------------------
    # Tab 3: Stock Shopping Plan (1D Nesting + Purchase Summary)
    # ------------------------------------------------------------------
    s_shop = _SheetBuilder("Stock Shopping Plan", freeze_row=3)
    s_shop.add_row(1, [(1, f"1D STOCK NESTING & SHOPPING PLAN — {result.project_name}", 1, None)], height=28)
    s_shop.merge("A1:M1")
    s_shop.add_row(2, [(1, f"Total Stock Bars: {result.nesting.total_bars} | Overall Waste: {result.nesting.overall_waste_pct}% | Reusable Offcuts: {result.nesting.total_reusable_offcut_m} m", 2, None)], height=20)
    s_shop.merge("A2:M2")

    shop_headers = [
        "Bar #", "Material", "Profile", "Width b (mm)", "Thick a (mm)",
        "Stock L (mm)", "Used L (mm)", "Offcut (mm)", "Reusable?",
        "Waste %", "Bar Vol (m3)", "Bar Wt (kg)", f"Bar Cost ({result.currency})", "Cuts on Bar",
    ]
    s_shop.add_row(3, [(i + 1, h, 3, None) for i, h in enumerate(shop_headers)], height=26)

    bar_start = 4
    br = bar_start
    for bar in result.nesting.bars:
        cuts_desc = " + ".join(f"{c.part_id} ({c.length_mm:g}mm)" for c in bar.cuts)
        f_bwt = f"K{br}*INDEX({mat_table_range_dens},MATCH(B{br},{mat_table_range_name},0))"
        f_bmode = f"INDEX({mat_table_range_mode},MATCH(B{br},{mat_table_range_name},0))"
        f_bprice = f"INDEX({mat_table_range_price},MATCH(B{br},{mat_table_range_name},0))"
        f_bcost = (
            f'IF({f_bmode}="per_kg",L{br}*{f_bprice},'
            f'IF({f_bmode}="per_m",(F{br}/1000)*{f_bprice},K{br}*{f_bprice}))'
        )
        s_shop.add_row(br, [
            (1, f"BAR-{bar.bar_index:02d}", 5, None),
            (2, bar.material, 4, None),
            (3, bar.profile_label, 4, None),
            (4, round(bar.width_b_mm, 1), 7, None),
            (5, round(bar.thickness_a_mm, 1), 7, None),
            (6, bar.stock_length_mm, 6, None),
            (7, round(bar.used_length_mm, 1), 7, None),
            (8, round(bar.offcut_length_mm, 1), 7, None),
            (9, "YES" if bar.is_reusable_offcut else "Scrap", 16 if bar.is_reusable_offcut else 5, None),
            (10, round(bar.waste_pct, 1), 10, None),
            (11, round(bar.bar_volume_m3, 6), 9, None),
            (12, round(bar.bar_weight_kg, 3), 8, f_bwt),
            (13, round(bar.bar_cost, 2), 8, f_bcost),
            (14, cuts_desc, 4, None),
        ], height=20)
        br += 1

    bar_end = max(bar_start, br - 1)
    bar_tot_row = br
    s_shop.add_row(bar_tot_row, [
        (1, "TOTAL", 11, None),
        (2, f"{result.nesting.total_bars} bars", 11, None),
        (3, "", 11, None), (4, "", 11, None), (5, "", 11, None),
        (6, sum(b.stock_length_mm for b in result.nesting.bars), 13, f"SUM(F{bar_start}:F{bar_end})" if result.nesting.bars else None),
        (7, round(sum(b.used_length_mm for b in result.nesting.bars), 1), 12, f"SUM(G{bar_start}:G{bar_end})" if result.nesting.bars else None),
        (8, round(sum(b.offcut_length_mm for b in result.nesting.bars), 1), 12, f"SUM(H{bar_start}:H{bar_end})" if result.nesting.bars else None),
        (9, "", 11, None),
        (10, round(result.nesting.overall_waste_pct, 1), 12, None),
        (11, round(sum(b.bar_volume_m3 for b in result.nesting.bars), 4), 12, f"SUM(K{bar_start}:K{bar_end})" if result.nesting.bars else None),
        (12, round(result.nesting.total_purchase_weight_kg, 2), 12, f"SUM(L{bar_start}:L{bar_end})" if result.nesting.bars else None),
        (13, round(result.nesting.total_purchase_cost, 2), 12, f"SUM(M{bar_start}:M{bar_end})" if result.nesting.bars else None),
        (14, "", 11, None),
    ], height=24)

    # ------------------------------------------------------------------
    # Tab 4: End Features Detail (Explicit Partial vs. Full Audit Table)
    # ------------------------------------------------------------------
    s_end = _SheetBuilder("End Features Detail", freeze_row=3)
    s_end.add_row(1, [(1, "BEAM END ANGLES & RADII — FULL vs. PARTIAL WIDTH SPAN REPORT", 1, None)], height=28)
    s_end.merge("A1:L1")
    s_end.add_row(2, [(1, "Note: 'partial' means the angle or radius does NOT span the entire width (b) of the beam.", 2, None)], height=20)
    s_end.merge("A2:L2")
    end_headers = [
        "Part ID", "Part Name", "Qty", "End Side", "Feature Type", "Cut Kind",
        "Value", "Corner / Side", "Span (mm)", "Beam Width b (mm)", "Width Coverage %", "Span Status",
    ]
    s_end.add_row(3, [(i + 1, h, 3, None) for i, h in enumerate(end_headers)], height=26)

    er = 4
    for g in result.groups:
        rep = g.representative
        if not rep:
            continue
        for ef in rep.left_end_features + rep.right_end_features:
            if ef.feature_type == "angle" and ef.cut_kind == "square":
                continue
            val_str = ef.short_label()
            status_str = "partial" if ef.is_partial else "Full"
            st_status = 14 if ef.is_partial else 16
            s_end.add_row(er, [
                (1, g.part_id, 5, None),
                (2, g.part_name, 4, None),
                (3, g.qty, 6, None),
                (4, ef.end_side, 5, None),
                (5, ef.feature_type.capitalize(), 5, None),
                (6, ef.cut_kind.capitalize(), 5, None),
                (7, val_str, st_status, None),
                (8, ef.corner_position.capitalize(), 5, None),
                (9, round(ef.span_y_mm, 1), 7, None),
                (10, round(ef.beam_width_mm, 1), 7, None),
                (11, round(ef.width_coverage_ratio * 100.0, 1), 10, None),
                (12, status_str, st_status, None),
            ], height=20)
            er += 1
    if er == 4:
        s_end.add_row(4, [(1, "All beams have square 90° ends (no angled cuts or end radii detected).", 4, None)])
        s_end.merge("A4:L4")

    # ------------------------------------------------------------------
    # Tab 5: Fastener Schedule
    # ------------------------------------------------------------------
    s_fast = _SheetBuilder("Fastener Schedule", freeze_row=3)
    s_fast.add_row(1, [(1, f"ESTIMATED FASTENER / BOLT SCHEDULE — {result.project_name}", 1, None)], height=28)
    s_fast.merge("A1:F1")
    s_fast.add_row(2, [(1, "Derived from detected through-holes, countersinks, and counterbores.", 2, None)], height=20)
    s_fast.merge("A2:F2")
    fast_headers = ["Fastener Specification", "Hole Dia (mm)", "Hole Type", "Est. Length (mm)", "Total Qty", "Used In Parts"]
    s_fast.add_row(3, [(i + 1, h, 3, None) for i, h in enumerate(fast_headers)], height=26)
    fr = 4
    for item in result.fasteners:
        s_fast.add_row(fr, [
            (1, item.fastener_spec, 4, None),
            (2, item.hole_diameter_mm, 7, None),
            (3, item.hole_type, 5, None),
            (4, item.estimated_length_mm, 6, None),
            (5, item.qty, 6, None),
            (6, ", ".join(item.used_in_parts), 4, None),
        ], height=20)
        fr += 1
    if fr == 4:
        s_fast.add_row(4, [(1, "No drill holes or countersinks detected in beams.", 4, None)])
        s_fast.merge("A4:F4")

    # ------------------------------------------------------------------
    # Tab 6: Editable Price & Density Table
    # ------------------------------------------------------------------
    s_mat = _SheetBuilder("Price & Density", freeze_row=3)
    s_mat.add_row(1, [(1, "EDITABLE MATERIAL DENSITY & PRICING TABLE", 1, None)], height=28)
    s_mat.merge("A1:H1")
    s_mat.add_row(2, [(1, "Edit yellow cells (Density, Unit Price) — all Weights & Costs across the workbook update automatically!", 2, None)], height=20)
    s_mat.merge("A2:H2")
    mat_headers = [
        "Material", "Category", "Density (kg/m3)", "Pricing Mode",
        f"Unit Price ({result.currency})", "Saw Kerf (mm)", "Coating Type", "Stock Lengths (mm)",
    ]
    s_mat.add_row(3, [(i + 1, h, 3, None) for i, h in enumerate(mat_headers)], height=26)
    mr = mat_row_start
    for mname in used_mats:
        spec = config.resolve_material(mname)
        s_mat.add_row(mr, [
            (1, mname, 4, None),
            (2, spec.category, 5, None),
            (3, spec.density_kg_m3, 17, None),
            (4, spec.pricing_mode, 5, None),
            (5, spec.unit_price, 17, None),
            (6, spec.saw_kerf_mm, 7, None),
            (7, spec.coating_type, 4, None),
            (8, ", ".join(str(x) for x in spec.stock_lengths_mm), 4, None),
        ], height=20)
        mr += 1

    # ------------------------------------------------------------------
    # Tab 1: Executive Summary & Assembly Weight (references Tabs 2 & 3 live!)
    # ------------------------------------------------------------------
    s_sum = _SheetBuilder("Executive Summary", freeze_row=0)
    s_sum.add_row(1, [(1, f"EXECUTIVE BOM & STRUCTURAL SUMMARY — {result.project_name}", 1, None)], height=30)
    s_sum.merge("A1:G1")
    s_sum.add_row(2, [(1, f"Generated: {result.timestamp_iso} | CAD Adapter: {result.cad_source.upper()} | Currency: {result.currency}", 2, None)], height=20)
    s_sum.merge("A2:G2")

    kpis = [
        ("Total Beam Count", result.total_beam_count, 6, f"'Grouped Cut List'!D{cut_tot_row}"),
        ("Unique Beam Types", result.total_unique_groups, 6, None),
        ("Total Assembly Weight (kg)", round(result.total_assembly_weight_kg, 2), 8, f"'Grouped Cut List'!T{cut_tot_row}"),
        ("Total Coating / Surface Area (m2)", round(result.total_surface_area_m2, 3), 8, None),
        (f"Net Material Cost ({result.currency})", round(result.total_net_cost, 2), 8, f"'Grouped Cut List'!U{cut_tot_row}"),
        (f"Gross Stock Purchase Cost ({result.currency})", round(result.total_purchase_cost, 2), 8, f"'Stock Shopping Plan'!M{bar_tot_row}"),
        ("Total Stock Bars / Boards to Buy", result.nesting.total_bars, 6, None),
        ("Overall Stock Waste (%)", round(result.nesting.overall_waste_pct, 1), 10, None),
        ("Reusable Offcuts (m)", round(result.nesting.total_reusable_offcut_m, 2), 8, None),
    ]
    sr = 4
    s_sum.add_row(sr, [(1, "PROJECT KEY METRICS", 3, None), (2, "VALUE", 3, None)], height=22)
    sr += 1
    for lbl, val, st, fm in kpis:
        s_sum.add_row(sr, [(1, lbl, 4, None), (2, val, st, fm)], height=20)
        sr += 1

    # Material & Coating Breakdown
    sr += 1
    s_sum.add_row(sr, [(1, "MATERIAL WEIGHT & SURFACE COATING SCHEDULE", 2, None)], height=22)
    s_sum.merge(f"A{sr}:G{sr}")
    sr += 1
    c_headers = ["Material", "Coating Type", "Parts", "Weight (kg)", "Volume (m3)", "Surface Area (m2)", "Est. Stain/Sealer (L)"]
    s_sum.add_row(sr, [(i + 1, h, 3, None) for i, h in enumerate(c_headers)], height=24)
    sr += 1
    for ms in result.material_summaries:
        s_sum.add_row(sr, [
            (1, ms.material, 4, None),
            (2, ms.coating_type, 4, None),
            (3, ms.total_parts, 6, None),
            (4, round(ms.total_weight_kg, 2), 8, None),
            (5, round(ms.total_volume_m3, 4), 9, None),
            (6, round(ms.total_surface_area_m2, 3), 8, None),
            (7, round(ms.estimated_coating_liters, 2) if ms.estimated_coating_liters > 0 else "N/A (m2)", 8 if ms.estimated_coating_liters > 0 else 5, None),
        ], height=20)
        sr += 1

    # Revision Delta Section
    if result.revision_diff.has_prior:
        sr += 1
        rd = result.revision_diff
        s_sum.add_row(sr, [(1, f"REVISION DELTA vs. {rd.prior_timestamp}", 2, None)], height=22)
        s_sum.merge(f"A{sr}:G{sr}")
        sr += 1
        s_sum.add_row(sr, [(1, "Status", 3, None), (2, "Part ID", 3, None), (3, "Part Name", 3, None), (4, "Details", 3, None)], height=22)
        sr += 1
        for item in rd.added + rd.modified + rd.removed:
            st = 16 if item.status == "ADDED" else (14 if item.status == "MODIFIED" else 15)
            s_sum.add_row(sr, [
                (1, item.status, st, None),
                (2, item.part_id, 5, None),
                (3, item.part_name, 4, None),
                (4, item.summary, 4, None),
            ], height=20)
            s_sum.merge(f"D{sr}:G{sr}")
            sr += 1

    sheets = [s_sum, s_cut, s_shop, s_end, s_fast, s_mat]

    # Optional Tab 7: 2D Sheet Goods Nesting (when wide panels / plywood sheets exist)
    if result.sheet_nesting and result.sheet_nesting.total_sheets > 0:
        s_sh = _SheetBuilder("Sheet Nesting (2D)", freeze_row=3)
        s_sh.add_row(
            1,
            [(1, f"2D SHEET GOODS NESTING — {result.project_name} ({result.sheet_nesting.total_sheets} sheet(s), Waste {result.sheet_nesting.overall_waste_pct:.1f}%)", 1, None)],
            height=28,
        )
        s_sh.merge("A1:I1")
        s_sh.add_row(
            2,
            [(1, f"Standard sheet: {result.sheet_nesting.sheet_length_mm:g} x {result.sheet_nesting.sheet_width_mm:g} mm (Guillotine panel cuts)", 2, None)],
            height=20,
        )
        s_sh.merge("A2:I2")
        sh_headers = [
            "Sheet #", "Material", "Thickness (mm)", "Sheet L (mm)", "Sheet W (mm)",
            "Parts Count", "Used Area (m2)", "Waste %", "Placed Parts (ID: L x W @ X,Y)",
        ]
        s_sh.add_row(3, [(i + 1, h, 3, None) for i, h in enumerate(sh_headers)], height=26)
        shr = 4
        for sp in result.sheet_nesting.sheets:
            pdesc = "; ".join(
                f"{p.part_id} ({p.length_mm:g}x{p.width_mm:g}{' [R]' if p.rotated else ''} @{p.x_mm:g},{p.y_mm:g})"
                for p in sp.placements
            )
            s_sh.add_row(shr, [
                (1, f"SHEET-{sp.sheet_index:02d}", 5, None),
                (2, sp.material, 4, None),
                (3, round(sp.thickness_a_mm, 1), 7, None),
                (4, round(sp.sheet_length_mm, 1), 7, None),
                (5, round(sp.sheet_width_mm, 1), 7, None),
                (6, len(sp.placements), 6, None),
                (7, round(sp.used_area_m2, 4), 9, None),
                (8, round(sp.waste_pct, 1), 10, None),
                (9, pdesc, 4, None),
            ], height=20)
            shr += 1
        sheets.append(s_sh)

    _write_xlsx_package(sheets, filepath)
    return filepath


def _write_xlsx_package(sheets: List[_SheetBuilder], filepath: str) -> None:
    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for i in range(1, len(sheets) + 1):
        content_types.append(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    content_types.append("</Types>")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )

    wb_sheets = []
    wb_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for i, sh in enumerate(sheets, start=1):
        wb_sheets.append(f'<sheet name="{escape(sh.name)}" sheetId="{i}" r:id="rId{i}"/>')
        wb_rels.append(
            f'<Relationship Id="rId{i}" '
            f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{i}.xml"/>'
        )
    wb_rels.append(
        f'<Relationship Id="rId{len(sheets) + 1}" '
        f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        f'Target="styles.xml"/>'
    )
    wb_rels.append("</Relationships>")

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<calcPr fullCalcOnLoad="1"/>'
        f'<sheets>{"".join(wb_sheets)}</sheets>'
        '</workbook>'
    )

    with zipfile.ZipFile(filepath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "".join(content_types))
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", "".join(wb_rels))
        zf.writestr("xl/styles.xml", _STYLES_XML)
        for i, sh in enumerate(sheets, start=1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", sh.to_xml())
