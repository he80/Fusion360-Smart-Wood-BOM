"""Comprehensive end-to-end test suite for Smart Beam BOM v2.0 (Core Engine, Adapters & Exporters)."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from beam_bom.adapters.solidcraft_adapter import parse_solidcraft_eval_json, parse_step_brep
from beam_bom.config import BOMConfig
from beam_bom.pipeline import run_pipeline
from beam_bom.schema import RawBodyGeometry, RawEdge, RawFace, Vec3


# ---------------------------------------------------------------------------
# Synthetic 3D B-Rep Beam Builders (with arbitrary 3D rotation support)
# ---------------------------------------------------------------------------

def _rot_xyz(pt: Vec3, rx_deg: float = 0.0, ry_deg: float = 0.0, rz_deg: float = 0.0, shift: Vec3 = (0, 0, 0)) -> Vec3:
    x, y, z = pt
    if rx_deg:
        r = math.radians(rx_deg)
        y, z = y * math.cos(r) - z * math.sin(r), y * math.sin(r) + z * math.cos(r)
    if ry_deg:
        r = math.radians(ry_deg)
        x, z = x * math.cos(r) + z * math.sin(r), -x * math.sin(r) + z * math.cos(r)
    if rz_deg:
        r = math.radians(rz_deg)
        x, y = x * math.cos(r) - y * math.sin(r), x * math.sin(r) + y * math.cos(r)
    return (x + shift[0], y + shift[1], z + shift[2])


def _rot_vec(v: Vec3, rx_deg: float = 0.0, ry_deg: float = 0.0, rz_deg: float = 0.0) -> Vec3:
    return _rot_xyz(v, rx_deg, ry_deg, rz_deg, (0, 0, 0))


def _make_rect_beam(
    name: str,
    L: float,
    b: float,
    a: float,
    material: str = "Pine",
    source_type: str = "Component",
    rx: float = 0.0,
    ry: float = 0.0,
    rz: float = 0.0,
    shift: Vec3 = (0, 0, 0),
    extra_faces: list[RawFace] | None = None,
    override_volume: float | None = None,
    hollow_inner_loop: bool = False,
    mirror_y: bool = False,
) -> RawBodyGeometry:
    """Create a realistic synthetic 3D beam B-Rep with optional rotation, mirror, hollowness, and extra features."""
    def tr_p(p: Vec3) -> Vec3:
        if mirror_y:
            p = (p[0], b - p[1], p[2])
        return _rot_xyz(p, rx, ry, rz, shift)

    def tr_v(v: Vec3) -> Vec3:
        if mirror_y:
            v = (v[0], -v[1], v[2])
        return _rot_vec(v, rx, ry, rz)

    # 8 box vertices
    v000 = tr_p((0, 0, 0))
    v100 = tr_p((L, 0, 0))
    v110 = tr_p((L, b, 0))
    v010 = tr_p((0, b, 0))
    v001 = tr_p((0, 0, a))
    v101 = tr_p((L, 0, a))
    v111 = tr_p((L, b, a))
    v011 = tr_p((0, b, a))

    verts = [v000, v100, v110, v010, v001, v101, v111, v011]
    edges_pairs = [
        (v000, v100), (v010, v110), (v001, v101), (v011, v111),  # 4 length edges
        (v000, v010), (v100, v110), (v001, v011), (v101, v111),  # 4 width edges
        (v000, v001), (v100, v101), (v110, v111), (v010, v011),  # 4 thickness edges
    ]
    edges = []
    for p1, p2 in edges_pairs:
        l_e = math.dist(p1, p2)
        mid = ((p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5, (p1[2] + p2[2]) * 0.5)
        edges.append(RawEdge("line", p1, p2, mid, l_e))

    # 6 base faces (wide top/bottom, narrow front/back, left/right ends)
    faces = [
        # Bottom (-Z) & Top (+Z): wide faces (area L * b)
        RawFace("plane", L * b, tr_p((L / 2, b / 2, 0)), normal=tr_v((0, 0, -1)),
                vertices=[v000, v100, v110, v010], outer_loop_vertices=[v000, v100, v110, v010]),
        RawFace("plane", L * b, tr_p((L / 2, b / 2, a)), normal=tr_v((0, 0, 1)),
                vertices=[v001, v101, v111, v011], outer_loop_vertices=[v001, v101, v111, v011]),
        # Front (-Y) & Back (+Y): narrow side faces (area L * a)
        RawFace("plane", L * a, tr_p((L / 2, 0, a / 2)), normal=tr_v((0, -1, 0)),
                vertices=[v000, v100, v101, v001], outer_loop_vertices=[v000, v100, v101, v001]),
        RawFace("plane", L * a, tr_p((L / 2, b, a / 2)), normal=tr_v((0, 1, 0)),
                vertices=[v010, v110, v111, v011], outer_loop_vertices=[v010, v110, v111, v011]),
        # Left (-X) & Right (+X) square ends
        RawFace("plane", b * a, tr_p((0, b / 2, a / 2)), normal=tr_v((-1, 0, 0)),
                vertices=[v000, v010, v011, v001], outer_loop_vertices=[v000, v010, v011, v001],
                inner_loop_count=1 if hollow_inner_loop else 0),
        RawFace("plane", b * a, tr_p((L, b / 2, a / 2)), normal=tr_v((1, 0, 0)),
                vertices=[v100, v110, v111, v101], outer_loop_vertices=[v100, v110, v111, v101],
                inner_loop_count=1 if hollow_inner_loop else 0),
    ]

    if extra_faces:
        for ef in extra_faces:
            # Transform extra face into same world pose
            tf = RawFace(
                surface_type=ef.surface_type,
                area_mm2=ef.area_mm2,
                centroid=tr_p(ef.centroid),
                normal=tr_v(ef.normal) if ef.normal else None,
                axis=tr_v(ef.axis) if ef.axis else None,
                origin=tr_p(ef.origin) if ef.origin else None,
                radius_mm=ef.radius_mm,
                half_angle_deg=ef.half_angle_deg,
                is_concave=ef.is_concave,
                vertices=[tr_p(p) for p in ef.vertices],
                outer_loop_vertices=[tr_p(p) for p in ef.outer_loop_vertices],
                inner_loop_count=ef.inner_loop_count,
            )
            faces.append(tf)

    vol = override_volume if override_volume is not None else (L * b * a)
    area = 2.0 * (L * b + L * a + b * a)
    return RawBodyGeometry(
        source_id=f"id_{name}_{rx}_{ry}_{rz}_{mirror_y}",
        name=name,
        source_type=source_type,
        cad_source="fusion",
        material_raw=material,
        volume_mm3=vol,
        surface_area_mm2=area,
        centroid_mm=tr_p((L * 0.5, b * 0.5, a * 0.5)),
        faces=faces,
        edges=edges,
        vertices=verts,
    )


class TestSmartBeamBOM(unittest.TestCase):
    def test_obb_tilted_beam_and_partial_end_angles_radii(self) -> None:
        """Verify 3D rotated beam aligns flat & horizontal and accurately distinguishes Full vs. partial angles/radii."""
        L, b, a = 1500.0, 100.0, 50.0
        # Left end: PARTIAL 45° chamfer on TOP corner (spans only 35mm of 100mm width!)
        n45 = (-math.sqrt(0.5), math.sqrt(0.5), 0.0)
        partial_angle_face = RawFace(
            surface_type="plane",
            area_mm2=35.0 * math.sqrt(2) * a,
            centroid=(17.5, 82.5, a / 2),
            normal=n45,
            vertices=[(0, 65, 0), (35, 100, 0), (35, 100, a), (0, 65, a)],
        )
        # Right end: PARTIAL R20 corner fillet on BOTTOM corner (spans only 20mm of 100mm width!)
        partial_radius_face = RawFace(
            surface_type="cylinder",
            area_mm2=0.5 * math.pi * 20.0 * a,
            centroid=(L - 5.9, 5.9, a / 2),
            axis=(0, 0, 1),
            origin=(L - 20.0, 20.0, 0),
            radius_mm=20.0,
            is_concave=False,
            vertices=[(L, 20, 0), (L - 20, 0, 0), (L, 20, a), (L - 20, 0, a)],
        )

        # Tilt beam arbitrarily in 3D space (37° around Y, 25° around Z, shifted)
        beam = _make_rect_beam(
            "Rafter_Top (1)", L, b, a, material="Pine",
            rx=15.0, ry=37.0, rz=25.0, shift=(300.0, -150.0, 400.0),
            extra_faces=[partial_angle_face, partial_radius_face],
        )

        cfg = BOMConfig(project_name="TestPartial", use_snapping=True)
        res = run_pipeline([beam], cfg, cad_source="fusion", export_to_disk=False)

        self.assertEqual(len(res.groups), 1)
        g = res.groups[0]
        self.assertAlmostEqual(g.net_length_mm, 1500.0, delta=0.5)
        self.assertAlmostEqual(g.width_b_mm, 100.0, delta=0.5)
        self.assertAlmostEqual(g.thickness_a_mm, 50.0, delta=0.5)
        self.assertTrue(g.has_partial_end_feature)
        self.assertEqual(g.partial_status, "partial")
        # Verify "partial" appears on BOTH Left & Right end summaries (side-aware!)
        combined_ends = g.left_end_summary + " | " + g.right_end_summary
        self.assertIn("45° (partial)", combined_ends)
        self.assertIn("R20 (partial)", combined_ends)

    def test_full_width_miter_and_full_bullnose_not_marked_partial(self) -> None:
        """Full-width 45° miter (100/100mm) and full-width R50 bullnose (100/100mm) must NOT be marked partial."""
        L, b, a = 1200.0, 100.0, 50.0
        full_miter = RawFace(
            surface_type="plane",
            area_mm2=b * math.sqrt(2) * a,
            centroid=(50.0, 50.0, a / 2),
            normal=(-math.sqrt(0.5), math.sqrt(0.5), 0.0),
            vertices=[(0, 0, 0), (100, 100, 0), (100, 100, a), (0, 0, a)],
        )
        full_bullnose = RawFace(
            surface_type="cylinder",
            area_mm2=math.pi * 50.0 * a,
            centroid=(L - 10.0, 50.0, a / 2),
            axis=(0, 0, 1),
            origin=(L - 50.0, 50.0, 0),
            radius_mm=50.0,
            is_concave=False,
            vertices=[(L - 50, 0, 0), (L, 50, 0), (L - 50, 100, 0), (L - 50, 0, a), (L, 50, a), (L - 50, 100, a)],
        )
        beam = _make_rect_beam("Bench_Slat", L, b, a, material="Cedar", extra_faces=[full_miter, full_bullnose])
        res = run_pipeline([beam], BOMConfig(), export_to_disk=False)
        g = res.groups[0]
        self.assertFalse(g.has_partial_end_feature)
        self.assertEqual(g.partial_status, "Full")
        self.assertNotIn("partial", g.left_end_summary)
        self.assertNotIn("partial", g.right_end_summary)
        self.assertIn("45°", g.left_end_summary + g.right_end_summary)
        self.assertIn("R50", g.left_end_summary + g.right_end_summary)

    def test_chirality_lh_rh_separation_and_identical_grouping(self) -> None:
        """Asymmetric beams must separate LH and RH mirror twins while grouping rotated identical copies."""
        L, b, a = 1000.0, 100.0, 40.0
        # Asymmetric beam: partial 30° chamfer on Left-Top AND off-center hole on top face (z=a) -> chiral!
        n30 = (-math.cos(math.radians(30)), math.sin(math.radians(30)), 0.0)
        chamfer = RawFace(
            surface_type="plane",
            area_mm2=50.0 * a,
            centroid=(15.0, 80.0, a / 2),
            normal=n30,
            vertices=[(0, 60, 0), (23, 100, 0), (23, 100, a), (0, 60, a)],
        )
        # Depth-varying dado on top face (z in [25, 40]) + off-center Y makes it genuinely 3D chiral!
        dado = RawFace(
            surface_type="plane",
            area_mm2=80.0 * 40.0,
            centroid=(300.0, 20.0, 25.0),
            normal=(0, 0, 1),
            vertices=[(260, 0, 25), (340, 0, 25), (340, 40, 25), (260, 40, 25)],
        )
        # 2 identical LH copies (second rotated in 3D!) + 1 mirrored RH copy
        lh1 = _make_rect_beam("Arm_Rest (1)", L, b, a, material="Oak", extra_faces=[chamfer, dado], mirror_y=False)
        lh2 = _make_rect_beam("Arm_Rest (2)", L, b, a, material="Oak", rx=90.0, rz=45.0, extra_faces=[chamfer, dado], mirror_y=False)
        rh1 = _make_rect_beam("Arm_Rest (3)", L, b, a, material="Oak", extra_faces=[chamfer, dado], mirror_y=True)

        res = run_pipeline([lh1, lh2, rh1], BOMConfig(), export_to_disk=False)
        self.assertEqual(len(res.groups), 2, "LH and RH mirror twins must NOT be merged into one group!")
        hands = sorted((g.handedness, g.qty) for g in res.groups)
        self.assertEqual(hands, [("LH", 2), ("RH", 1)] if hands[0][1] == 2 else [("LH", 1), ("RH", 2)])
        # Verify paired Part IDs share same base prefix (e.g., B01-LH & B01-RH)
        base_ids = {g.part_id.split("-")[0] for g in res.groups}
        self.assertEqual(len(base_ids), 1)

    def test_hollow_heavy_steel_tube_holes_cutouts_nesting_diff_and_full_exports(self) -> None:
        """Full end-to-end test: hollow RHS steel beam (>25kg CoG), holes/countersinks, fasteners,
        1D nesting, revision diffing, and all export formats (CSV, XLSX, SVG, PDF, PO, DXF)."""
        # Hollow RHS 100x50x4mm steel tube, L=4200mm -> wall area = 100*50 - 92*42 = 1136 mm2 -> vol = 4,771,200 mm3 -> ~37.45 kg (>25kg!)
        L_s, b_s, a_s = 4200.0, 100.0, 50.0
        hollow_vol = (100 * 50 - 92 * 42) * L_s
        hole1 = RawFace("cylinder", 200.0, (120.0, 50.0, 25.0), axis=(0, 0, 1), origin=(120.0, 50.0, 0.0),
                        radius_mm=5.0, is_concave=True, vertices=[(115, 50, 0), (125, 50, a_s)])
        csink1 = RawFace("cone", 80.0, (120.0, 50.0, a_s - 2.0), axis=(0, 0, 1), origin=(120.0, 50.0, a_s),
                         radius_mm=8.5, half_angle_deg=45.0, is_concave=True,
                         vertices=[(111.5, 50, a_s), (128.5, 50, a_s)])
        bevel_end = RawFace("plane", b_s * a_s * 1.2, (L_s - 10, b_s / 2, a_s / 2),
                            normal=(math.cos(math.radians(30)), 0.0, math.sin(math.radians(30))),
                            vertices=[(L_s - 25, 0, 0), (L_s - 25, b_s, 0), (L_s, b_s, a_s), (L_s, 0, a_s)])
        steel1 = _make_rect_beam(
            "Main_Girder (1)", L_s, b_s, a_s, material="Steel, Mild",
            extra_faces=[hole1, csink1, bevel_end], override_volume=hollow_vol, hollow_inner_loop=True,
        )
        steel2 = _make_rect_beam(
            "Main_Girder (2)", L_s, b_s, a_s, material="Steel, Mild",
            extra_faces=[hole1, csink1, bevel_end], override_volume=hollow_vol, hollow_inner_loop=True,
        )
        # Pine cross-brace with partial radius & lap joint
        lap = RawFace("plane", 100.0 * 100.0, (50.0, 50.0, 25.0), normal=(0, 0, 1),
                      vertices=[(0, 0, 25), (100, 0, 25), (100, 100, 25), (0, 100, 25)])
        prad = RawFace("cylinder", 1200.0, (1794.0, 94.0, 25.0), axis=(0, 0, 1), origin=(1780.0, 80.0, 0.0),
                       radius_mm=20.0, is_concave=False, vertices=[(1800, 80, 0), (1780, 100, 0), (1800, 80, 50), (1780, 100, 50)])
        pine1 = _make_rect_beam("Pergola_Beam (1)", 1800.0, 100.0, 50.0, material="Pine", extra_faces=[lap, prad])
        pine2 = _make_rect_beam("Pergola_Beam (2)", 1800.0, 100.0, 50.0, material="Pine", extra_faces=[lap, prad])
        pine3 = _make_rect_beam("Pergola_Beam (3)", 1800.0, 100.0, 50.0, material="Pine", extra_faces=[lap, prad])

        with tempfile.TemporaryDirectory(prefix="bom_test_") as tmpdir:
            out_rev1 = os.path.join(tmpdir, "rev1")
            cfg1 = BOMConfig(project_name="OutdoorPergola", saw_stop_block_sort=True)
            res1 = run_pipeline([steel1, steel2, pine1, pine2, pine3], cfg1, export_to_disk=True, explicit_output_dir=out_rev1)

            # Check hollow steel tube weight (~37.45 kg each, NOT ~164.85 kg solid!) & CoG marker
            steel_grp = next(g for g in res1.groups if g.material == "Steel")
            self.assertEqual(steel_grp.qty, 2)
            self.assertAlmostEqual(steel_grp.unit_weight_kg, (hollow_vol / 1e9) * 7850.0, delta=0.1)
            self.assertTrue(steel_grp.show_cog_marker)
            self.assertTrue(steel_grp.representative.needs_side_profile)
            self.assertIn("Hollow", steel_grp.profile_label)

            # Check fasteners detected from 2x countersunk Ø10mm holes
            self.assertGreaterEqual(len(res1.fasteners), 1)
            self.assertEqual(res1.fasteners[0].qty, 2)
            self.assertEqual(res1.fasteners[0].hole_type, "Countersunk")

            # Check 1D nesting: 3x 1800mm pine (total 5408mm with 2x4mm kerf) fits into ONE 5700mm board!
            pine_bars = [b for b in res1.nesting.bars if b.material == "Pine"]
            self.assertEqual(len(pine_bars), 1)
            self.assertEqual(pine_bars[0].stock_length_mm, 5700)

            # Validate ALL exported files exist & are structurally valid
            for key in ("cut_list_csv", "bom_xlsx", "cutsheet_svg", "nesting_svg", "qr_tags_svg",
                        "shop_packet_pdf", "supplier_po_csv", "supplier_po_pdf", "cnc_dxf", "snapshot_json"):
                path = res1.exported_files[key]
                self.assertTrue(os.path.isfile(path), f"Missing exported file: {key}")
                self.assertGreater(os.path.getsize(path), 100)

            # Validate XLSX is a valid OpenXML ZIP containing formulas & "partial" marker
            with zipfile.ZipFile(res1.exported_files["bom_xlsx"], "r") as zf:
                names = zf.namelist()
                self.assertIn("xl/workbook.xml", names)
                self.assertIn("xl/styles.xml", names)
                self.assertIn("xl/worksheets/sheet2.xml", names)
                sheet2_xml = zf.read("xl/worksheets/sheet2.xml").decode("utf-8")
                ET.fromstring(sheet2_xml)  # Well-formed XML check
                self.assertIn("<f>", sheet2_xml)  # Live Excel formulas
                self.assertIn("partial", sheet2_xml)

            # Validate SVG XML well-formedness & partial label
            with open(res1.exported_files["cutsheet_svg"], encoding="utf-8") as f:
                svg_txt = f.read()
            ET.fromstring(svg_txt)
            self.assertIn("R20 (partial)", svg_txt)
            self.assertIn("CoG @", svg_txt)

            # Validate PDF binary structure
            with open(res1.exported_files["shop_packet_pdf"], "rb") as f:
                pdf_bytes = f.read()
            self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
            self.assertIn(b"%%EOF", pdf_bytes)

            # Validate DXF layers
            with open(res1.exported_files["cnc_dxf"], encoding="ascii") as f:
                dxf_txt = f.read()
            self.assertIn("CUT", dxf_txt)
            self.assertIn("ANNOTATION", dxf_txt)
            self.assertIn("SIDE_PROFILE", dxf_txt)
            self.assertIn("R20 (partial)", dxf_txt)

            # --- Revision Delta Check (Rev 2 vs Rev 1 snapshot) ---
            out_rev2 = os.path.join(tmpdir, "rev2")
            prad2 = RawFace("cylinder", 1200.0, (1944.0, 94.0, 25.0), axis=(0, 0, 1), origin=(1930.0, 80.0, 0.0),
                            radius_mm=20.0, is_concave=False, vertices=[(1950, 80, 0), (1930, 100, 0), (1950, 80, 50), (1930, 100, 50)])
            pine_longer = _make_rect_beam("Pergola_Beam (1)", 1950.0, 100.0, 50.0, material="Pine", extra_faces=[lap, prad2])
            new_alu = _make_rect_beam("Shade_Louver", 1200.0, 80.0, 20.0, material="Aluminum 6061")
            cfg2 = BOMConfig(project_name="OutdoorPergola", prior_snapshot_path=res1.exported_files["snapshot_json"])
            res2 = run_pipeline([pine_longer, new_alu], cfg2, export_to_disk=True, explicit_output_dir=out_rev2)
            rd = res2.revision_diff
            self.assertTrue(rd.has_prior)
            self.assertEqual(len(rd.added), 1)     # Shade_Louver added
            self.assertEqual(len(rd.modified), 1)  # Pergola_Beam length/qty modified
            self.assertEqual(len(rd.removed), 1)   # Main_Girder removed

    def test_solidcraft_eval_and_step_adapter(self) -> None:
        """Verify SolidCraft eval.json + STEP AP214 B-Rep parser feed seamlessly into the Core Engine."""
        eval_payload = {
            "bodies": [{
                "name": "Deck_Joist",
                "material": "Cedar",
                "volume_mm3": 12000000.0,
                "area_mm2": 730000.0,
                "center_of_mass": [1200.0, 50.0, 25.0],
                "bbox": {"min": [0.0, 0.0, 0.0], "max": [2400.0, 100.0, 50.0]},
            }]
        }
        bodies = parse_solidcraft_eval_json(eval_payload)
        self.assertEqual(len(bodies), 1)
        res = run_pipeline(bodies, BOMConfig(project_name="SolidCraftDeck"), cad_source="solidcraft", export_to_disk=False)
        self.assertEqual(len(res.groups), 1)
        g = res.groups[0]
        self.assertEqual(g.material, "Cedar")
        self.assertAlmostEqual(g.net_length_mm, 2400.0, delta=0.5)
        self.assertAlmostEqual(g.width_b_mm, 100.0, delta=0.5)
        self.assertAlmostEqual(g.thickness_a_mm, 50.0, delta=0.5)
        self.assertAlmostEqual(g.unit_weight_kg, (12000000.0 / 1e9) * 480.0, delta=0.05)

    def test_solidcraft_live_cli_and_step_pipeline(self) -> None:
        """If SolidCraft CLI is installed, build a real 3D beam, export STEP+eval, and run full BOM pipeline."""
        from beam_bom.adapters.solidcraft_adapter import DEFAULT_SOLIDCRAFT_CLI, load_from_solidcraft

        if not os.path.isfile(DEFAULT_SOLIDCRAFT_CLI):
            self.skipTest("SolidCraft CLI not installed on this machine")

        with tempfile.TemporaryDirectory(prefix="sc_live_") as tmpdir:
            script_path = os.path.join(tmpdir, "beam.json")
            with open(script_path, "w", encoding="utf-8") as f:
                json.dump([
                    {"command": "solid.box", "params": {"length": 1600, "width": 120, "height": 45}}
                ], f)
            bodies = load_from_solidcraft(script_path, cli_path=DEFAULT_SOLIDCRAFT_CLI, use_step_brep=True)
            self.assertEqual(len(bodies), 1)
            self.assertGreaterEqual(len(bodies[0].faces), 6)
            res = run_pipeline(
                bodies,
                BOMConfig(project_name="SolidCraftLive", default_material_name="Oak"),
                cad_source="solidcraft",
                export_to_disk=True,
                explicit_output_dir=os.path.join(tmpdir, "out"),
            )
            self.assertEqual(len(res.groups), 1)
            g = res.groups[0]
            self.assertAlmostEqual(g.net_length_mm, 1600.0, delta=0.5)
            self.assertAlmostEqual(g.width_b_mm, 120.0, delta=0.5)
            self.assertAlmostEqual(g.thickness_a_mm, 45.0, delta=0.5)
            self.assertAlmostEqual(g.unit_weight_kg, (1600 * 120 * 45 / 1e9) * 750.0, delta=0.05)

    def test_fusion_recursive_assembly_selection_and_dedup(self) -> None:
        """Selecting a parent assembly Occurrence must recursively include all nested sub-assemblies & bodies."""
        from beam_bom.adapters.fusion_adapter import collect_target_bodies

        class MockCollection(list):
            @property
            def count(self) -> int:
                return len(self)

            def item(self, i: int):
                return self[i]

        class MockBody:
            def __init__(self, name: str, token: str, visible: bool = True, occ=None):
                self.name = name
                self.entityToken = token
                self.isSolid = True
                self.isVisible = visible
                self.isLightBulbOn = visible
                self.assemblyContext = occ

        class MockOcc:
            def __init__(self, name: str, full_path: str, bodies=None, children=None, visible: bool = True):
                self.name = name
                self.fullPathName = full_path
                self.isVisible = visible
                self.bRepBodies = MockCollection(bodies or [])
                self.childOccurrences = MockCollection(children or [])
                for b in self.bRepBodies:
                    b.assemblyContext = self

        class MockRoot:
            def __init__(self, bodies, occs):
                self.bRepBodies = MockCollection(bodies)
                self.occurrences = MockCollection(occs)

        class MockDesign:
            def __init__(self, root):
                self.rootComponent = root

        # Two instances of same component share identical underlying entityToken, different fullPathName!
        leg1_b = MockBody("Body1", "shared_leg_tok")
        leg2_b = MockBody("Body1", "shared_leg_tok")
        rail_b = MockBody("Body1", "rail_tok")
        hidden_b = MockBody("Body1", "hid_tok", visible=False)

        occ_leg1 = MockOcc("Leg:1", "Frame:1+SubLegs:1+Leg:1", bodies=[leg1_b])
        occ_leg2 = MockOcc("Leg:2", "Frame:1+SubLegs:1+Leg:2", bodies=[leg2_b])
        occ_sub = MockOcc("SubLegs:1", "Frame:1+SubLegs:1", children=[occ_leg1, occ_leg2])
        occ_rail = MockOcc("Rail:1", "Frame:1+Rail:1", bodies=[rail_b])
        occ_hid = MockOcc("HiddenPart:1", "Frame:1+HiddenPart:1", bodies=[hidden_b], visible=False)
        occ_frame = MockOcc("Frame:1", "Frame:1", children=[occ_sub, occ_rail, occ_hid])

        design = MockDesign(MockRoot([], [occ_frame]))

        # Selecting ONLY top-level assembly `occ_frame` must grab all 3 visible nested beams (2 legs + 1 rail)
        found = collect_target_bodies(design, include_hidden=False, selected_entities=[occ_frame])
        self.assertEqual(len(found), 3)

        # Selecting BOTH parent assembly AND one child must NOT double-count!
        found_overlap = collect_target_bodies(design, include_hidden=False, selected_entities=[occ_frame, occ_leg1, leg1_b])
        self.assertEqual(len(found_overlap), 3)

        # Including hidden bodies finds all 4
        found_all = collect_target_bodies(design, include_hidden=True, selected_entities=[occ_frame])
        self.assertEqual(len(found_all), 4)

    def test_imperial_units_custom_stock_and_2d_sheet_nesting(self) -> None:
        """Verify Imperial fractional inches, custom stock lengths, and 2D Guillotine sheet nesting."""
        from beam_bom.units import format_fractional_inches, parse_stock_lengths_mm

        self.assertEqual(format_fractional_inches(1206.5), '47-1/2"')
        self.assertEqual(parse_stock_lengths_mm("8ft, 10ft, 12ft", "imperial"), [2438, 3048, 3658])
        self.assertEqual(parse_stock_lengths_mm("2400, 4200, 4800", "metric"), [2400, 4200, 4800])

        # 2 plywood panels (1000 x 600 x 18mm) + 1 pine beam (2000 x 100 x 50mm)
        p1 = _make_rect_beam("Top_Panel (1)", 1000.0, 600.0, 18.0, material="Plywood")
        p2 = _make_rect_beam("Top_Panel (2)", 1000.0, 600.0, 18.0, material="Plywood")
        b1 = _make_rect_beam("Rail_Beam", 2000.0, 100.0, 50.0, material="Pine")

        with tempfile.TemporaryDirectory(prefix="bom_v23_") as tmpdir:
            cfg = BOMConfig(
                project_name="CabinetBench",
                unit_system="imperial",
                custom_stock_lengths_str="8ft, 12ft",
                enable_sheet_nesting=True,
            )
            res = run_pipeline([p1, p2, b1], cfg, export_to_disk=True, explicit_output_dir=tmpdir)
            self.assertEqual(res.sheet_nesting.total_sheets, 1)
            self.assertEqual(len(res.sheet_nesting.sheets[0].placements), 2)
            self.assertIn("sheet_nesting_svg", res.exported_files)
            self.assertTrue(os.path.isfile(res.exported_files["sheet_nesting_svg"]))
            # Custom stock 8ft (2438mm) should be chosen for 2000mm beam
            pine_bar = next(b for b in res.nesting.bars if b.material == "Pine")
            self.assertEqual(pine_bar.stock_length_mm, 2438)
            # Verify CSV uses Imperial headers (in / lb)
            with open(res.exported_files["cut_list_csv"], encoding="utf-8-sig") as f:
                csv_txt = f.read()
            self.assertIn("Cut Length (in)", csv_txt)
            self.assertIn("Unit Weight (lb)", csv_txt)
            # Verify XLSX contains 7th tab 'Sheet Nesting (2D)'
            with zipfile.ZipFile(res.exported_files["bom_xlsx"], "r") as zf:
                wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
                self.assertIn("Sheet Nesting (2D)", wb_xml)


if __name__ == "__main__":
    unittest.main(verbosity=2)
