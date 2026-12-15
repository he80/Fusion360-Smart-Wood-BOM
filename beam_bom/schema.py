"""Unified CAD-agnostic data schema for beams, features, BOM, nesting, and revision diffing."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

Vec3 = Tuple[float, float, float]
Vec2 = Tuple[float, float]


# ---------------------------------------------------------------------------
# 1. Raw CAD-Agnostic Geometry (produced by Fusion or SolidCraft adapters)
# ---------------------------------------------------------------------------

@dataclass
class RawEdge:
    """Single B-Rep edge in world coordinates (all lengths in mm)."""

    curve_type: str  # "line", "arc", "circle", "ellipse", "spline", "other"
    start: Vec3
    end: Vec3
    midpoint: Vec3
    length_mm: float
    radius_mm: Optional[float] = None
    center: Optional[Vec3] = None
    axis: Optional[Vec3] = None
    is_closed: bool = False


@dataclass
class RawFace:
    """Single B-Rep face in world coordinates (all lengths in mm)."""

    surface_type: str  # "plane", "cylinder", "cone", "torus", "sphere", "other"
    area_mm2: float
    centroid: Vec3
    normal: Optional[Vec3] = None      # Outward normal for planes
    axis: Optional[Vec3] = None        # Axis direction for cylinders/cones/tori
    origin: Optional[Vec3] = None      # Point on plane or axis origin
    radius_mm: Optional[float] = None  # Cylinder/sphere/minor radius
    half_angle_deg: Optional[float] = None  # Cone half-angle (countersinks)
    is_concave: bool = False           # True for interior holes / internal fillets
    vertices: List[Vec3] = field(default_factory=list)
    outer_loop_vertices: List[Vec3] = field(default_factory=list)
    inner_loop_count: int = 0


@dataclass
class RawBodyGeometry:
    """CAD-agnostic representation of a single solid body or component body (mm / mm^2 / mm^3)."""

    source_id: str
    name: str
    source_type: str = "Component"  # "Component" or "Body"
    cad_source: str = "fusion"      # "fusion" or "solidcraft"
    material_raw: str = ""
    appearance_name: str = ""
    volume_mm3: float = 0.0
    surface_area_mm2: float = 0.0
    centroid_mm: Vec3 = (0.0, 0.0, 0.0)
    faces: List[RawFace] = field(default_factory=list)
    edges: List[RawEdge] = field(default_factory=list)
    vertices: List[Vec3] = field(default_factory=list)
    bbox_min_mm: Optional[Vec3] = None
    bbox_max_mm: Optional[Vec3] = None
    # Optional principal axes hint from CAD physical properties
    principal_axes: Optional[Tuple[Vec3, Vec3, Vec3]] = None
    # Native reference handle (not serialized; used by Fusion flat layout builder)
    native_ref: Any = field(default=None, repr=False, compare=False)


# ---------------------------------------------------------------------------
# 2. Analyzed Beam Features (in Local Flat Beam Coordinates: X=L, Y=b, Z=a)
# ---------------------------------------------------------------------------

@dataclass
class EndFeature:
    """Angle or radius detected at the Left (x~0) or Right (x~L) end of a beam."""

    end_side: str                  # "Left" or "Right"
    feature_type: str              # "angle" or "radius"
    cut_kind: str                  # "square", "miter", "bevel", "compound", "fillet", "bullnose"
    angle_deg: Optional[float] = None        # In-plane miter angle from square (or 90 for square)
    bevel_deg: Optional[float] = None        # Through-thickness bevel angle (0 if pure miter)
    radius_mm: Optional[float] = None        # Radius in mm (for feature_type == "radius")
    span_y_mm: float = 0.0                   # Width span along flat side b
    span_z_mm: float = 0.0                   # Depth span along thickness a
    beam_width_mm: float = 0.0
    width_coverage_ratio: float = 1.0        # span_y / beam_width_mm
    is_partial: bool = False                 # True when angle/radius does NOT span full width b
    corner_position: str = "full"            # "full", "top", "bottom", "center"
    anchor_x_mm: float = 0.0                 # Local X coordinate where feature appears
    anchor_y_mm: float = 0.0                 # Local Y coordinate where feature appears
    normal_local: Vec3 = (1.0, 0.0, 0.0)     # Outward normal in local coords

    def short_label(self) -> str:
        """Compact label used in drawings and Excel cells (always shows 'partial' when partial)."""
        if self.feature_type == "radius":
            r_str = f"R{self.radius_mm:.1f}".rstrip("0").rstrip(".") if self.radius_mm else "R?"
            if self.is_partial:
                return f"{r_str} (partial)"
            return r_str

        # Angle feature
        if self.cut_kind == "square":
            return "90°"

        parts: List[str] = []
        if self.angle_deg is not None and self.angle_deg > 0.5:
            a_str = f"{self.angle_deg:.1f}".rstrip("0").rstrip(".")
            parts.append(f"{a_str}°")
        if self.bevel_deg is not None and self.bevel_deg > 0.5:
            b_str = f"{self.bevel_deg:.1f}".rstrip("0").rstrip(".")
            if parts:
                parts.append(f"B{b_str}°")
            else:
                parts.append(f"Bevel {b_str}°")
        base = " / ".join(parts) if parts else "90°"
        if self.is_partial:
            return f"{base} (partial)"
        return base

    def detailed_label(self) -> str:
        lbl = self.short_label()
        if self.is_partial and self.corner_position not in ("full", ""):
            return f"{lbl} [{self.corner_position}, {self.span_y_mm:.0f}/{self.beam_width_mm:.0f}mm]"
        return lbl


@dataclass
class HoleFeature:
    """Drilled hole (through, blind, countersunk, or counterbored) on a beam."""

    x_mm: float                 # Distance from Left end (x = 0)
    y_mm: float                 # Distance from Bottom edge (y = 0)
    z_mm: float                 # Distance from Bottom face (z = 0)
    diameter_mm: float
    depth_mm: float
    is_through: bool = True
    has_countersink: bool = False
    has_counterbore: bool = False
    countersink_diameter_mm: Optional[float] = None
    face_side: str = "flat"     # "flat" (axis along Z) or "edge" (axis along Y) or "end" (axis along X)


@dataclass
class CutoutFeature:
    """Internal cutout, lap joint, dado, mortise, or notch along a beam."""

    cutout_type: str            # "Lap Joint", "Dado", "Notch", "Mortise", "Pocket"
    x_start_mm: float
    x_end_mm: float
    y_start_mm: float
    y_end_mm: float
    z_start_mm: float
    z_end_mm: float
    length_mm: float
    width_mm: float
    depth_mm: float
    varies_in_depth: bool = False


@dataclass
class BeamOrientation:
    """Rigid transform mapping World coordinates -> Local Flat Beam frame (X=L, Y=b, Z=a)."""

    origin_world: Vec3          # World point mapping to local (0, 0, 0)
    x_axis_world: Vec3          # Unit vector along Length L (+X horizontal)
    y_axis_world: Vec3          # Unit vector along Width b (+Y flat side)
    z_axis_world: Vec3          # Unit vector along Thickness a (+Z up)
    show_face_flipped: bool = False


@dataclass
class BeamRecord:
    """Complete analyzed record for a single CAD beam instance."""

    source_id: str
    raw_name: str
    clean_name: str
    source_type: str            # "Component" or "Body"
    cad_source: str             # "fusion" or "solidcraft"
    material_raw: str
    material_resolved: str
    material_category: str      # "wood", "steel", "aluminum", ...
    is_beam: bool
    is_hollow: bool
    profile_label: str          # "Solid", "Hollow Tube (RHS/SHS)", "Profile / Notched"

    # Dimensions (mm)
    net_length_mm: float        # Exact OBB length L
    rough_length_mm: float      # Snapped / rough stock length
    cut_length_mm: float        # Active length according to config toggle
    width_b_mm: float           # Widest flat side b (Y)
    thickness_a_mm: float       # Perpendicular thickness a (Z)
    width_b_display_mm: float   # Rounded/snapped display width
    thickness_a_display_mm: float

    # Physical properties (true B-Rep)
    volume_mm3: float
    surface_area_mm2: float
    surface_area_m2: float
    density_kg_m3: float
    unit_weight_kg: float
    cog_local_mm: Vec3          # (cog_x, cog_y, cog_z) from Left-Bottom-Back origin
    show_cog_marker: bool

    # End features & geometry signatures
    left_end_features: List[EndFeature] = field(default_factory=list)
    right_end_features: List[EndFeature] = field(default_factory=list)
    left_end_summary: str = "90°"
    right_end_summary: str = "90°"
    has_partial_end_feature: bool = False
    partial_status: str = "None"  # "None", "Partial", "Full", "Full + Partial"

    # Internal cutouts & holes
    holes: List[HoleFeature] = field(default_factory=list)
    cutouts: List[CutoutFeature] = field(default_factory=list)
    needs_side_profile: bool = False

    # Chirality (LH / RH)
    handedness: str = "SYM"     # "SYM", "LH", "RH"
    chirality_family_key: str = ""
    proper_signature: str = ""
    mirror_signature: str = ""

    # 2D projected outlines in local mm for SVG/PDF/DXF drawing
    flat_outline_2d: List[List[Vec2]] = field(default_factory=list)   # XY contours
    side_outline_2d: List[List[Vec2]] = field(default_factory=list)   # XZ contours
    flat_arcs_2d: List[Dict[str, Any]] = field(default_factory=list)  # Exact arcs for DXF/SVG

    # World->Local transform
    orientation: Optional[BeamOrientation] = None
    native_ref: Any = field(default=None, repr=False, compare=False)


# ---------------------------------------------------------------------------
# 3. Grouped BOM, Nesting, Fasteners, and Revision Diffing
# ---------------------------------------------------------------------------

@dataclass
class BeamGroup:
    """Grouped identical beams (respecting Material, a x b, L, features, and LH/RH chirality)."""

    part_id: str                # e.g., "B01", "B02-LH", "B02-RH"
    part_name: str
    source_type: str
    material: str
    material_category: str
    profile_label: str
    qty: int
    handedness: str             # "SYM", "LH", "RH"
    chirality_pair_id: str = "" # Links LH <-> RH twin if present

    net_length_mm: float = 0.0
    rough_length_mm: float = 0.0
    cut_length_mm: float = 0.0
    width_b_mm: float = 0.0
    thickness_a_mm: float = 0.0

    left_end_summary: str = "90°"
    right_end_summary: str = "90°"
    has_partial_end_feature: bool = False
    partial_status: str = "None"
    end_notes: str = ""
    cutouts_summary: str = "None"
    holes_summary: str = "None"

    unit_volume_m3: float = 0.0
    total_volume_m3: float = 0.0
    unit_weight_kg: float = 0.0
    total_weight_kg: float = 0.0
    cog_x_mm: float = 0.0
    show_cog_marker: bool = False
    unit_surface_area_m2: float = 0.0
    total_surface_area_m2: float = 0.0

    pricing_mode: str = "per_m3"
    unit_price: float = 0.0
    unit_cost: float = 0.0
    total_cost: float = 0.0

    group_key: str = ""
    revision_status: str = "UNCHANGED"  # "ADDED", "MODIFIED", "UNCHANGED"
    revision_notes: str = ""

    representative: Optional[BeamRecord] = None
    members: List[BeamRecord] = field(default_factory=list)


@dataclass
class StockCutSegment:
    """A single cut placed onto a stock bar/board."""

    part_id: str
    part_name: str
    length_mm: float
    left_end: str
    right_end: str
    handedness: str


@dataclass
class StockBarPlan:
    """A single purchasable stock board/bar with its assigned cuts and offcut."""

    bar_index: int
    material: str
    width_b_mm: float
    thickness_a_mm: float
    profile_label: str
    stock_length_mm: int
    kerf_mm: float
    used_length_mm: float
    offcut_length_mm: float
    is_reusable_offcut: bool
    waste_pct: float
    bar_volume_m3: float
    bar_weight_kg: float
    bar_cost: float
    cuts: List[StockCutSegment] = field(default_factory=list)


@dataclass
class StockPurchaseLine:
    """Aggregated supplier purchase-order line item."""

    material: str
    material_category: str
    profile_label: str
    width_b_mm: float
    thickness_a_mm: float
    stock_length_mm: int
    qty_bars: int
    total_linear_m: float
    total_volume_m3: float
    total_weight_kg: float
    unit_bar_cost: float
    total_cost: float


@dataclass
class NestingSummary:
    """Complete 1D linear stock nesting plan across all materials and cross-sections."""

    bars: List[StockBarPlan] = field(default_factory=list)
    purchase_lines: List[StockPurchaseLine] = field(default_factory=list)
    total_bars: int = 0
    total_stock_length_m: float = 0.0
    total_used_length_m: float = 0.0
    total_reusable_offcut_m: float = 0.0
    total_scrap_m: float = 0.0
    overall_waste_pct: float = 0.0
    total_purchase_weight_kg: float = 0.0
    total_purchase_cost: float = 0.0


@dataclass
class FastenerScheduleItem:
    """Estimated hardware/fastener derived from detected through-holes and countersinks."""

    fastener_spec: str          # e.g. "M8 x 70mm Bolt + Washer + Nut" or "Ø5 x 60mm Countersunk Wood Screw"
    hole_diameter_mm: float
    hole_type: str              # "Through-Hole", "Countersunk", "Counterbored", "Blind"
    estimated_length_mm: int
    qty: int
    used_in_parts: List[str] = field(default_factory=list)


@dataclass
class MaterialCoatingSummary:
    """Coating / finish area and total weight rolled up by material."""

    material: str
    category: str
    coating_type: str
    total_parts: int
    total_weight_kg: float
    total_volume_m3: float
    total_surface_area_m2: float
    estimated_coating_liters: float
    net_material_cost: float


@dataclass
class DiffItem:
    """Single beam change detected during revision comparison."""

    status: str                 # "ADDED", "REMOVED", "MODIFIED"
    part_id: str
    part_name: str
    material: str
    summary: str
    field_changes: Dict[str, Tuple[Any, Any]] = field(default_factory=dict)


@dataclass
class RevisionDiffReport:
    """Comparison of current BOM against a prior project snapshot."""

    has_prior: bool = False
    prior_timestamp: str = ""
    prior_project_name: str = ""
    added: List[DiffItem] = field(default_factory=list)
    removed: List[DiffItem] = field(default_factory=list)
    modified: List[DiffItem] = field(default_factory=list)
    unchanged_count: int = 0


@dataclass
class SheetPlacement:
    """One placed panel inside a 2D sheet."""

    part_id: str
    part_name: str
    x_mm: float
    y_mm: float
    length_mm: float
    width_mm: float
    rotated: bool = False


@dataclass
class SheetPlan:
    """One full sheet of plywood/MDF with its 2D guillotine placements."""

    sheet_index: int
    material: str
    thickness_a_mm: float
    sheet_length_mm: float
    sheet_width_mm: float
    used_area_m2: float
    waste_pct: float
    placements: List[SheetPlacement] = field(default_factory=list)


@dataclass
class SheetNestingSummary:
    """Summary of 2D sheet goods nesting across all panel thicknesses."""

    sheets: List[SheetPlan] = field(default_factory=list)
    total_sheets: int = 0
    sheet_length_mm: float = 2440.0
    sheet_width_mm: float = 1220.0
    overall_waste_pct: float = 0.0


@dataclass
class ProjectBOMResult:
    """Top-level pipeline output passed to all exporters and layout builders."""

    project_name: str
    timestamp_iso: str
    cad_source: str
    currency: str
    unit_system: str = "metric"
    beams: List[BeamRecord] = field(default_factory=list)
    skipped_non_beams: List[BeamRecord] = field(default_factory=list)
    groups: List[BeamGroup] = field(default_factory=list)
    nesting: NestingSummary = field(default_factory=NestingSummary)
    sheet_nesting: SheetNestingSummary = field(default_factory=SheetNestingSummary)
    fasteners: List[FastenerScheduleItem] = field(default_factory=list)
    material_summaries: List[MaterialCoatingSummary] = field(default_factory=list)
    revision_diff: RevisionDiffReport = field(default_factory=RevisionDiffReport)
    total_beam_count: int = 0
    total_unique_groups: int = 0
    total_assembly_weight_kg: float = 0.0
    total_surface_area_m2: float = 0.0
    total_net_cost: float = 0.0
    total_purchase_cost: float = 0.0
    exported_files: Dict[str, str] = field(default_factory=dict)

    def to_snapshot_dict(self) -> Dict[str, Any]:
        """Serialize compact, deterministic JSON snapshot for revision diffing."""
        group_snaps = []
        for g in self.groups:
            group_snaps.append({
                "part_id": g.part_id,
                "part_name": g.part_name,
                "group_key": g.group_key,
                "material": g.material,
                "profile_label": g.profile_label,
                "qty": g.qty,
                "handedness": g.handedness,
                "net_length_mm": round(g.net_length_mm, 2),
                "cut_length_mm": round(g.cut_length_mm, 2),
                "width_b_mm": round(g.width_b_mm, 2),
                "thickness_a_mm": round(g.thickness_a_mm, 2),
                "left_end_summary": g.left_end_summary,
                "right_end_summary": g.right_end_summary,
                "partial_status": g.partial_status,
                "cutouts_summary": g.cutouts_summary,
                "holes_summary": g.holes_summary,
                "unit_weight_kg": round(g.unit_weight_kg, 3),
                "total_weight_kg": round(g.total_weight_kg, 3),
                "cog_x_mm": round(g.cog_x_mm, 1),
                "total_surface_area_m2": round(g.total_surface_area_m2, 4),
            })
        return {
            "schema_version": "2.3",
            "project_name": self.project_name,
            "timestamp_iso": self.timestamp_iso,
            "cad_source": self.cad_source,
            "total_beam_count": self.total_beam_count,
            "total_unique_groups": self.total_unique_groups,
            "total_assembly_weight_kg": round(self.total_assembly_weight_kg, 3),
            "total_surface_area_m2": round(self.total_surface_area_m2, 4),
            "total_net_cost": round(self.total_net_cost, 2),
            "total_purchase_cost": round(self.total_purchase_cost, 2),
            "groups": group_snaps,
        }
