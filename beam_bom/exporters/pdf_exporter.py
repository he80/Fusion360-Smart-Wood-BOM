"""Pure-Python multi-page vector PDF 1.4 generator for Workshop Shop Packet & Supplier Purchase Order.

Zero external dependencies — emits crisp A4 Landscape vector graphics, tables, 1D stock cutting maps,
stacked 2D dimensioned beam drawings (with side profiles, Left/Right end angles & radii + 'partial' tags,
CoG markers, weights), and printable Part ID / QR cut tags.
"""

from __future__ import annotations

import math
from typing import Dict, List, Tuple

from ..schema import BeamGroup, EndFeature, ProjectBOMResult
from .qr_mini import encode_qr

# A4 Landscape in points (72 pt/in)
PAGE_W = 841.89
PAGE_H = 595.28


def _pdf_escape(text: str) -> str:
    """Escape text for PDF literal string in WinAnsi / Helvetica (replace non-Latin1 safely)."""
    repl = (
        text.replace("°", "\xb0")
        .replace("×", "x")
        .replace("Ø", "\xd8")
        .replace("²", "\xb2")
        .replace("³", "\xb3")
        .replace("⊕", "+")
        .replace("▲", "^")
        .replace("—", "-")
        .replace("•", "-")
        .replace("→", "->")
    )
    out = []
    for ch in repl:
        code = ord(ch)
        if ch in ("\\", "(", ")"):
            out.append("\\" + ch)
        elif 32 <= code <= 255:
            out.append(ch)
        else:
            out.append("?")
    return "".join(out)


def _fmt_num(val: float) -> str:
    return f"{val:.1f}".rstrip("0").rstrip(".")


class _PDFCanvas:
    """Minimal vector PDF page drawing helper (top-down coordinate system converted to PDF bottom-up)."""

    def __init__(self, width: float = PAGE_W, height: float = PAGE_H) -> None:
        self.w = width
        self.h = height
        self.ops: List[str] = []

    def _y(self, y_top: float) -> float:
        return self.h - y_top

    def rect(
        self,
        x: float,
        y_top: float,
        w: float,
        h: float,
        fill: Tuple[float, float, float] | None = None,
        stroke: Tuple[float, float, float] | None = None,
        line_width: float = 0.8,
    ) -> None:
        self.ops.append("q")
        self.ops.append(f"{line_width:.2f} w")
        if fill:
            self.ops.append(f"{fill[0]:.3f} {fill[1]:.3f} {fill[2]:.3f} rg")
        if stroke:
            self.ops.append(f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG")
        y_bot = self.h - (y_top + h)
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        self.ops.append(f"{x:.2f} {y_bot:.2f} {w:.2f} {h:.2f} re {op}")
        self.ops.append("Q")

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stroke: Tuple[float, float, float] = (0.1, 0.15, 0.2),
        line_width: float = 0.8,
        dashed: bool = False,
    ) -> None:
        self.ops.append("q")
        self.ops.append(f"{line_width:.2f} w")
        if dashed:
            self.ops.append("[3 2] 0 d")
        self.ops.append(f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG")
        self.ops.append(f"{x1:.2f} {self._y(y1):.2f} m {x2:.2f} {self._y(y2):.2f} l S")
        self.ops.append("Q")

    def polygon(
        self,
        pts: List[Tuple[float, float]],
        fill: Tuple[float, float, float] | None = None,
        stroke: Tuple[float, float, float] | None = (0.06, 0.09, 0.16),
        line_width: float = 1.1,
    ) -> None:
        if len(pts) < 3:
            return
        self.ops.append("q")
        self.ops.append(f"{line_width:.2f} w")
        if fill:
            self.ops.append(f"{fill[0]:.3f} {fill[1]:.3f} {fill[2]:.3f} rg")
        if stroke:
            self.ops.append(f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG")
        cmds = [f"{pts[0][0]:.2f} {self._y(pts[0][1]):.2f} m"]
        for px, py in pts[1:]:
            cmds.append(f"{px:.2f} {self._y(py):.2f} l")
        cmds.append("h")
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        cmds.append(op)
        self.ops.append(" ".join(cmds))
        self.ops.append("Q")

    def circle(
        self,
        cx: float,
        cy_top: float,
        r: float,
        fill: Tuple[float, float, float] | None = None,
        stroke: Tuple[float, float, float] | None = (0.1, 0.1, 0.1),
        line_width: float = 0.9,
    ) -> None:
        # 4-segment Bezier circle approximation
        k = 0.55228475 * r
        cy = self._y(cy_top)
        self.ops.append("q")
        self.ops.append(f"{line_width:.2f} w")
        if fill:
            self.ops.append(f"{fill[0]:.3f} {fill[1]:.3f} {fill[2]:.3f} rg")
        if stroke:
            self.ops.append(f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG")
        path = (
            f"{cx + r:.2f} {cy:.2f} m "
            f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
            f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
            f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
            f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c h "
        )
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        self.ops.append(path + op)
        self.ops.append("Q")

    def text(
        self,
        x: float,
        y_top: float,
        txt: str,
        size: float = 9.0,
        bold: bool = False,
        color: Tuple[float, float, float] = (0.08, 0.12, 0.18),
        align: str = "left",
    ) -> None:
        esc = _pdf_escape(txt)
        font = "/F2" if bold else "/F1"
        est_w = len(txt) * size * (0.54 if bold else 0.50)
        tx = x
        if align == "center":
            tx = x - est_w * 0.5
        elif align == "right":
            tx = x - est_w
        self.ops.append("BT")
        self.ops.append(f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg")
        self.ops.append(f"{font} {size:.1f} Tf")
        self.ops.append(f"1 0 0 1 {tx:.2f} {self._y(y_top):.2f} Tm")
        self.ops.append(f"({esc}) Tj")
        self.ops.append("ET")

    def qr(self, payload: str, x: float, y_top: float, size_pt: float) -> None:
        matrix = encode_qr(payload)
        n = len(matrix)
        cell = size_pt / (n + 2)
        self.rect(x, y_top, size_pt, size_pt, fill=(1, 1, 1), stroke=(0.75, 0.8, 0.85), line_width=0.5)
        ox = x + cell
        oy = y_top + cell
        self.ops.append("q 0.06 0.09 0.16 rg")
        for r in range(n):
            for c in range(n):
                if matrix[r][c]:
                    rx = ox + c * cell
                    ry = self.h - (oy + (r + 1) * cell)
                    self.ops.append(f"{rx:.2f} {ry:.2f} {cell + 0.05:.2f} {cell + 0.05:.2f} re f")
        self.ops.append("Q")

    def stream_bytes(self) -> bytes:
        return ("\n".join(self.ops) + "\n").encode("latin-1", errors="replace")


class _PDFDocument:
    """Assemble multi-page PDF 1.4 binary file with Helvetica & Helvetica-Bold Type1 fonts."""

    def __init__(self) -> None:
        self.pages: List[_PDFCanvas] = []

    def new_page(self) -> _PDFCanvas:
        c = _PDFCanvas()
        self.pages.append(c)
        return c

    def save(self, filepath: str) -> None:
        # Object numbering:
        # 1: Catalog, 2: Pages, 3: Helvetica (/F1), 4: Helvetica-Bold (/F2)
        # For each page i: (5 + 2*i) = Page obj, (6 + 2*i) = Content stream
        objects: List[bytes] = []
        page_ids = [5 + 2 * i for i in range(len(self.pages))]

        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        kids = " ".join(f"{pid} 0 R" for pid in page_ids).encode("ascii")
        objects.append(b"<< /Type /Pages /Kids [ " + kids + b" ] /Count " + str(len(self.pages)).encode("ascii") + b" >>")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

        for i, canvas in enumerate(self.pages):
            stream = canvas.stream_bytes()
            content_id = 6 + 2 * i
            page_dict = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {canvas.w:.2f} {canvas.h:.2f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
            stream_obj = (
                f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
                + stream
                + b"endstream"
            )
            objects.append(page_dict)
            objects.append(stream_obj)

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: List[int] = [0]
        for idx, obj in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{idx} 0 obj\n".encode("ascii"))
            out.extend(obj)
            out.extend(b"\nendobj\n")

        xref_pos = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )
        with open(filepath, "wb") as f:
            f.write(out)


def _draw_page_header(c: _PDFCanvas, title: str, subtitle: str, page_num: int) -> None:
    c.rect(0, 0, PAGE_W, 50, fill=(0.06, 0.09, 0.16))
    c.text(28, 22, title, size=14, bold=True, color=(1, 1, 1))
    c.text(28, 38, subtitle, size=8.5, color=(0.8, 0.85, 0.9))
    c.text(PAGE_W - 28, 24, f"Page {page_num}", size=9, bold=True, color=(0.6, 0.8, 1.0), align="right")


# ---------------------------------------------------------------------------
# 1. Workshop Shop Packet PDF (Multi-Page)
# ---------------------------------------------------------------------------

def export_workshop_packet_pdf(result: ProjectBOMResult, filepath: str) -> str:
    """Export complete multi-page vector Workshop Shop Packet PDF."""
    doc = _PDFDocument()
    page_num = 1

    # --- PAGE 1: Executive BOM, Assembly Weight, Coating Area & Revision Summary ---
    p1 = doc.new_page()
    _draw_page_header(
        p1,
        f"WORKSHOP FABRICATION PACKET - {result.project_name}",
        f"Generated: {result.timestamp_iso} | CAD: {result.cad_source.upper()} | Currency: {result.currency}",
        page_num,
    )

    # KPI Summary Cards
    kpis = [
        ("TOTAL BEAMS", f"{result.total_beam_count} pcs ({result.total_unique_groups} types)"),
        ("ASSEMBLY WEIGHT", f"{result.total_assembly_weight_kg:.2f} kg"),
        ("COATING AREA", f"{result.total_surface_area_m2:.2f} m2"),
        ("STOCK BARS", f"{result.nesting.total_bars} bars ({result.nesting.overall_waste_pct:.1f}% waste)"),
        ("GROSS PURCHASE", f"{result.total_purchase_cost:,.2f} {result.currency}"),
    ]
    kx = 28.0
    kw = (PAGE_W - 56.0 - 40.0) / 5.0
    for lbl, val in kpis:
        p1.rect(kx, 62, kw, 44, fill=(0.95, 0.97, 0.99), stroke=(0.8, 0.85, 0.9), line_width=0.8)
        p1.text(kx + 8, 76, lbl, size=7.5, bold=True, color=(0.35, 0.45, 0.55))
        p1.text(kx + 8, 95, val, size=10.5, bold=True, color=(0.06, 0.12, 0.25))
        kx += kw + 10.0

    # Grouped Cut List Summary Table
    y = 122.0
    p1.text(28, y, "GROUPED BEAM CUT LIST", size=10.5, bold=True, color=(0.12, 0.23, 0.37))
    y += 8.0
    cols = [
        ("ID", 46), ("Part Name", 112), ("Qty", 28), ("Hand", 34), ("Material", 66),
        ("L (mm)", 48), ("b x a", 58), ("Left End", 92), ("Right End", 92),
        ("Partial", 52), ("Unit kg", 46), ("Tot kg", 48), ("Cutouts / Holes", 104),
    ]
    cx = 28.0
    p1.rect(28, y, PAGE_W - 56, 18, fill=(0.12, 0.23, 0.37))
    for h, w in cols:
        p1.text(cx + 3, y + 12, h, size=7.5, bold=True, color=(1, 1, 1))
        cx += w
    y += 18.0

    for idx, g in enumerate(result.groups[:16]):
        bg = (0.97, 0.98, 0.99) if idx % 2 == 1 else (1, 1, 1)
        p1.rect(28, y, PAGE_W - 56, 16, fill=bg, stroke=(0.88, 0.9, 0.93), line_width=0.4)
        vals = [
            g.part_id, g.part_name[:19], str(g.qty), g.handedness, g.material[:11],
            _fmt_num(g.cut_length_mm), f"{_fmt_num(g.width_b_mm)}x{_fmt_num(g.thickness_a_mm)}",
            g.left_end_summary[:18], g.right_end_summary[:18],
            g.partial_status, f"{g.unit_weight_kg:.2f}", f"{g.total_weight_kg:.2f}",
            (g.holes_summary if g.holes_summary != "None" else g.cutouts_summary)[:20],
        ]
        cx = 28.0
        for (h, w), v in zip(cols, vals):
            col_txt = (0.58, 0.25, 0.05) if ("partial" in v.lower()) else (0.1, 0.14, 0.2)
            p1.text(cx + 3, y + 11, v, size=7.2, bold=(h == "ID" or "partial" in v.lower()), color=col_txt)
            cx += w
        y += 16.0

    # Coating / Surface Area Rollup at bottom of Page 1
    y = max(y + 18.0, 415.0)
    p1.text(28, y, "SURFACE FINISH / COATING & WEIGHT SUMMARY BY MATERIAL", size=10, bold=True, color=(0.12, 0.23, 0.37))
    y += 8.0
    mcols = [("Material", 110), ("Coating / Finish", 150), ("Parts", 50), ("Weight (kg)", 85), ("Area (m2)", 85), ("Est. Stain (L)", 85), ("Net Cost", 100)]
    cx = 28.0
    p1.rect(28, y, sum(w for _, w in mcols), 16, fill=(0.2, 0.28, 0.38))
    for h, w in mcols:
        p1.text(cx + 4, y + 11, h, size=7.5, bold=True, color=(1, 1, 1))
        cx += w
    y += 16.0
    for ms in result.material_summaries[:5]:
        p1.rect(28, y, sum(w for _, w in mcols), 15, fill=(1, 1, 1), stroke=(0.88, 0.9, 0.93), line_width=0.4)
        vals = [
            ms.material, ms.coating_type[:26], str(ms.total_parts),
            f"{ms.total_weight_kg:.2f}", f"{ms.total_surface_area_m2:.3f}",
            f"{ms.estimated_coating_liters:.2f} L" if ms.estimated_coating_liters > 0 else "Quote by m2",
            f"{ms.net_material_cost:,.2f}",
        ]
        cx = 28.0
        for (_, w), v in zip(mcols, vals):
            p1.text(cx + 4, y + 10.5, v, size=7.5)
            cx += w
        y += 15.0

    # --- PAGE 2+: 1D Stock Cutting Diagram ---
    if result.nesting.bars:
        bars_per_page = 14
        max_stock = max((b.stock_length_mm for b in result.nesting.bars), default=6000)
        palette = [
            (0.15, 0.39, 0.92), (0.03, 0.57, 0.70), (0.02, 0.59, 0.41),
            (0.85, 0.47, 0.02), (0.49, 0.23, 0.93), (0.86, 0.15, 0.47),
        ]
        pcol = {g.part_id: palette[i % len(palette)] for i, g in enumerate(result.groups)}

        for start in range(0, len(result.nesting.bars), bars_per_page):
            page_num += 1
            pc = doc.new_page()
            _draw_page_header(
                pc,
                f"1D STOCK CUTTING MAP - {result.project_name}",
                f"Total Bars: {result.nesting.total_bars} | Overall Waste: {result.nesting.overall_waste_pct:.1f}% | Reusable Offcuts: {result.nesting.total_reusable_offcut_m:.2f} m",
                page_num,
            )
            by = 70.0
            bar_x0 = 190.0
            bar_max_w = 620.0
            for bar in result.nesting.bars[start:start + bars_per_page]:
                bw = (bar.stock_length_mm / max_stock) * bar_max_w
                pc.text(28, by + 11, f"BAR-{bar.bar_index:02d} {bar.material[:12]}", size=8.5, bold=True)
                pc.text(28, by + 22, f"{_fmt_num(bar.width_b_mm)}x{_fmt_num(bar.thickness_a_mm)} L={bar.stock_length_mm} (W:{bar.waste_pct:.0f}%)", size=7, color=(0.35, 0.4, 0.48))
                pc.rect(bar_x0, by + 2, bw, 20, fill=(0.9, 0.92, 0.95), stroke=(0.45, 0.5, 0.58), line_width=0.6)
                cur_mm = 0.0
                for cut in bar.cuts:
                    cx = bar_x0 + (cur_mm / max_stock) * bar_max_w
                    cw = max(2.0, (cut.length_mm / max_stock) * bar_max_w)
                    pc.rect(cx, by + 2, cw, 20, fill=pcol.get(cut.part_id, (0.2, 0.4, 0.8)), stroke=(1, 1, 1), line_width=0.7)
                    if cw > 38:
                        pc.text(cx + cw * 0.5, by + 15, f"{cut.part_id} ({cut.length_mm:g})", size=7, bold=True, color=(1, 1, 1), align="center")
                    cur_mm += cut.length_mm + bar.kerf_mm
                if bar.offcut_length_mm >= 10:
                    ox = bar_x0 + ((bar.stock_length_mm - bar.offcut_length_mm) / max_stock) * bar_max_w
                    ow = (bar.offcut_length_mm / max_stock) * bar_max_w
                    oc = (0.75, 0.95, 0.8) if bar.is_reusable_offcut else (0.98, 0.8, 0.8)
                    pc.rect(ox, by + 2, ow, 20, fill=oc, stroke=(0.5, 0.55, 0.6), line_width=0.5)
                    if ow > 34:
                        pc.text(ox + ow * 0.5, by + 14.5, f"{bar.offcut_length_mm:g}", size=6.8, bold=True, align="center")
                by += 35.0

    # --- PAGE 3+: Stacked 2D Dimensioned Beam Drawings (Unique Parts Laid Flat Horizontally) ---
    y_limit = PAGE_H - 35.0
    cur_p = None
    y_pos = 66.0

    for g in result.groups:
        rep = g.representative
        needs_side = bool(rep and rep.needs_side_profile)
        card_h = 152.0 if needs_side else 112.0
        if cur_p is None or (y_pos + card_h > y_limit):
            page_num += 1
            cur_p = doc.new_page()
            _draw_page_header(
                cur_p,
                f"2D BEAM SHOP DRAWINGS (FLAT HORIZONTAL) - {result.project_name}",
                "Unique beams laid flat on wide face (b) with long side (L) horizontal | End angles & radii shown on side where they appear ('partial' = < full width)",
                page_num,
            )
            y_pos = 62.0

        _draw_beam_card_pdf(cur_p, g, 28.0, y_pos, PAGE_W - 56.0, card_h)
        y_pos += card_h + 10.0

    # --- FINAL PAGE(S): Printable Part ID / QR Cut Tags ---
    tags_per_page = 12  # 3 cols x 4 rows
    for start in range(0, len(result.groups), tags_per_page):
        page_num += 1
        pt = doc.new_page()
        _draw_page_header(
            pt,
            f"PRINTABLE PART ID & QR CUT TAGS - {result.project_name}",
            "Cut along dashed borders and attach to fabricated beams before assembly/finishing",
            page_num,
        )
        cols_n = 3
        tw = 250.0
        th = 112.0
        gx, gy = 17.0, 14.0
        for i_local, g in enumerate(result.groups[start:start + tags_per_page]):
            r = i_local // cols_n
            c_idx = i_local % cols_n
            tx = 28.0 + c_idx * (tw + gx)
            ty = 64.0 + r * (th + gy)
            pt.rect(tx, ty, tw, th, fill=(1, 1, 1), stroke=(0.25, 0.32, 0.4), line_width=0.9)
            pt.rect(tx, ty, tw, 22, fill=(0.12, 0.23, 0.37))
            pt.text(tx + 8, ty + 14.5, f"{g.part_id}   QTY: {g.qty} ({g.handedness})", size=9.5, bold=True, color=(1, 1, 1))
            payload = f"{g.part_id}|{g.part_name[:12]}|{g.cut_length_mm:g}x{g.width_b_mm:g}x{g.thickness_a_mm:g}|Q{g.qty}"
            pt.qr(payload, tx + tw - 74, ty + 27, 68)
            pt.text(tx + 8, ty + 38, g.part_name[:22], size=9, bold=True)
            pt.text(tx + 8, ty + 52, f"L={_fmt_num(g.cut_length_mm)} x b={_fmt_num(g.width_b_mm)} x a={_fmt_num(g.thickness_a_mm)}", size=8)
            pt.text(tx + 8, ty + 65, f"{g.material} | {g.unit_weight_kg:.2f} kg", size=7.8, color=(0.3, 0.38, 0.45))
            pt.text(tx + 8, ty + 80, f"L: {g.left_end_summary[:22]}", size=7.8, bold=("partial" in g.left_end_summary), color=(0.58, 0.25, 0.05))
            pt.text(tx + 8, ty + 94, f"R: {g.right_end_summary[:22]}", size=7.8, bold=("partial" in g.right_end_summary), color=(0.58, 0.25, 0.05))

    doc.save(filepath)
    return filepath


def _draw_beam_card_pdf(c: _PDFCanvas, g: BeamGroup, x: float, y: float, w: float, h: float) -> None:
    rep = g.representative
    L = max(g.net_length_mm, 1.0)
    b = max(g.width_b_mm, 1.0)
    a = max(g.thickness_a_mm, 1.0)
    needs_side = bool(rep and rep.needs_side_profile)

    c.rect(x, y, w, h, fill=(1, 1, 1), stroke=(0.78, 0.82, 0.88), line_width=0.9)
    c.rect(x, y, w, 21, fill=(0.94, 0.96, 0.98))
    c.rect(x + 6, y + 3, 56, 15, fill=(0.12, 0.23, 0.37))
    c.text(x + 34, y + 13.5, g.part_id, size=8.5, bold=True, color=(1, 1, 1), align="center")

    hand_tag = f" [{g.handedness}]" if g.handedness in ("LH", "RH") else ""
    hdr = (
        f"{g.part_name}{hand_tag} | QTY: {g.qty} | {g.material} | "
        f"L={_fmt_num(g.cut_length_mm)} x b={_fmt_num(b)} x a={_fmt_num(a)} mm | Wt: {g.unit_weight_kg:.2f} kg"
    )
    c.text(x + 70, y + 13.5, hdr[:92], size=8.2, bold=True, color=(0.06, 0.1, 0.18))
    c.text(x + w - 8, y + 13.5, "^ SHOW FACE UP", size=7.5, bold=True, color=(0.02, 0.42, 0.65), align="right")

    draw_x = x + 115.0
    draw_w = w - 230.0
    scale = min(draw_w / L, 36.0 / b)
    beam_L_pt = L * scale
    beam_b_pt = max(14.0, b * scale)
    scale_y = beam_b_pt / b
    bx0 = draw_x + (draw_w - beam_L_pt) * 0.5
    by0 = y + 40.0

    fill_col = (0.99, 0.95, 0.80) if g.material_category == "wood" else (0.90, 0.93, 0.96)
    contours = rep.flat_outline_2d if (rep and rep.flat_outline_2d) else [[(0, 0), (L, 0), (L, b), (0, b)]]
    for poly in contours:
        pts = [(bx0 + px * scale, by0 + (beam_b_pt - py * scale_y)) for px, py in poly]
        c.polygon(pts, fill=fill_col, stroke=(0.06, 0.09, 0.16), line_width=1.0)

    # Length dimension bar
    dy = by0 - 11.0
    c.line(bx0, dy, bx0 + beam_L_pt, dy, line_width=0.6)
    c.line(bx0, dy - 3, bx0, by0 - 1, line_width=0.5)
    c.line(bx0 + beam_L_pt, dy - 3, bx0 + beam_L_pt, by0 - 1, line_width=0.5)
    c.text(bx0 + beam_L_pt * 0.5, dy - 2, f"L = {_fmt_num(L)} mm", size=7.5, bold=True, align="center")
    c.text(bx0 + beam_L_pt * 0.5, by0 + beam_b_pt * 0.5 + 2.5, f"b = {_fmt_num(b)}", size=7.2, color=(0.3, 0.35, 0.42), align="center")

    # Holes & cutouts
    if rep:
        for ct in rep.cutouts:
            cx = bx0 + ct.x_start_mm * scale
            cw = max(2.5, ct.length_mm * scale)
            cy = by0 + (beam_b_pt - ct.y_end_mm * scale_y)
            ch = max(2.5, ct.width_mm * scale_y)
            c.rect(cx, cy, cw, ch, fill=(0.8, 0.84, 0.88), stroke=(0.3, 0.35, 0.42), line_width=0.6)
        for hl in rep.holes:
            if hl.face_side == "flat":
                hx = bx0 + hl.x_mm * scale
                hy = by0 + (beam_b_pt - hl.y_mm * scale_y)
                hr = max(2.0, hl.diameter_mm * 0.5 * scale)
                c.circle(hx, hy, hr, fill=(1, 1, 1), stroke=(0.06, 0.09, 0.16), line_width=0.8)
                c.text(hx, by0 + beam_b_pt + 9, f"Ø{hl.diameter_mm:g}@{hl.x_mm:g}", size=6.2, align="center")

    # CoG marker for heavy beams (> 25 kg)
    if g.show_cog_marker:
        cgx = bx0 + g.cog_x_mm * scale
        cgy = by0 + beam_b_pt * 0.5
        c.circle(cgx, cgy, 4.5, stroke=(0.85, 0.12, 0.12), line_width=1.1)
        c.line(cgx - 7, cgy, cgx + 7, cgy, stroke=(0.85, 0.12, 0.12), line_width=0.9)
        c.line(cgx, cgy - 7, cgx, cgy + 7, stroke=(0.85, 0.12, 0.12), line_width=0.9)
        c.text(cgx, by0 - 2.5, f"+ CoG @{g.cog_x_mm:.0f} ({g.unit_weight_kg:.1f}kg)", size=6.8, bold=True, color=(0.85, 0.12, 0.12), align="center")

    # End callouts ON THE SIDE WHERE THEY APPEAR
    if rep:
        for i_l, ef in enumerate(rep.left_end_features):
            _draw_end_callout_pdf(c, ef, bx0, by0, beam_L_pt, beam_b_pt, scale, i_l)
        for i_r, ef in enumerate(rep.right_end_features):
            _draw_end_callout_pdf(c, ef, bx0, by0, beam_L_pt, beam_b_pt, scale, i_r)

    # Projected Side-Thickness Profile (a)
    if needs_side and rep:
        sh = max(10.0, a * scale)
        scale_z = sh / a
        sy0 = by0 + beam_b_pt + 20.0
        c.text(bx0 - 6, sy0 + sh * 0.5 + 2.5, f"SIDE a={_fmt_num(a)}", size=6.8, bold=True, color=(0.3, 0.35, 0.42), align="right")
        for spoly in (rep.side_outline_2d or [[(0, 0), (L, 0), (L, a), (0, a)]]):
            pts = [(bx0 + px * scale, sy0 + (sh - pz * scale_z)) for px, pz in spoly]
            c.polygon(pts, fill=(0.88, 0.91, 0.94), stroke=(0.06, 0.09, 0.16), line_width=0.8)


def _draw_end_callout_pdf(
    c: _PDFCanvas,
    ef: EndFeature,
    bx0: float,
    by0: float,
    beam_L_pt: float,
    beam_b_pt: float,
    scale: float,
    idx_offset: int,
) -> None:
    lbl = ef.short_label()
    is_left = ef.end_side == "Left"
    ax = bx0 + ef.anchor_x_mm * scale
    ay = by0 + (beam_b_pt - ef.anchor_y_mm * scale)

    tx = (bx0 - 12.0) if is_left else (bx0 + beam_L_pt + 12.0)
    if ef.corner_position == "top":
        ty = by0 + 8.0 + idx_offset * 12.0
    elif ef.corner_position == "bottom":
        ty = by0 + beam_b_pt - 2.0 - idx_offset * 12.0
    else:
        ty = by0 + beam_b_pt * 0.5 + 3.0 + idx_offset * 12.0

    col_s = (0.72, 0.32, 0.04) if ef.is_partial else (0.11, 0.30, 0.85)
    col_f = (0.99, 0.95, 0.78) if ef.is_partial else (0.86, 0.92, 0.99)
    pw = max(36.0, len(lbl) * 4.5 + 10.0)
    px = (tx - pw) if is_left else tx
    c.line(ax, ay, (tx + 2) if is_left else (tx - 2), ty - 3, stroke=col_s, line_width=0.7, dashed=True)
    c.circle(ax, ay, 1.8, fill=col_s, stroke=None)
    c.rect(px, ty - 9, pw, 11.5, fill=col_f, stroke=col_s, line_width=0.6)
    c.text(px + pw * 0.5, ty - 0.5, lbl, size=6.8, bold=True, color=col_s, align="center")


# ---------------------------------------------------------------------------
# 2. Clean Supplier Purchase Order PDF (Raw Stock Only — No Shop Drawings)
# ---------------------------------------------------------------------------

def export_supplier_po_pdf(result: ProjectBOMResult, filepath: str) -> str:
    """Export clean vendor quote / Supplier Purchase Order PDF."""
    doc = _PDFDocument()
    p = doc.new_page()
    _draw_page_header(
        p,
        f"SUPPLIER PURCHASE ORDER / QUOTE REQUEST - {result.project_name}",
        f"Date: {result.timestamp_iso} | Raw Stock Order Only (No Workshop Cut Drawings)",
        1,
    )

    cols = [
        ("#", 28), ("Material", 110), ("Profile", 130), ("Section (b x a mm)", 110),
        ("Stock Length (mm)", 95), ("Qty (Bars)", 65), ("Total Linear (m)", 80),
        ("Total Weight (kg)", 85), (f"Est. Cost ({result.currency})", 82),
    ]
    y = 74.0
    cx = 28.0
    p.rect(28, y, sum(w for _, w in cols), 22, fill=(0.12, 0.23, 0.37))
    for h, w in cols:
        p.text(cx + 4, y + 14, h, size=8.2, bold=True, color=(1, 1, 1))
        cx += w
    y += 22.0

    for idx, line in enumerate(result.nesting.purchase_lines, start=1):
        bg = (0.97, 0.98, 0.99) if idx % 2 == 1 else (1, 1, 1)
        p.rect(28, y, sum(w for _, w in cols), 18, fill=bg, stroke=(0.86, 0.89, 0.93), line_width=0.5)
        vals = [
            str(idx),
            line.material,
            line.profile_label[:22],
            f"{_fmt_num(line.width_b_mm)} x {_fmt_num(line.thickness_a_mm)}",
            f"{line.stock_length_mm:,}",
            str(line.qty_bars),
            f"{line.total_linear_m:.2f} m",
            f"{line.total_weight_kg:.2f} kg",
            f"{line.total_cost:,.2f}",
        ]
        cx = 28.0
        for (_, w), v in zip(cols, vals):
            p.text(cx + 4, y + 12.5, v, size=8.2)
            cx += w
        y += 18.0

    # Totals bar
    y += 6.0
    p.rect(28, y, sum(w for _, w in cols), 22, fill=(0.90, 0.93, 0.97), stroke=(0.12, 0.23, 0.37), line_width=1.0)
    p.text(36, y + 14.5, "ORDER TOTALS", size=9, bold=True, color=(0.06, 0.12, 0.25))
    p.text(28 + 28 + 110 + 130 + 110 + 95 + 4, y + 14.5, f"{result.nesting.total_bars} bars", size=9, bold=True)
    p.text(28 + 28 + 110 + 130 + 110 + 95 + 65 + 4, y + 14.5, f"{result.nesting.total_stock_length_m:.2f} m", size=9, bold=True)
    p.text(28 + 28 + 110 + 130 + 110 + 95 + 65 + 80 + 4, y + 14.5, f"{result.nesting.total_purchase_weight_kg:.2f} kg", size=9, bold=True)
    p.text(28 + 28 + 110 + 130 + 110 + 95 + 65 + 80 + 85 + 4, y + 14.5, f"{result.nesting.total_purchase_cost:,.2f}", size=9, bold=True)

    doc.save(filepath)
    return filepath
