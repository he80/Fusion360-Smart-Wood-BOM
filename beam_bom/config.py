"""Configuration, material catalog, and persistent user settings."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional


@dataclass
class MaterialSpec:
    """Physical, pricing, and stock-length specification for a material."""

    name: str
    category: str = "wood"  # "wood", "steel", "aluminum", "composite"
    density_kg_m3: float = 500.0
    pricing_mode: str = "per_m3"  # "per_m3", "per_kg", "per_m"
    unit_price: float = 1800.0
    stock_lengths_mm: List[int] = field(
        default_factory=lambda: [
            2400, 2700, 3000, 3300, 3600, 3900, 4200,
            4500, 4800, 5100, 5400, 5700, 6000,
        ]
    )
    saw_kerf_mm: float = 4.0
    waste_factor: float = 0.05  # 5% additional allowance for cost estimate
    coating_type: str = "Wood Stain / Sealer"
    coating_coverage_m2_per_l: float = 10.0  # m^2 per liter (wood) or 0 for m^2 quoting


DEFAULT_MATERIALS: Dict[str, MaterialSpec] = {
    "Pine": MaterialSpec(
        name="Pine",
        category="wood",
        density_kg_m3=500.0,
        pricing_mode="per_m3",
        unit_price=1800.0,
        stock_lengths_mm=[2400, 2700, 3000, 3300, 3600, 3900, 4200, 4500, 4800, 5100, 5400, 5700, 6000],
        saw_kerf_mm=4.0,
        coating_type="Wood Stain / Sealer",
        coating_coverage_m2_per_l=10.0,
    ),
    "Cedar": MaterialSpec(
        name="Cedar",
        category="wood",
        density_kg_m3=480.0,
        pricing_mode="per_m3",
        unit_price=2600.0,
        stock_lengths_mm=[2400, 2700, 3000, 3300, 3600, 3900, 4200, 4500, 4800, 5400, 6000],
        saw_kerf_mm=4.0,
        coating_type="Exterior Oil / Sealer",
        coating_coverage_m2_per_l=10.0,
    ),
    "Oak": MaterialSpec(
        name="Oak",
        category="wood",
        density_kg_m3=750.0,
        pricing_mode="per_m3",
        unit_price=4800.0,
        stock_lengths_mm=[2400, 2700, 3000, 3300, 3600, 4200, 4800],
        saw_kerf_mm=4.0,
        coating_type="Hardwood Oil / Varnish",
        coating_coverage_m2_per_l=12.0,
    ),
    "Teak / Ipe": MaterialSpec(
        name="Teak / Ipe",
        category="wood",
        density_kg_m3=850.0,
        pricing_mode="per_m3",
        unit_price=6500.0,
        stock_lengths_mm=[2400, 2700, 3000, 3600, 4200, 4800],
        saw_kerf_mm=4.0,
        coating_type="Teak Oil",
        coating_coverage_m2_per_l=11.0,
    ),
    "Plywood": MaterialSpec(
        name="Plywood",
        category="wood",
        density_kg_m3=650.0,
        pricing_mode="per_m3",
        unit_price=2400.0,
        stock_lengths_mm=[2440],
        saw_kerf_mm=3.2,
        coating_type="Lacquer / Paint",
        coating_coverage_m2_per_l=10.0,
    ),
    "Steel": MaterialSpec(
        name="Steel",
        category="steel",
        density_kg_m3=7850.0,
        pricing_mode="per_kg",
        unit_price=7.5,
        stock_lengths_mm=[6000],
        saw_kerf_mm=3.0,
        coating_type="Galvanizing / Powder Coat",
        coating_coverage_m2_per_l=0.0,
    ),
    "Stainless Steel": MaterialSpec(
        name="Stainless Steel",
        category="steel",
        density_kg_m3=8000.0,
        pricing_mode="per_kg",
        unit_price=19.0,
        stock_lengths_mm=[6000],
        saw_kerf_mm=3.0,
        coating_type="Brushed / Passivated",
        coating_coverage_m2_per_l=0.0,
    ),
    "Aluminum": MaterialSpec(
        name="Aluminum",
        category="aluminum",
        density_kg_m3=2700.0,
        pricing_mode="per_kg",
        unit_price=22.0,
        stock_lengths_mm=[6000],
        saw_kerf_mm=3.0,
        coating_type="Anodizing / Powder Coat",
        coating_coverage_m2_per_l=0.0,
    ),
}

# Keyword match table (ordered most-specific first)
_MATERIAL_KEYWORDS = [
    ("stainless", "Stainless Steel"),
    ("304", "Stainless Steel"),
    ("316", "Stainless Steel"),
    ("steel", "Steel"),
    ("iron", "Steel"),
    ("s235", "Steel"),
    ("s355", "Steel"),
    ("a36", "Steel"),
    ("alumin", "Aluminum"),
    ("6061", "Aluminum"),
    ("6063", "Aluminum"),
    ("7075", "Aluminum"),
    ("cedar", "Cedar"),
    ("redwood", "Cedar"),
    ("oak", "Oak"),
    ("walnut", "Oak"),
    ("ash", "Oak"),
    ("maple", "Oak"),
    ("beech", "Oak"),
    ("teak", "Teak / Ipe"),
    ("ipe", "Teak / Ipe"),
    ("mahogany", "Teak / Ipe"),
    ("plywood", "Plywood"),
    ("mdf", "Plywood"),
    ("pine", "Pine"),
    ("spruce", "Pine"),
    ("fir", "Pine"),
    ("wood", "Pine"),
    ("timber", "Pine"),
    ("lumber", "Pine"),
]


@dataclass
class BOMConfig:
    """User-configurable settings for geometry analysis, BOM, nesting, layout, and exports."""

    # Project / output
    project_name: str = "BeamProject"
    output_base_dir: str = ""
    currency: str = "NIS"
    prior_snapshot_path: str = ""

    # Beam classification & dimensions
    filter_beams_only: bool = False
    min_aspect_ratio_width: float = 3.0      # L / b threshold
    min_aspect_ratio_thickness: float = 3.0  # L / a threshold
    use_rough_length: bool = False           # Toggle: False = Net Finish Length, True = Rough Stock Length
    rough_length_allowance_mm: float = 0.0   # Optional extra rough cut allowance
    use_snapping: bool = True
    snap_interval_mm: float = 5.0            # Smart rounding increment for cross-section / rough length
    partial_span_threshold: float = 0.95     # < 95% of beam width b => marked "partial"

    # Saw / nesting settings
    default_saw_kerf_mm: float = 4.0
    end_trim_allowance_mm: float = 0.0
    min_reusable_offcut_mm: float = 300.0
    saw_stop_block_sort: bool = False        # Order beams by identical length & angle for batch saw cuts

    # Workshop & Fusion layout settings
    create_fusion_flat_layout: bool = True
    layout_unique_only: bool = True          # True = one representative per unique beam (with Qty label)
    layout_spacing_mm: float = 120.0         # Vertical gap between stacked beams
    heavy_beam_cog_threshold_kg: float = 25.0
    include_hidden_bodies: bool = False

    # Export toggles
    export_csv: bool = True
    export_xlsx: bool = True
    export_svg: bool = True
    export_pdf: bool = True
    export_po: bool = True
    export_dxf: bool = True
    export_snapshot_json: bool = True

    # Material specs
    default_material_name: str = "Pine"
    materials: Dict[str, MaterialSpec] = field(
        default_factory=lambda: {k: MaterialSpec(**asdict(v)) for k, v in DEFAULT_MATERIALS.items()}
    )

    def resolve_material(self, raw_name: str) -> MaterialSpec:
        """Resolve a CAD material string to a configured MaterialSpec."""
        if raw_name:
            # Exact match (case-insensitive)
            lower = raw_name.strip().lower()
            for key, spec in self.materials.items():
                if key.lower() == lower:
                    return spec
            # Keyword match
            for kw, mapped in _MATERIAL_KEYWORDS:
                if kw in lower and mapped in self.materials:
                    return self.materials[mapped]
        return self.materials.get(self.default_material_name, DEFAULT_MATERIALS["Pine"])

    def get_output_root(self) -> str:
        if self.output_base_dir:
            return self.output_base_dir
        return os.path.join(os.path.expanduser("~"), "Desktop")

    def to_dict(self) -> dict:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "BOMConfig":
        cfg = cls()
        for k, v in data.items():
            if k == "materials" and isinstance(v, dict):
                mats = {}
                for mk, mv in v.items():
                    if isinstance(mv, dict):
                        mats[mk] = MaterialSpec(**mv)
                if mats:
                    cfg.materials = mats
            elif hasattr(cfg, k):
                setattr(cfg, k, v)
        return cfg

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    @classmethod
    def load(cls, path: str) -> "BOMConfig":
        if not path or not os.path.isfile(path):
            return cls()
        try:
            with open(path, "r", encoding="utf-8") as f:
                return cls.from_dict(json.load(f))
        except Exception:
            return cls()


def default_settings_path() -> str:
    """Return a writable path for persisted add-in user preferences."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "smart_wood_bom_settings.json")
