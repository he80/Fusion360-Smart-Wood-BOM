"""Standalone CLI entry point for SolidCraft (.sc, script.json, .step, eval.json) -> Beam BOM & Shop Packet."""

from __future__ import annotations

import argparse
import os
import sys

from beam_bom.adapters.solidcraft_adapter import load_from_solidcraft
from beam_bom.config import BOMConfig
from beam_bom.pipeline import run_pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Smart Beam BOM, Weight/CoG Estimator & Shop-Drawing Generator (SolidCraft / STEP CLI)"
    )
    parser.add_argument("input_file", help="Path to SolidCraft .sc, script.json, .step, or eval.json file")
    parser.add_argument("--project-name", default="", help="Project title used in reports and output folder")
    parser.add_argument("--out-dir", default="", help="Explicit output directory (defaults to timestamped folder)")
    parser.add_argument("--solidcraft-cli", default=None, help="Path to solidcraft-cli.exe")
    parser.add_argument("--material", default="Pine", help="Default material if CAD body has 'Default' material")
    parser.add_argument("--currency", default="NIS", help="Currency label (e.g. NIS, USD, EUR)")
    parser.add_argument("--kerf", type=float, default=4.0, help="Saw kerf in mm (default: 4.0)")
    parser.add_argument("--rough-length", action="store_true", help="Use Rough Stock Length instead of Net Finish Length")
    parser.add_argument("--rough-allowance", type=float, default=0.0, help="Rough cut allowance in mm")
    parser.add_argument("--filter-beams", action="store_true", help="Filter out non-beam parts by aspect ratio")
    parser.add_argument("--aspect-ratio", type=float, default=3.0, help="Min L/b and L/a aspect ratio (default: 3.0)")
    parser.add_argument("--stop-block-sort", action="store_true", help="Order beams for fast batch saw stop-block cutting")
    parser.add_argument("--prior-snapshot", default="", help="Prior project_snapshot.json for revision delta check")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.input_file):
        print(f"Error: input file not found: {args.input_file}", file=sys.stderr)
        return 1

    cfg = BOMConfig(
        project_name=args.project_name or os.path.splitext(os.path.basename(args.input_file))[0],
        currency=args.currency,
        default_material_name=args.material,
        default_saw_kerf_mm=args.kerf,
        use_rough_length=args.rough_length,
        rough_length_allowance_mm=args.rough_allowance,
        filter_beams_only=args.filter_beams,
        min_aspect_ratio_width=args.aspect_ratio,
        min_aspect_ratio_thickness=args.aspect_ratio,
        saw_stop_block_sort=args.stop_block_sort,
        prior_snapshot_path=args.prior_snapshot,
    )
    for spec in cfg.materials.values():
        spec.saw_kerf_mm = args.kerf

    raw_bodies = load_from_solidcraft(args.input_file, cli_path=args.solidcraft_cli)
    if not raw_bodies:
        print("Error: no solid bodies extracted from input.", file=sys.stderr)
        return 2

    result = run_pipeline(
        raw_bodies,
        cfg,
        cad_source="solidcraft",
        export_to_disk=True,
        explicit_output_dir=args.out_dir or None,
    )

    print(f"Project:        {result.project_name}")
    print(f"Beams Analyzed: {result.total_beam_count} total ({result.total_unique_groups} unique groups)")
    print(f"Assembly Wt:    {result.total_assembly_weight_kg:.2f} kg")
    print(f"Coating Area:   {result.total_surface_area_m2:.3f} m2")
    print(f"Stock Bars:     {result.nesting.total_bars} (Waste: {result.nesting.overall_waste_pct:.1f}%)")
    print(f"Purchase Cost:  {result.total_purchase_cost:,.2f} {result.currency}")
    if result.revision_diff.has_prior:
        rd = result.revision_diff
        print(f"Revision Diff:  +{len(rd.added)} Added / ~{len(rd.modified)} Modified / -{len(rd.removed)} Removed")
    print(f"Output Folder:  {result.exported_files.get('output_dir', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
