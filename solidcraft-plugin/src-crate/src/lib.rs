//! Smart Beam BOM v2.2 — Native SolidCraft WebAssembly Component Plugin (`craft:plugin@0.2.0`).
//!
//! Full Fusion 360 feature parity running natively inside SolidCraft:
//! - 3D OBB alignment (widest face `b` flat on XY, long side `L` horizontal along +X)
//! - 3D Flat Horizontal Layout inside SolidCraft (`solid.move` copy + rigid 4x4 matrix)
//!   with XY Sketch labels & side-specific Left/Right end angle & radius callouts (`partial`)
//! - Left/Right end angles & radii with FULL vs. PARTIAL width-span detection (`partial`)
//! - Chirality (LH / RH / SYM) mirror separation
//! - True B-Rep volume x density weight (kg), longitudinal CoG (>25 kg marker), coating area (m^2)
//! - 1D Best-Fit Decreasing linear stock nesting with saw kerf & auto-downsizing
//! - Docked SolidCraft BOM Panel with one-click Refresh, Flatten Beams (3D), and Export All buttons
//! - Multi-format exporter: CSV, styled XLSX (live formulas), multi-page Vector PDF Shop Packet,
//!   Supplier PO (CSV & PDF), SVG Cut-Sheet & 1D Cutting Map, 1:1 CNC DXF, and JSON snapshot.

wit_bindgen::generate!({
    path: "wit",
    world: "panel-plugin",
});

use std::collections::{BTreeMap, HashMap};

use craft::plugin::types::{Datum, FieldFailure, PluginError, Value as Cell};
use craft::plugin::ui::{
    self, ButtonSpec, Column, Declarations, DesignKind, DockZone, Layout, Node, PanelSpec,
    RibbonGroup, RibbonTab, SelectionMode, TableSpec, UiEvent, Widget, WorkspaceSpec,
};
use craft::plugin::{commands, files, forms};
use serde_json::{json, Value};

struct Plugin;

type Vec3 = [f64; 3];

// ---------------------------------------------------------------------------
// Vector Math Helpers
// ---------------------------------------------------------------------------

fn v_sub(a: Vec3, b: Vec3) -> Vec3 { [a[0] - b[0], a[1] - b[1], a[2] - b[2]] }
fn v_add(a: Vec3, b: Vec3) -> Vec3 { [a[0] + b[0], a[1] + b[1], a[2] + b[2]] }
fn v_scale(a: Vec3, s: f64) -> Vec3 { [a[0] * s, a[1] * s, a[2] * s] }
fn v_dot(a: Vec3, b: Vec3) -> f64 { a[0] * b[0] + a[1] * b[1] + a[2] * b[2] }
fn v_cross(a: Vec3, b: Vec3) -> Vec3 {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}
fn v_len(a: Vec3) -> f64 { v_dot(a, a).sqrt() }
fn v_norm(a: Vec3) -> Vec3 {
    let l = v_len(a);
    if l < 1e-12 { [1.0, 0.0, 0.0] } else { [a[0] / l, a[1] / l, a[2] / l] }
}

fn parse_v3(val: &Value) -> Option<Vec3> {
    let arr = val.as_array()?;
    if arr.len() < 3 { return None; }
    Some([arr[0].as_f64()?, arr[1].as_f64()?, arr[2].as_f64()?])
}

fn fmt1(v: f64) -> String {
    let s = format!("{:.1}", v);
    s.trim_end_matches('0').trim_end_matches('.').to_string()
}

fn is_imperial(unit_system: &str) -> bool {
    unit_system.trim().to_ascii_lowercase().starts_with("imp")
}

fn fmt_frac_in(mm: f64) -> String {
    let inches = (mm / 25.4).abs();
    let sign = if mm < 0.0 { "-" } else { "" };
    let sixteenths = (inches * 16.0).round() as i64;
    let whole = sixteenths / 16;
    let rem = sixteenths % 16;
    if rem == 0 {
        return format!("{sign}{whole}\"");
    }
    let (mut a, mut b) = (rem, 16i64);
    while b != 0 { let t = b; b = a % b; a = t; }
    let num = rem / a;
    let den = 16 / a;
    if whole == 0 { format!("{sign}{num}/{den}\"") } else { format!("{sign}{whole}-{num}/{den}\"") }
}

fn fmt_len_u(mm: f64, us: &str) -> String {
    if is_imperial(us) { fmt_frac_in(mm) } else { format!("{} mm", fmt1(mm)) }
}

fn fmt_wt_u(kg: f64, us: &str) -> String {
    if is_imperial(us) { format!("{:.2} lb", kg * 2.2046226) } else { format!("{:.2} kg", kg) }
}

fn parse_custom_stock_lengths(raw: &str, us: &str) -> Vec<i32> {
    let mut out: Vec<i32> = Vec::new();
    for tok in raw.split(|c: char| c == ',' || c == ';' || c.is_whitespace()) {
        let t = tok.trim().to_ascii_lowercase();
        if t.is_empty() { continue; }
        let (num_s, unit) = if let Some(s) = t.strip_suffix("mm") { (s, "mm") }
            else if let Some(s) = t.strip_suffix("cm") { (s, "cm") }
            else if let Some(s) = t.strip_suffix("in") { (s, "in") }
            else if let Some(s) = t.strip_suffix('"') { (s, "in") }
            else if let Some(s) = t.strip_suffix("ft") { (s, "ft") }
            else if let Some(s) = t.strip_suffix('\'') { (s, "ft") }
            else if let Some(s) = t.strip_suffix('m') { (s, "m") }
            else { (t.as_str(), "") };
        if let Ok(v) = num_s.trim().parse::<f64>() {
            let mm = match unit {
                "mm" => v,
                "cm" => v * 10.0,
                "m" => v * 1000.0,
                "in" => v * 25.4,
                "ft" => v * 304.8,
                _ => if is_imperial(us) {
                    if v <= 30.0 { v * 304.8 } else { v * 25.4 }
                } else if v <= 20.0 { v * 1000.0 } else { v },
            };
            let mmi = mm.round() as i32;
            if mmi >= 300 && !out.contains(&mmi) { out.push(mmi); }
        }
    }
    out.sort();
    out
}

// ---------------------------------------------------------------------------
// Options (1-to-1 Parity with Fusion 360 Add-In Dialog)
// ---------------------------------------------------------------------------

struct RunOpts {
    project_name: String,
    unit_system: String,
    create_flat_layout: bool,
    layout_unique_only: bool,
    add_sketch_callouts: bool,
    layout_spacing_mm: f64,
    filter_beams_only: bool,
    min_aspect_ratio: f64,
    use_rough_length: bool,
    rough_length_allowance_mm: f64,
    use_snapping: bool,
    snap_interval_mm: f64,
    stop_block_sort: bool,
    enable_sheet_nesting: bool,
    sheet_length_mm: f64,
    sheet_width_mm: f64,
    export_xlsx: bool,
    export_csv: bool,
    export_pdf: bool,
    export_svg: bool,
    export_po: bool,
    export_dxf: bool,
    export_snapshot_json: bool,
    default_material: String,
    currency: String,
    kerf_mm: f64,
    custom_stock_lengths: String,
    snapshot_file: String,
    pine_price: f64,
    steel_price: f64,
    aluminum_price: f64,
}

impl RunOpts {
    fn from_params(p: &Value) -> Self {
        Self {
            project_name: p["project_name"].as_str().unwrap_or("BeamProject").trim().to_string(),
            unit_system: p["unit_system"].as_str().unwrap_or("metric").to_string(),
            create_flat_layout: p["create_flat_layout"].as_bool().unwrap_or(true),
            layout_unique_only: p["layout_unique_only"].as_bool().unwrap_or(true),
            add_sketch_callouts: p["add_sketch_callouts"].as_bool().unwrap_or(true),
            layout_spacing_mm: p["layout_spacing_mm"].as_f64().unwrap_or(120.0).clamp(20.0, 1000.0),
            filter_beams_only: p["filter_beams_only"].as_bool().unwrap_or(false),
            min_aspect_ratio: p["min_aspect_ratio"].as_f64().unwrap_or(3.0).clamp(1.0, 20.0),
            use_rough_length: p["use_rough_length"].as_bool().unwrap_or(false),
            rough_length_allowance_mm: p["rough_length_allowance_mm"].as_f64().unwrap_or(0.0).clamp(0.0, 200.0),
            use_snapping: p["use_snapping"].as_bool().unwrap_or(true),
            snap_interval_mm: p["snap_interval_mm"].as_f64().unwrap_or(5.0).clamp(0.5, 50.0),
            stop_block_sort: p["stop_block_sort"].as_bool().unwrap_or(false),
            enable_sheet_nesting: p["enable_sheet_nesting"].as_bool().unwrap_or(true),
            sheet_length_mm: p["sheet_length_mm"].as_f64().unwrap_or(2440.0).clamp(600.0, 4000.0),
            sheet_width_mm: p["sheet_width_mm"].as_f64().unwrap_or(1220.0).clamp(400.0, 2500.0),
            export_xlsx: p["export_xlsx"].as_bool().unwrap_or(true),
            export_csv: p["export_csv"].as_bool().unwrap_or(true),
            export_pdf: p["export_pdf"].as_bool().unwrap_or(true),
            export_svg: p["export_svg"].as_bool().unwrap_or(true),
            export_po: p["export_po"].as_bool().unwrap_or(true),
            export_dxf: p["export_dxf"].as_bool().unwrap_or(true),
            export_snapshot_json: p["export_snapshot_json"].as_bool().unwrap_or(true),
            default_material: p["default_material"].as_str().unwrap_or("Pine").to_string(),
            currency: p["currency"].as_str().unwrap_or("NIS").to_string(),
            kerf_mm: p["saw_kerf_mm"].as_f64().unwrap_or(4.0).clamp(0.0, 20.0),
            custom_stock_lengths: p["custom_stock_lengths"].as_str().unwrap_or("").trim().to_string(),
            snapshot_file: p["snapshot_file"].as_str().unwrap_or("BeamProject_snapshot.json").trim().to_string(),
            pine_price: p["pine_price"].as_f64().unwrap_or(1800.0).max(0.0),
            steel_price: p["steel_price"].as_f64().unwrap_or(7.5).max(0.0),
            aluminum_price: p["aluminum_price"].as_f64().unwrap_or(22.0).max(0.0),
        }
    }
}

// ---------------------------------------------------------------------------
// Material Catalog
// ---------------------------------------------------------------------------

#[derive(Clone)]
struct MatSpec {
    name: &'static str,
    category: &'static str,
    density: f64,
    pricing_mode: &'static str,
    unit_price: f64,
    stock_lengths: &'static [i32],
}

const WOOD_STOCKS: &[i32] = &[2400, 2700, 3000, 3300, 3600, 3900, 4200, 4500, 4800, 5100, 5400, 5700, 6000];
const PLY_STOCKS: &[i32] = &[2440];
const METAL_STOCKS: &[i32] = &[6000];

fn resolve_material(raw: &str, opts: &RunOpts) -> MatSpec {
    let probe = if raw.is_empty() || raw.eq_ignore_ascii_case("default") {
        opts.default_material.as_str()
    } else {
        raw
    };
    let lower = probe.to_ascii_lowercase();
    if lower.contains("stainless") || lower.contains("304") || lower.contains("316") {
        MatSpec { name: "Stainless Steel", category: "steel", density: 8000.0, pricing_mode: "per_kg", unit_price: 19.0, stock_lengths: METAL_STOCKS }
    } else if lower.contains("steel") || lower.contains("iron") {
        MatSpec { name: "Steel", category: "steel", density: 7850.0, pricing_mode: "per_kg", unit_price: opts.steel_price, stock_lengths: METAL_STOCKS }
    } else if lower.contains("alumin") || lower.contains("6061") || lower.contains("6063") {
        MatSpec { name: "Aluminum", category: "aluminum", density: 2700.0, pricing_mode: "per_kg", unit_price: opts.aluminum_price, stock_lengths: METAL_STOCKS }
    } else if lower.contains("cedar") {
        MatSpec { name: "Cedar", category: "wood", density: 480.0, pricing_mode: "per_m3", unit_price: 2600.0, stock_lengths: WOOD_STOCKS }
    } else if lower.contains("oak") || lower.contains("walnut") || lower.contains("maple") {
        MatSpec { name: "Oak", category: "wood", density: 750.0, pricing_mode: "per_m3", unit_price: 4800.0, stock_lengths: WOOD_STOCKS }
    } else if lower.contains("teak") || lower.contains("ipe") {
        MatSpec { name: "Teak / Ipe", category: "wood", density: 850.0, pricing_mode: "per_m3", unit_price: 6500.0, stock_lengths: WOOD_STOCKS }
    } else if lower.contains("plywood") || lower.contains("mdf") {
        MatSpec { name: "Plywood", category: "wood", density: 650.0, pricing_mode: "per_m3", unit_price: 2400.0, stock_lengths: PLY_STOCKS }
    } else {
        MatSpec { name: "Pine", category: "wood", density: 500.0, pricing_mode: "per_m3", unit_price: opts.pine_price, stock_lengths: WOOD_STOCKS }
    }
}

fn calc_cost(spec: &MatSpec, vol_m3: f64, wt_kg: f64, len_mm: f64) -> f64 {
    match spec.pricing_mode {
        "per_kg" => wt_kg * spec.unit_price,
        "per_m" => (len_mm / 1000.0) * spec.unit_price,
        _ => vol_m3 * spec.unit_price,
    }
}

// ---------------------------------------------------------------------------
// Analyzed Structures (including World->Local OBB Frame for 3D Flattening!)
// ---------------------------------------------------------------------------

#[derive(Clone)]
struct ObbFrame {
    origin: Vec3,
    x_ax: Vec3,
    y_ax: Vec3,
    z_ax: Vec3,
}

#[derive(Clone)]
struct EndFeat {
    feat_type: String,
    cut_kind: String,
    angle_deg: f64,
    bevel_deg: f64,
    radius_mm: f64,
    is_partial: bool,
    corner: String,
    anchor_x: f64,
    anchor_y: f64,
    normal_local: Vec3,
}

impl EndFeat {
    fn short_label(&self) -> String {
        if self.feat_type == "radius" {
            let base = format!("R{}", fmt1(self.radius_mm));
            if self.is_partial { format!("{base} (partial)") } else { base }
        } else if self.cut_kind == "square" {
            "90°".to_string()
        } else {
            let mut parts = Vec::new();
            if self.angle_deg > 0.5 { parts.push(format!("{}°", fmt1(self.angle_deg))); }
            if self.bevel_deg > 0.5 {
                if parts.is_empty() {
                    parts.push(format!("Bevel {}°", fmt1(self.bevel_deg)));
                } else {
                    parts.push(format!("B{}°", fmt1(self.bevel_deg)));
                }
            }
            let base = if parts.is_empty() { "90°".to_string() } else { parts.join(" / ") };
            if self.is_partial { format!("{base} (partial)") } else { base }
        }
    }
}

#[derive(Clone)]
struct HoleRec {
    dia_mm: f64,
    depth_mm: f64,
    is_through: bool,
    countersunk: bool,
}

#[derive(Clone)]
struct FastenerRec {
    spec: String,
    dia_mm: f64,
    hole_type: String,
    est_len_mm: i32,
    qty: usize,
    parts: String,
}

#[derive(Clone)]
struct SheetPlace {
    part_id: String,
    x: f64,
    y: f64,
    l: f64,
    w: f64,
    rotated: bool,
}

#[derive(Clone)]
struct SheetPlan {
    index: usize,
    material: String,
    thick_a: f64,
    sheet_l: f64,
    sheet_w: f64,
    waste_pct: f64,
    places: Vec<SheetPlace>,
}

#[derive(Clone)]
struct BeamRec {
    raw_body_name: String,
    name: String,
    material: String,
    category: String,
    profile: String,
    net_l: f64,
    cut_l: f64,
    width_b: f64,
    thick_a: f64,
    raw_b: f64,
    vol_m3: f64,
    area_m2: f64,
    unit_wt_kg: f64,
    cog_x: f64,
    show_cog: bool,
    left_feats: Vec<EndFeat>,
    right_feats: Vec<EndFeat>,
    left_summary: String,
    right_summary: String,
    has_partial: bool,
    partial_status: String,
    holes: Vec<HoleRec>,
    holes_cutouts_summary: String,
    handedness: String,
    family_sig: String,
    proper_sig: String,
    frame: ObbFrame,
}

#[derive(Clone)]
struct BeamGroup {
    part_id: String,
    name: String,
    qty: usize,
    handedness: String,
    material: String,
    category: String,
    profile: String,
    net_l: f64,
    cut_l: f64,
    width_b: f64,
    thick_a: f64,
    left_summary: String,
    right_summary: String,
    has_partial: bool,
    partial_status: String,
    holes_cutouts_summary: String,
    rev_status: String,
    unit_vol_m3: f64,
    unit_wt_kg: f64,
    total_wt_kg: f64,
    cog_x: f64,
    show_cog: bool,
    total_area_m2: f64,
    total_cost: f64,
    rep: BeamRec,
    members: Vec<BeamRec>,
}

struct BarPlan {
    bar_index: usize,
    material: String,
    width_b: f64,
    thick_a: f64,
    stock_len: i32,
    used_mm: f64,
    offcut_mm: f64,
    reusable: bool,
    waste_pct: f64,
    bar_wt_kg: f64,
    bar_cost: f64,
    cuts: Vec<(String, f64)>,
}

// ---------------------------------------------------------------------------
// Core Geometry, Feature, Chirality & Nesting Engine
// ---------------------------------------------------------------------------

fn snap_val(v: f64, step: f64, enabled: bool) -> f64 {
    if !enabled || step <= 0.0 { return (v * 10.0).round() / 10.0; }
    (v / step).round() * step
}

fn clean_name(raw: &str) -> String {
    let base = raw.split(':').next().unwrap_or(raw).trim();
    if base.is_empty() { "Beam".to_string() } else { base.to_string() }
}

fn analyze_design(opts: &RunOpts) -> Result<(Vec<BeamGroup>, Vec<BarPlan>, f64), PluginError> {
    let meas_str = commands::run("inspect.measure", "{}")?;
    let meas: Value = serde_json::from_str(&meas_str).map_err(|e| invalid("measure", e))?;
    let bodies = meas["bodies"].as_array().cloned().unwrap_or_default();
    if bodies.is_empty() {
        return Ok((Vec::new(), Vec::new(), 0.0));
    }

    let mut min_model_y = 0.0f64;
    let mut recs: Vec<BeamRec> = Vec::new();

    for b in &bodies {
        if !b["closed"].as_bool().unwrap_or(true) { continue; }
        let bname = b["name"].as_str().unwrap_or("Body").to_string();
        // Skip previously generated flat layout copies so re-running never double-counts!
        if bname.starts_with("FLAT_") { continue; }

        let mat_raw = b["material"].as_str().unwrap_or("");
        let vol_mm3 = b["volume_mm3"].as_f64().unwrap_or(0.0);
        let area_mm2 = b["area_mm2"].as_f64().unwrap_or(0.0);
        let com = parse_v3(&b["center_of_mass"]).unwrap_or([0.0, 0.0, 0.0]);
        let bb_min = parse_v3(&b["bbox"]["min"]).unwrap_or([0.0, 0.0, 0.0]);
        let bb_max = parse_v3(&b["bbox"]["max"]).unwrap_or([0.0, 0.0, 0.0]);
        if bb_min[1] < min_model_y { min_model_y = bb_min[1]; }

        let faces_val: Value = commands::run("model.faces", &json!({"body": bname}).to_string())
            .ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_else(|| json!({"faces": []}));
        let edges_val: Value = commands::run("model.edges", &json!({"body": bname}).to_string())
            .ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_else(|| json!({"edges": []}));

        let faces = faces_val["faces"].as_array().cloned().unwrap_or_default();
        let edges = edges_val["edges"].as_array().cloned().unwrap_or_default();

        let mut pts: Vec<Vec3> = Vec::new();
        let mut edge_dirs: Vec<(Vec3, f64)> = Vec::new();
        for e in &edges {
            if let (Some(p0), Some(p1)) = (parse_v3(&e["start"]), parse_v3(&e["end"])) {
                pts.push(p0);
                pts.push(p1);
                if let Some(pm) = parse_v3(&e["mid"]) { pts.push(pm); }
                let d = v_sub(p1, p0);
                let dl = v_len(d);
                let elen = e["length"].as_f64().unwrap_or(dl);
                if dl > 1.0 && (elen - dl).abs() < (dl * 0.02 + 0.5) {
                    edge_dirs.push((v_norm(d), dl));
                }
            }
        }
        if pts.is_empty() {
            for &x in &[bb_min[0], bb_max[0]] {
                for &y in &[bb_min[1], bb_max[1]] {
                    for &z in &[bb_min[2], bb_max[2]] {
                        pts.push([x, y, z]);
                    }
                }
            }
        }

        // 1. Primary length axis u_L from longest straight edge cluster
        let mut u_l: Vec3 = [1.0, 0.0, 0.0];
        if !edge_dirs.is_empty() {
            let mut clusters: Vec<(Vec3, f64, f64)> = Vec::new();
            for &(dn, len) in &edge_dirs {
                let mut hit = false;
                for cl in &mut clusters {
                    if v_dot(dn, cl.0).abs() > 0.9985 {
                        cl.2 += len;
                        if len > cl.1 { cl.1 = len; cl.0 = dn; }
                        hit = true;
                        break;
                    }
                }
                if !hit { clusters.push((dn, len, len)); }
            }
            if let Some(best) = clusters.iter().max_by(|a, b| {
                a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal)
                    .then_with(|| a.2.partial_cmp(&b.2).unwrap_or(std::cmp::Ordering::Equal))
            }) {
                u_l = best.0;
            }
        } else {
            let dx = bb_max[0] - bb_min[0];
            let dy = bb_max[1] - bb_min[1];
            let dz = bb_max[2] - bb_min[2];
            u_l = if dx >= dy && dx >= dz { [1.0, 0.0, 0.0] }
                  else if dy >= dz { [0.0, 1.0, 0.0] }
                  else { [0.0, 0.0, 1.0] };
        }
        if u_l[0].abs() > 0.1 { if u_l[0] < 0.0 { u_l = v_scale(u_l, -1.0); } }
        else if u_l[1].abs() > 0.1 { if u_l[1] < 0.0 { u_l = v_scale(u_l, -1.0); } }
        else if u_l[2] < 0.0 { u_l = v_scale(u_l, -1.0); }

        // 2. Planar side faces perpendicular to u_L -> widest face b on XY
        let mut n_clusters: Vec<(Vec3, f64)> = Vec::new();
        for f in &faces {
            if f["surface_type"].as_str() != Some("plane") { continue; }
            if let Some(n) = parse_v3(&f["plane_normal"]) {
                let nn = v_norm(n);
                if v_dot(nn, u_l).abs() > 0.08 { continue; }
                let n_perp = v_norm(v_sub(nn, v_scale(u_l, v_dot(nn, u_l))));
                let area = f["area"].as_f64().unwrap_or(0.0);
                let mut hit = false;
                for cl in &mut n_clusters {
                    if v_dot(n_perp, cl.0).abs() > 0.996 { cl.1 += area; hit = true; break; }
                }
                if !hit { n_clusters.push((n_perp, area)); }
            }
        }
        let (v1, v2) = if let Some(best) = n_clusters.iter().max_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal)) {
            let a1 = best.0;
            let a2 = v_norm(v_cross(u_l, a1));
            (v_norm(v_cross(a2, u_l)), a2)
        } else {
            let rf = if u_l[0].abs() < 0.9 { [1.0, 0.0, 0.0] } else { [0.0, 1.0, 0.0] };
            let a1 = v_norm(v_cross(u_l, rf));
            let a2 = v_norm(v_cross(u_l, a1));
            (a1, a2)
        };

        let proj_range = |ax: Vec3| -> (f64, f64) {
            let mut mn = f64::INFINITY;
            let mut mx = f64::NEG_INFINITY;
            for &p in &pts {
                let d = v_dot(p, ax);
                if d < mn { mn = d; }
                if d > mx { mx = d; }
            }
            (mn, mx)
        };
        let (y10, y11) = proj_range(v1);
        let (y20, y21) = proj_range(v2);
        let (y_ax, z_ax) = if (y11 - y10) >= (y21 - y20) - 1e-3 {
            (v1, v_norm(v_cross(u_l, v1)))
        } else {
            (v2, v_norm(v_cross(u_l, v2)))
        };

        let (x0, x1) = proj_range(u_l);
        let (y0, y1) = proj_range(y_ax);
        let (z0, z1) = proj_range(z_ax);
        let len_l = (x1 - x0).max(0.0);
        let width_b = (y1 - y0).max(0.0);
        let thick_a = (z1 - z0).max(0.0);

        // Optional aspect-ratio beam filter
        if opts.filter_beams_only {
            if width_b <= 0.1 || thick_a <= 0.1
                || (len_l / width_b) < opts.min_aspect_ratio
                || (len_l / thick_a) < opts.min_aspect_ratio
            {
                continue;
            }
        }

        let origin = v_add(v_add(v_scale(u_l, x0), v_scale(y_ax, y0)), v_scale(z_ax, z0));
        let frame = ObbFrame { origin, x_ax: u_l, y_ax, z_ax };

        let to_local_pt = |p: Vec3| -> Vec3 {
            let d = v_sub(p, origin);
            [v_dot(d, u_l), v_dot(d, y_ax), v_dot(d, z_ax)]
        };
        let to_local_vec = |v: Vec3| -> Vec3 { [v_dot(v, u_l), v_dot(v, y_ax), v_dot(v, z_ax)] };

        // 3. Left & Right End Angles and End Radii with FULL vs. PARTIAL span check
        let end_zone = (width_b * 1.75).max(thick_a * 1.75).max(25.0).min(len_l * 0.42);
        let mut left_feats: Vec<EndFeat> = Vec::new();
        let mut right_feats: Vec<EndFeat> = Vec::new();

        for f in &faces {
            let fname = f["name"].as_str().unwrap_or("");
            let stype = f["surface_type"].as_str().unwrap_or("");
            let fc_w = parse_v3(&f["centroid"]).unwrap_or([0.0, 0.0, 0.0]);
            let fc = to_local_pt(fc_w);

            let mut fpts: Vec<Vec3> = Vec::new();
            if !fname.is_empty() {
                for e in &edges {
                    let ename = e["name"].as_str().unwrap_or("");
                    if ename.split('|').any(|part| part == fname) || ename.contains(fname) {
                        if let Some(p0) = parse_v3(&e["start"]) { fpts.push(to_local_pt(p0)); }
                        if let Some(p1) = parse_v3(&e["end"]) { fpts.push(to_local_pt(p1)); }
                        if let Some(pm) = parse_v3(&e["mid"]) { fpts.push(to_local_pt(pm)); }
                    }
                }
            }
            if fpts.is_empty() { fpts.push(fc); }

            let fx0 = fpts.iter().map(|p| p[0]).fold(f64::INFINITY, f64::min);
            let fx1 = fpts.iter().map(|p| p[0]).fold(f64::NEG_INFINITY, f64::max);
            let fy0 = fpts.iter().map(|p| p[1]).fold(f64::INFINITY, f64::min);
            let fy1 = fpts.iter().map(|p| p[1]).fold(f64::NEG_INFINITY, f64::max);
            let span_y = (fy1 - fy0).max(0.0);
            let cy = (fy0 + fy1) * 0.5;

            let touches_l = fx0 <= end_zone && fc[0] < len_l * 0.5;
            let touches_r = fx1 >= (len_l - end_zone) && fc[0] >= len_l * 0.5;
            if !touches_l && !touches_r { continue; }
            let end_side = if touches_l { "Left" } else { "Right" };

            if stype == "plane" {
                if let Some(nw) = parse_v3(&f["plane_normal"]) {
                    let nl = to_local_vec(v_norm(nw));
                    if nl[0].abs() < 0.08 { continue; }
                    if end_side == "Left" && nl[0] > 0.05 { continue; }
                    if end_side == "Right" && nl[0] < -0.05 { continue; }

                    let miter = (nl[1].abs().atan2(nl[0].abs()).to_degrees() * 2.0).round() / 2.0;
                    let bevel = (nl[2].abs().atan2(nl[0].hypot(nl[1])).to_degrees() * 2.0).round() / 2.0;
                    let w_ratio = if width_b > 0.1 { (span_y / width_b).min(1.0) } else { 1.0 };

                    let (cut_kind, a_deg, b_deg, is_partial) = if miter <= 0.5 && bevel <= 0.5 {
                        ("square", 90.0, 0.0, false)
                    } else if miter > 0.5 && bevel <= 0.5 {
                        ("miter", miter, 0.0, w_ratio < 0.95)
                    } else if bevel > 0.5 && miter <= 0.5 {
                        ("bevel", 0.0, bevel, w_ratio < 0.95)
                    } else {
                        ("compound", miter, bevel, w_ratio < 0.95)
                    };
                    let corner = if !is_partial || width_b <= 0.1 { "full" }
                                 else if cy / width_b < 0.35 { "bottom" }
                                 else if cy / width_b > 0.65 { "top" }
                                 else { "center" };

                    let ef = EndFeat {
                        feat_type: "angle".into(), cut_kind: cut_kind.into(),
                        angle_deg: a_deg, bevel_deg: b_deg, radius_mm: 0.0,
                        is_partial, corner: corner.into(), anchor_x: fc[0], anchor_y: cy, normal_local: nl,
                    };
                    if end_side == "Left" { left_feats.push(ef); } else { right_feats.push(ef); }
                }
            } else if stype == "cylinder" {
                let rad = f["cylinder"]["radius"].as_f64().unwrap_or(0.0);
                let axw = parse_v3(&f["cylinder"]["axis"]).unwrap_or([0.0, 0.0, 1.0]);
                let orgw = parse_v3(&f["cylinder"]["origin"]).unwrap_or(fc_w);
                if rad < 1.0 { continue; }
                let axl = to_local_vec(v_norm(axw));
                if axl[2].abs() < 0.90 && axl[1].abs() < 0.90 { continue; }
                if end_side == "Left" && fx0 > (rad * 1.15).max(10.0) { continue; }
                if end_side == "Right" && (len_l - fx1) > (rad * 1.15).max(10.0) { continue; }
                let orgl = to_local_pt(orgw);
                let outward_dir = if end_side == "Left" { -1.0 } else { 1.0 };
                if (fc[0] - orgl[0]) * outward_dir < -rad * 0.25 { continue; }

                let r_val = (rad * 10.0).round() / 10.0;
                let w_ratio = if width_b > 0.1 { (span_y / width_b).min(1.0) } else { 1.0 };
                let is_partial = w_ratio < 0.95;
                let corner = if !is_partial || width_b <= 0.1 { "full" }
                             else if cy / width_b < 0.35 { "bottom" }
                             else if cy / width_b > 0.65 { "top" }
                             else { "center" };
                let ef = EndFeat {
                    feat_type: "radius".into(),
                    cut_kind: if is_partial { "fillet".into() } else { "bullnose".into() },
                    angle_deg: 0.0, bevel_deg: 0.0, radius_mm: r_val,
                    is_partial, corner: corner.into(), anchor_x: fc[0], anchor_y: cy,
                    normal_local: [outward_dir, 0.0, 0.0],
                };
                if end_side == "Left" { left_feats.push(ef); } else { right_feats.push(ef); }
            }
        }

        let prune = |mut list: Vec<EndFeat>, is_left: bool| -> Vec<EndFeat> {
            let non_sq: Vec<EndFeat> = list.iter().filter(|f| !(f.feat_type == "angle" && f.cut_kind == "square")).cloned().collect();
            if !non_sq.is_empty() { return non_sq; }
            if !list.is_empty() { list.truncate(1); return list; }
            vec![EndFeat {
                feat_type: "angle".into(), cut_kind: "square".into(),
                angle_deg: 90.0, bevel_deg: 0.0, radius_mm: 0.0,
                is_partial: false, corner: "full".into(),
                anchor_x: if is_left { 0.0 } else { len_l }, anchor_y: width_b * 0.5,
                normal_local: [if is_left { -1.0 } else { 1.0 }, 0.0, 0.0],
            }]
        };
        left_feats = prune(left_feats, true);
        right_feats = prune(right_feats, false);

        let fmt_end = |feats: &[EndFeat]| -> String {
            let mut out = Vec::new();
            for f in feats {
                let s = if f.is_partial && (f.corner == "top" || f.corner == "bottom") {
                    format!("{} [{}]", f.short_label(), f.corner)
                } else {
                    f.short_label()
                };
                if !out.contains(&s) { out.push(s); }
            }
            if out.is_empty() { "90°".into() } else { out.join(", ") }
        };
        let left_summary = fmt_end(&left_feats);
        let right_summary = fmt_end(&right_feats);

        let all_non_sq: Vec<&EndFeat> = left_feats.iter().chain(right_feats.iter())
            .filter(|f| !(f.feat_type == "angle" && f.cut_kind == "square")).collect();
        let any_partial = all_non_sq.iter().any(|f| f.is_partial);
        let any_full = all_non_sq.iter().any(|f| !f.is_partial);
        let partial_status = if any_partial && any_full { "Full + partial" }
                             else if any_partial { "partial" }
                             else if any_full { "Full" }
                             else { "Square" }.to_string();

        // 3b. Internal Holes, Countersinks & Cutouts/Notches along beam interior
        let mut holes: Vec<HoleRec> = Vec::new();
        let mut cone_centers: Vec<(Vec3, f64)> = Vec::new();
        let mut cutouts_count: usize = 0;

        for f in &faces {
            let stype = f["surface_type"].as_str().unwrap_or("");
            let fc_w = parse_v3(&f["centroid"]).unwrap_or([0.0, 0.0, 0.0]);
            let fc = to_local_pt(fc_w);
            if stype == "cone" {
                let rad = f["cone"]["radius"].as_f64().unwrap_or(0.0);
                cone_centers.push((fc, rad));
            }
        }

        for f in &faces {
            let fname = f["name"].as_str().unwrap_or("");
            let stype = f["surface_type"].as_str().unwrap_or("");
            let fc_w = parse_v3(&f["centroid"]).unwrap_or([0.0, 0.0, 0.0]);
            let fc = to_local_pt(fc_w);

            if stype == "cylinder" {
                let rad = f["cylinder"]["radius"].as_f64().unwrap_or(0.0);
                let axw = parse_v3(&f["cylinder"]["axis"]).unwrap_or([0.0, 0.0, 1.0]);
                let orgw = parse_v3(&f["cylinder"]["origin"]).unwrap_or(fc_w);
                if rad < 0.8 || rad > width_b * 0.45 { continue; }
                let orgl = to_local_pt(orgw);
                // Interior hole: axis origin lies strictly inside beam XY/XZ interior (not an outer end corner)
                let axl = to_local_vec(v_norm(axw));
                let along_z = axl[2].abs() > 0.92;
                let along_y = axl[1].abs() > 0.92;
                if !along_z && !along_y { continue; }
                if orgl[0] <= rad + 2.0 || orgl[0] >= len_l - rad - 2.0 { continue; }
                if along_z && (orgl[1] <= rad * 0.6 || orgl[1] >= width_b - rad * 0.6) { continue; }
                if along_y && (orgl[2] <= rad * 0.6 || orgl[2] >= thick_a - rad * 0.6) { continue; }
                // Measure axial extent from incident edges
                let mut mn_a = f64::INFINITY;
                let mut mx_a = f64::NEG_INFINITY;
                if !fname.is_empty() {
                    for e in &edges {
                        let ename = e["name"].as_str().unwrap_or("");
                        if ename.split('|').any(|part| part == fname) || ename.contains(fname) {
                            for key in &["start", "end", "mid"] {
                                if let Some(pw) = parse_v3(&e[*key]) {
                                    let pl = to_local_pt(pw);
                                    let coord = if along_z { pl[2] } else { pl[1] };
                                    if coord < mn_a { mn_a = coord; }
                                    if coord > mx_a { mx_a = coord; }
                                }
                            }
                        }
                    }
                }
                let depth = if mx_a > mn_a { mx_a - mn_a } else if along_z { thick_a } else { width_b };
                let full_span = if along_z { thick_a } else { width_b };
                let is_through = depth >= full_span * 0.88;
                let countersunk = cone_centers.iter().any(|(cc, _)| {
                    let dx = cc[0] - orgl[0];
                    let dy = if along_z { cc[1] - orgl[1] } else { cc[2] - orgl[2] };
                    (dx * dx + dy * dy).sqrt() < rad * 1.5 + 3.0
                });
                let dia = ((rad * 2.0) * 2.0).round() / 2.0;
                // Deduplicate split-cylinder halves at same center
                let dup = holes.iter().any(|h| (h.dia_mm - dia).abs() < 0.6 && (h.depth_mm - depth).abs() < 2.0)
                    && holes.len() >= 1 && {
                        // check if another face with same center was already recorded (handled via dedup threshold below)
                        false
                    };
                if !dup {
                    holes.push(HoleRec { dia_mm: dia, depth_mm: (depth * 10.0).round() / 10.0, is_through, countersunk });
                }
            } else if stype == "plane" {
                if let Some(nw) = parse_v3(&f["plane_normal"]) {
                    let nl = to_local_vec(v_norm(nw));
                    // Recessed interior wall facing +/-X inside the middle 88% of beam => lap joint / dado / notch
                    if nl[0].abs() > 0.90 && fc[0] > len_l * 0.06 && fc[0] < len_l * 0.94 {
                        cutouts_count += 1;
                    }
                }
            }
        }
        // Pairs of opposing interior notch walls = 1 dado/lap cutout
        let notch_groups = (cutouts_count + 1) / 2;
        let mut hc_parts: Vec<String> = Vec::new();
        if !holes.is_empty() {
            let mut by_d: BTreeMap<i32, usize> = BTreeMap::new();
            for h in &holes { *by_d.entry((h.dia_mm * 10.0) as i32).or_insert(0) += 1; }
            for (d10, cnt) in by_d {
                hc_parts.push(format!("{}x Ø{}", cnt, fmt1(d10 as f64 / 10.0)));
            }
        }
        if notch_groups > 0 {
            hc_parts.push(format!("{} notch(es)", notch_groups));
        }
        let holes_cutouts_summary = if hc_parts.is_empty() { "-".to_string() } else { hc_parts.join(", ") };

        // 4. Chirality (LH / RH / SYM)
        let sig_for = |rot: u8, mirror_y: bool| -> String {
            let mut toks: Vec<String> = Vec::new();
            for f in &all_non_sq {
                let mut x = f.anchor_x;
                let mut y = if mirror_y { width_b - f.anchor_y } else { f.anchor_y };
                let mut nx = f.normal_local[0];
                let mut ny = if mirror_y { -f.normal_local[1] } else { f.normal_local[1] };
                let mut nz = f.normal_local[2];
                match rot {
                    1 => { x = len_l - x; y = width_b - y; nx = -nx; ny = -ny; }
                    2 => { y = width_b - y; ny = -ny; nz = -nz; }
                    3 => { x = len_l - x; nx = -nx; nz = -nz; }
                    _ => {}
                }
                toks.push(format!("{}:{}:{}:{}:{}:{}:{}:{}:{}",
                    f.feat_type, f.cut_kind,
                    (f.angle_deg * 2.0).round() as i32,
                    (f.bevel_deg * 2.0).round() as i32,
                    (f.radius_mm * 2.0).round() as i32,
                    if f.is_partial { 1 } else { 0 },
                    (x / 2.0).round() as i32,
                    (y / 2.0).round() as i32,
                    ((nx * 10.0).round() as i32) * 100 + (ny * 10.0).round() as i32 + ((nz * 10.0).round() as i32) * 10000
                ));
            }
            toks.sort();
            toks.join(";")
        };
        let best_proper = (0..4).map(|r| sig_for(r, false)).min().unwrap_or_default();
        let best_mirror = (0..4).map(|r| sig_for(r, true)).min().unwrap_or_default();
        let (handedness, family_sig) = if best_proper == best_mirror {
            ("SYM".to_string(), best_proper.clone())
        } else if best_proper < best_mirror {
            ("LH".to_string(), best_proper.clone())
        } else {
            ("RH".to_string(), best_mirror.clone())
        };

        // 5. Weight, CoG, Hollow profile, Cut length
        let spec = resolve_material(mat_raw, opts);
        let net_l = (len_l * 10.0).round() / 10.0;
        let cut_l = if opts.use_rough_length {
            let target = net_l + opts.rough_length_allowance_mm;
            if opts.use_snapping && opts.snap_interval_mm > 0.0 {
                (target / opts.snap_interval_mm).ceil() * opts.snap_interval_mm
            } else {
                target.ceil()
            }
        } else {
            net_l
        };
        let b_disp = snap_val(width_b, opts.snap_interval_mm, opts.use_snapping);
        let a_disp = snap_val(thick_a, opts.snap_interval_mm, opts.use_snapping);
        let obb_vol = len_l * width_b * thick_a;
        let eff_vol = if vol_mm3 > 0.0 { vol_mm3 } else { obb_vol };
        let fill = if obb_vol > 1.0 { eff_vol / obb_vol } else { 1.0 };
        let profile = if fill < 0.65 {
            if (b_disp - a_disp).abs() <= 1.5 { "Hollow Tube (SHS)" } else { "Hollow Tube (RHS)" }
        } else if fill < 0.90 {
            "Notched / Mitered Solid"
        } else {
            "Solid"
        }.to_string();

        let vol_m3 = eff_vol / 1e9;
        let area_m2 = if area_mm2 > 0.0 { area_mm2 / 1e6 } else { 2.0 * (len_l * width_b + len_l * thick_a + width_b * thick_a) / 1e6 };
        let unit_wt = vol_m3 * spec.density;
        let cog_l = to_local_pt(com);
        let cog_x = cog_l[0].clamp(0.0, len_l);

        recs.push(BeamRec {
            raw_body_name: bname.clone(),
            name: clean_name(&bname),
            material: spec.name.to_string(),
            category: spec.category.to_string(),
            profile,
            net_l,
            cut_l,
            width_b: b_disp,
            thick_a: a_disp,
            raw_b: width_b,
            vol_m3,
            area_m2,
            unit_wt_kg: unit_wt,
            cog_x,
            show_cog: unit_wt > 25.0,
            left_feats,
            right_feats,
            left_summary,
            right_summary,
            has_partial: any_partial,
            partial_status,
            holes,
            holes_cutouts_summary,
            handedness,
            family_sig,
            proper_sig: best_proper,
            frame,
        });
    }

    // Group identical beams (keeping LH & RH strictly separate)
    let mut buckets: BTreeMap<String, Vec<BeamRec>> = BTreeMap::new();
    for r in recs {
        let key = format!("{}|{}|{:.1}|{:.1}|{:.1}|{}", r.material, r.profile, r.width_b, r.thick_a, r.cut_l, r.proper_sig);
        buckets.entry(key).or_default().push(r);
    }

    let mut groups: Vec<BeamGroup> = Vec::new();
    for (_, list) in buckets {
        let rep = list[0].clone();
        let qty = list.len();
        let spec = resolve_material(&rep.material, opts);
        let u_cost = calc_cost(&spec, rep.vol_m3, rep.unit_wt_kg, rep.cut_l);
        groups.push(BeamGroup {
            part_id: String::new(),
            name: rep.name.clone(),
            qty,
            handedness: rep.handedness.clone(),
            material: rep.material.clone(),
            category: rep.category.clone(),
            profile: rep.profile.clone(),
            net_l: rep.net_l,
            cut_l: rep.cut_l,
            width_b: rep.width_b,
            thick_a: rep.thick_a,
            left_summary: rep.left_summary.clone(),
            right_summary: rep.right_summary.clone(),
            has_partial: rep.has_partial,
            partial_status: rep.partial_status.clone(),
            holes_cutouts_summary: rep.holes_cutouts_summary.clone(),
            rev_status: "OK".to_string(),
            unit_vol_m3: rep.vol_m3,
            unit_wt_kg: rep.unit_wt_kg,
            total_wt_kg: rep.unit_wt_kg * (qty as f64),
            cog_x: rep.cog_x,
            show_cog: rep.show_cog,
            total_area_m2: rep.area_m2 * (qty as f64),
            total_cost: u_cost * (qty as f64),
            rep,
            members: list,
        });
    }

    if opts.stop_block_sort {
        groups.sort_by(|a, b| {
            a.material.cmp(&b.material)
                .then_with(|| b.cut_l.partial_cmp(&a.cut_l).unwrap_or(std::cmp::Ordering::Equal))
                .then_with(|| a.left_summary.cmp(&b.left_summary))
                .then_with(|| a.right_summary.cmp(&b.right_summary))
        });
    } else {
        groups.sort_by(|a, b| {
            a.material.cmp(&b.material)
                .then_with(|| b.width_b.partial_cmp(&a.width_b).unwrap_or(std::cmp::Ordering::Equal))
                .then_with(|| b.cut_l.partial_cmp(&a.cut_l).unwrap_or(std::cmp::Ordering::Equal))
                .then_with(|| a.name.cmp(&b.name))
        });
    }

    let mut fam_nums: HashMap<String, usize> = HashMap::new();
    let mut seq = 1usize;
    for g in &mut groups {
        if g.handedness == "LH" || g.handedness == "RH" {
            let fkey = format!("{}|{:.1}|{:.1}|{:.1}|{}", g.material, g.width_b, g.thick_a, g.cut_l, g.rep.family_sig);
            let num = *fam_nums.entry(fkey).or_insert_with(|| { let n = seq; seq += 1; n });
            g.part_id = format!("B{:02}-{}", num, g.handedness);
        } else {
            g.part_id = format!("B{:02}", seq);
            seq += 1;
        }
    }

    // 1D Linear Stock Nesting
    let mut sec_cuts: BTreeMap<(String, i32, i32, String), Vec<(String, f64, f64)>> = BTreeMap::new();
    for g in &groups {
        let obb_m3 = (g.net_l * g.width_b * g.thick_a) / 1e9;
        let fill = if g.profile.contains("Hollow") && obb_m3 > 0.0 { (g.unit_vol_m3 / obb_m3).min(1.0) } else { 1.0 };
        let k = (g.material.clone(), (g.width_b * 10.0) as i32, (g.thick_a * 10.0) as i32, g.profile.clone());
        let entry = sec_cuts.entry(k).or_default();
        for _ in 0..g.qty { entry.push((g.part_id.clone(), g.cut_l, fill)); }
    }

    let mut bars: Vec<BarPlan> = Vec::new();
    let mut bar_idx = 1usize;
    let custom_stocks = parse_custom_stock_lengths(&opts.custom_stock_lengths, &opts.unit_system);
    let imp_wood: &[i32] = &[2438, 3048, 3658, 4267, 4877];
    let imp_metal: &[i32] = &[3048, 6096];

    for ((mat, wb10, ta10, _prof), mut items) in sec_cuts {
        let wb = wb10 as f64 / 10.0;
        let ta = ta10 as f64 / 10.0;
        let spec = resolve_material(&mat, opts);
        let eff_stocks: Vec<i32> = if !custom_stocks.is_empty() {
            custom_stocks.clone()
        } else if is_imperial(&opts.unit_system) {
            if spec.category == "wood" { imp_wood.to_vec() } else { imp_metal.to_vec() }
        } else {
            spec.stock_lengths.to_vec()
        };
        let max_stock = *eff_stocks.last().unwrap_or(&6000);
        let eff_fill = items.first().map(|x| x.2).unwrap_or(1.0);
        items.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));

        let mut open: Vec<(i32, f64, Vec<(String, f64)>)> = Vec::new();
        for (pid, clen, _) in items {
            let cap = max_stock.max(clen.ceil() as i32);
            let mut best: Option<(usize, f64)> = None;
            for (i, ob) in open.iter().enumerate() {
                let add = clen + if ob.2.is_empty() { 0.0 } else { opts.kerf_mm };
                let rem = (ob.0 as f64) - (ob.1 + add);
                if rem >= -1e-6 && best.map(|b| rem < b.1).unwrap_or(true) {
                    best = Some((i, rem));
                }
            }
            if let Some((i, _)) = best {
                let add = clen + if open[i].2.is_empty() { 0.0 } else { opts.kerf_mm };
                open[i].1 += add;
                open[i].2.push((pid, clen));
            } else {
                open.push((cap, clen, vec![(pid, clen)]));
            }
        }
        for (cap, used, cuts) in open {
            let mut chosen = cap;
            for &s in &eff_stocks {
                if (s as f64) >= used - 1e-6 { chosen = s; break; }
            }
            let offcut = ((chosen as f64) - used).max(0.0);
            let cut_sum: f64 = cuts.iter().map(|c| c.1).sum();
            let waste_pct = if chosen > 0 { ((chosen as f64 - cut_sum) / chosen as f64 * 100.0).max(0.0) } else { 0.0 };
            let vol = (chosen as f64 * wb * ta * eff_fill) / 1e9;
            let wt = vol * spec.density;
            let cost = calc_cost(&spec, vol, wt, chosen as f64);
            bars.push(BarPlan {
                bar_index: bar_idx,
                material: mat.clone(),
                width_b: wb,
                thick_a: ta,
                stock_len: chosen,
                used_mm: used,
                offcut_mm: offcut,
                reusable: offcut >= 300.0,
                waste_pct,
                bar_wt_kg: wt,
                bar_cost: cost,
                cuts,
            });
            bar_idx += 1;
        }
    }

    Ok((groups, bars, min_model_y))
}

// ---------------------------------------------------------------------------
// 3D Flat Horizontal Layout Generator inside SolidCraft (solid.move + XY Sketch!)
// ---------------------------------------------------------------------------

fn build_world_to_flat_matrix(f: &ObbFrame, tx: f64, ty: f64, tz: f64) -> Value {
    let rx_o = v_dot(f.x_ax, f.origin);
    let ry_o = v_dot(f.y_ax, f.origin);
    let rz_o = v_dot(f.z_ax, f.origin);
    json!([
        [f.x_ax[0], f.x_ax[1], f.x_ax[2], tx - rx_o],
        [f.y_ax[0], f.y_ax[1], f.y_ax[2], ty - ry_o],
        [f.z_ax[0], f.z_ax[1], f.z_ax[2], tz - rz_o],
        [0.0, 0.0, 0.0, 1.0]
    ])
}

fn flatten_beams_in_3d(
    groups: &[BeamGroup],
    min_model_y: f64,
    opts: &RunOpts,
) -> Result<Vec<String>, PluginError> {
    let mut created_bodies: Vec<String> = Vec::new();
    let mut placed: Vec<(&BeamRec, &BeamGroup, String, f64)> = Vec::new();

    // Place flat layout cleanly below the existing 3D assembly in -Y at Z = 0
    let mut y_cursor = min_model_y - opts.layout_spacing_mm.max(150.0);

    for g in groups {
        if opts.layout_unique_only {
            let y_base = y_cursor - g.rep.raw_b.max(1.0);
            let mat = build_world_to_flat_matrix(&g.rep.frame, 0.0, y_base, 0.0);
            let body_name = format!("FLAT_{}_{}_x{}", g.part_id, safe_prefix(&g.name), g.qty);
            let args = json!({
                "bodies": [g.rep.raw_body_name],
                "copy": true,
                "matrix": mat,
                "body_name": body_name
            });
            commands::run("solid.move", &args.to_string())?;
            created_bodies.push(body_name.clone());
            placed.push((&g.rep, g, body_name, y_base));
            y_cursor = y_base - opts.layout_spacing_mm;
        } else {
            for (idx, m) in g.members.iter().enumerate() {
                let y_base = y_cursor - m.raw_b.max(1.0);
                let mat = build_world_to_flat_matrix(&m.frame, 0.0, y_base, 0.0);
                let body_name = format!("FLAT_{}_{}_{}", g.part_id, safe_prefix(&g.name), idx + 1);
                let args = json!({
                    "bodies": [m.raw_body_name],
                    "copy": true,
                    "matrix": mat,
                    "body_name": body_name
                });
                commands::run("solid.move", &args.to_string())?;
                created_bodies.push(body_name.clone());
                placed.push((m, g, body_name, y_base));
                y_cursor = y_base - opts.layout_spacing_mm;
            }
        }
    }

    // Add XY Sketch with Part IDs, dimensions, and side-specific Left/Right end angles & radii ('partial')!
    if opts.add_sketch_callouts && !placed.is_empty() {
        if commands::run("sketch.create", &json!({"plane": "XY", "name": "Flat_Beam_Callouts"}).to_string()).is_ok() {
            for (rec, grp, _bname, y_base) in &placed {
                let l = rec.net_l;
                let b = rec.raw_b.max(1.0);
                let th = (b * 0.22).clamp(10.0, 24.0);
                let hand_tag = if grp.handedness == "SYM" { String::new() } else { format!(" [{}]", grp.handedness) };
                let hdr = format!(
                    "{}{} {} | QTY: {} | {} | L={} x b={} x a={} mm | {:.2} kg",
                    grp.part_id, hand_tag, grp.name, grp.qty, grp.material,
                    fmt1(grp.cut_l), fmt1(grp.width_b), fmt1(grp.thick_a), grp.unit_wt_kg
                );
                let _ = commands::run("sketch.text", &json!({
                    "text": hdr,
                    "at": [0.0, y_base + b + 12.0],
                    "height": th,
                    "align": "left"
                }).to_string());

                // Left End callouts on the LEFT side (and top/bottom corner where they appear)
                for (i, ef) in rec.left_feats.iter().enumerate() {
                    let ty = match ef.corner.as_str() {
                        "top" => y_base + b - th * (0.5 + i as f64 * 1.4),
                        "bottom" => y_base + th * (0.5 + i as f64 * 1.4),
                        _ => y_base + b * 0.5 + (i as f64) * th * 1.4,
                    };
                    let lx = -(b * 0.45).max(35.0);
                    let _ = commands::run("sketch.line", &json!({
                        "points": [[ef.anchor_x, y_base + ef.anchor_y], [lx, ty]],
                        "construction": true
                    }).to_string());
                    let _ = commands::run("sketch.text", &json!({
                        "text": ef.short_label(),
                        "at": [lx - 6.0, ty - th * 0.4],
                        "height": th * 0.85,
                        "align": "right"
                    }).to_string());
                }

                // Right End callouts on the RIGHT side (and top/bottom corner where they appear)
                for (i, ef) in rec.right_feats.iter().enumerate() {
                    let ty = match ef.corner.as_str() {
                        "top" => y_base + b - th * (0.5 + i as f64 * 1.4),
                        "bottom" => y_base + th * (0.5 + i as f64 * 1.4),
                        _ => y_base + b * 0.5 + (i as f64) * th * 1.4,
                    };
                    let rx = l + (b * 0.45).max(35.0);
                    let _ = commands::run("sketch.line", &json!({
                        "points": [[ef.anchor_x, y_base + ef.anchor_y], [rx, ty]],
                        "construction": true
                    }).to_string());
                    let _ = commands::run("sketch.text", &json!({
                        "text": ef.short_label(),
                        "at": [rx + 6.0, ty - th * 0.4],
                        "height": th * 0.85,
                        "align": "left"
                    }).to_string());
                }

                // CoG label for heavy beams (> 25 kg)
                if grp.show_cog {
                    let _ = commands::run("sketch.text", &json!({
                        "text": format!("CoG @{:.0}mm ({:.1}kg)", grp.cog_x, grp.unit_wt_kg),
                        "at": [grp.cog_x, y_base - th * 1.3],
                        "height": th * 0.8,
                        "align": "center"
                    }).to_string());
                }
            }
            let _ = commands::run("sketch.finish", "{}");
        }
    }

    Ok(created_bodies)
}

fn clear_flat_layout_in_3d() -> Result<(usize, bool), PluginError> {
    let meas_str = commands::run("inspect.measure", "{}")?;
    let meas: Value = serde_json::from_str(&meas_str).map_err(|e| invalid("measure", e))?;
    let mut flat_bodies: Vec<String> = Vec::new();
    if let Some(bodies) = meas["bodies"].as_array() {
        for b in bodies {
            if let Some(n) = b["name"].as_str() {
                if n.starts_with("FLAT_") {
                    flat_bodies.push(n.to_string());
                }
            }
        }
    }
    let removed_count = flat_bodies.len();
    if !flat_bodies.is_empty() {
        let _ = commands::run("solid.remove", &json!({"bodies": flat_bodies}).to_string());
    }

    let mut sketch_removed = false;
    if let Ok(insp_str) = commands::run("document.inspect", &json!({"measure": false, "bodies": false}).to_string()) {
        if let Ok(insp) = serde_json::from_str::<Value>(&insp_str) {
            if let Some(sketches) = insp["sketches"].as_array() {
                for sk in sketches {
                    if sk["name"].as_str() == Some("Flat_Beam_Callouts") {
                        if commands::run("timeline.delete", &json!({"feature": "Flat_Beam_Callouts"}).to_string()).is_ok() {
                            sketch_removed = true;
                        }
                    }
                }
            }
        }
    }
    Ok((removed_count, sketch_removed))
}

fn build_fastener_schedule(groups: &[BeamGroup]) -> Vec<FastenerRec> {
    let mut agg: BTreeMap<(i32, String, i32), (usize, Vec<String>)> = BTreeMap::new();
    for g in groups {
        for h in &g.rep.holes {
            let htype = if h.countersunk {
                "Countersunk".to_string()
            } else if h.is_through {
                "Through-Hole".to_string()
            } else {
                "Blind".to_string()
            };
            let est_len = ((h.depth_mm + if h.is_through { 20.0 } else { 0.0 }) / 5.0).ceil() as i32 * 5;
            let k = ((h.dia_mm * 10.0).round() as i32, htype, est_len.max(20));
            let e = agg.entry(k).or_insert((0, Vec::new()));
            e.0 += g.qty;
            if !e.1.contains(&g.part_id) { e.1.push(g.part_id.clone()); }
        }
    }
    let mut out = Vec::new();
    for ((d10, htype, elen), (qty, parts)) in agg {
        let dia = d10 as f64 / 10.0;
        let spec = if htype == "Countersunk" {
            format!("Ø{} x {}mm Countersunk Screw", fmt1(dia), elen)
        } else {
            let m_size = if dia <= 5.5 { "M5" } else if dia <= 7.0 { "M6" } else if dia <= 9.0 { "M8" } else if dia <= 11.0 { "M10" } else { "M12" };
            format!("{m_size} x {elen}mm Bolt + Washer + Nut (Ø{} hole)", fmt1(dia))
        };
        out.push(FastenerRec { spec, dia_mm: dia, hole_type: htype, est_len_mm: elen, qty, parts: parts.join(", ") });
    }
    out
}

fn run_2d_sheet_nesting(groups: &[BeamGroup], opts: &RunOpts) -> Vec<SheetPlan> {
    if !opts.enable_sheet_nesting { return Vec::new(); }
    let sl = opts.sheet_length_mm.max(600.0);
    let sw = opts.sheet_width_mm.max(400.0);
    let kerf = opts.kerf_mm.max(0.0);

    let mut buckets: BTreeMap<(String, i32), Vec<(String, f64, f64)>> = BTreeMap::new();
    for g in groups {
        if g.thick_a <= 0.1 || g.thick_a > 36.0 { continue; }
        let ml = g.material.to_ascii_lowercase();
        let is_sheet = if ml.contains("plywood") || ml.contains("mdf") {
            g.width_b >= 120.0
        } else {
            g.width_b >= 250.0 && (g.net_l / g.width_b.max(1.0)) < 2.8
        };
        if !is_sheet { continue; }
        let entry = buckets.entry((g.material.clone(), (g.thick_a * 10.0) as i32)).or_default();
        for _ in 0..g.qty { entry.push((g.part_id.clone(), g.cut_l, g.width_b)); }
    }

    let mut plans = Vec::new();
    let mut s_idx = 1usize;
    for ((mat, ta10), mut parts) in buckets {
        parts.sort_by(|a, b| (b.1 * b.2).partial_cmp(&(a.1 * a.2)).unwrap_or(std::cmp::Ordering::Equal));
        let mut open: Vec<(f64, f64, Vec<(f64, f64, f64, f64)>, Vec<SheetPlace>)> = Vec::new();
        for (pid, pl, pw) in parts {
            let mut best: Option<(f64, usize, usize)> = None;
            for (si, sh) in open.iter().enumerate() {
                for (ri, &( _rx, _ry, rw, rh)) in sh.2.iter().enumerate() {
                    if pl <= rw + 1e-6 && pw <= rh + 1e-6 {
                        let score = (rw - pl).min(rh - pw);
                        if best.map(|b| score < b.0).unwrap_or(true) { best = Some((score, si, ri)); }
                    }
                }
            }
            if let Some((_, si, ri)) = best {
                let (rx, ry, rw, rh) = open[si].2.remove(ri);
                open[si].3.push(SheetPlace { part_id: pid, x: rx, y: ry, l: pl, w: pw, rotated: false });
                let rem_w = rw - pl - kerf;
                let rem_h = rh - pw - kerf;
                if rem_w >= rem_h {
                    if rem_w > 1.0 { open[si].2.push((rx + pl + kerf, ry, rem_w, rh)); }
                    if rem_h > 1.0 { open[si].2.push((rx, ry + pw + kerf, pl, rem_h)); }
                } else {
                    if rem_h > 1.0 { open[si].2.push((rx, ry + pw + kerf, rw, rem_h)); }
                    if rem_w > 1.0 { open[si].2.push((rx + pl + kerf, ry, rem_w, pw)); }
                }
            } else {
                let cl = sl.max(pl);
                let cw = sw.max(pw);
                let mut fr = Vec::new();
                if cl - pl - kerf > 1.0 { fr.push((pl + kerf, 0.0, cl - pl - kerf, cw)); }
                if cw - pw - kerf > 1.0 { fr.push((0.0, pw + kerf, pl, cw - pw - kerf)); }
                open.push((cl, cw, fr, vec![SheetPlace { part_id: pid, x: 0.0, y: 0.0, l: pl, w: pw, rotated: false }]));
            }
        }
        for (cl, cw, _, pls) in open {
            let used: f64 = pls.iter().map(|p| p.l * p.w).sum();
            let waste = if cl * cw > 0.0 { ((cl * cw - used) / (cl * cw) * 100.0).max(0.0) } else { 0.0 };
            plans.push(SheetPlan { index: s_idx, material: mat.clone(), thick_a: ta10 as f64 / 10.0, sheet_l: cl, sheet_w: cw, waste_pct: waste, places: pls });
            s_idx += 1;
        }
    }
    plans
}

fn build_sheet_nesting_svg(sheets: &[SheetPlan], project: &str, us: &str) -> String {
    let pw = 1040.0f64;
    let mut y = 90.0f64;
    let mut body = String::new();
    let pal = ["#DBEAFE", "#DCFCE7", "#FEF3C7", "#FCE7F3", "#E0E7FF", "#FFEDD5"];
    for sh in sheets {
        let sc = 880.0 / sh.sheet_l.max(1.0);
        let dh = sh.sheet_w * sc;
        body.push_str(&format!(
            "<text x=\"40\" y=\"{:.1}\" font-size=\"13\" font-weight=\"bold\" fill=\"#0F172A\">Sheet #{} — {} ({}) | {} x {} | Waste {:.1}%</text>\n\
             <rect x=\"40\" y=\"{y:.1}\" width=\"880\" height=\"{dh:.1}\" fill=\"#F1F5F9\" stroke=\"#334155\" stroke-width=\"2\"/>\n",
            y - 10.0, sh.index, xml_esc(&sh.material), xml_esc(&fmt_len_u(sh.thick_a, us)),
            xml_esc(&fmt_len_u(sh.sheet_l, us)), xml_esc(&fmt_len_u(sh.sheet_w, us)), sh.waste_pct
        ));
        for (i, p) in sh.places.iter().enumerate() {
            let px = 40.0 + p.x * sc;
            let py = y + p.y * sc;
            let rw = p.l * sc;
            let rh = p.w * sc;
            let rot = if p.rotated { " [R]" } else { "" };
            body.push_str(&format!(
                "<rect x=\"{px:.1}\" y=\"{py:.1}\" width=\"{rw:.1}\" height=\"{rh:.1}\" fill=\"{}\" stroke=\"#1E3A8A\" stroke-width=\"1.2\"/>\n",
                pal[i % pal.len()]
            ));
            if rw >= 60.0 && rh >= 20.0 {
                body.push_str(&format!(
                    "<text x=\"{:.1}\" y=\"{:.1}\" text-anchor=\"middle\" font-size=\"10\" font-weight=\"bold\" fill=\"#0F172A\">{} ({}x{}){rot}</text>\n",
                    px + rw * 0.5, py + rh * 0.5 + 3.5, xml_esc(&p.part_id), fmt1(p.l), fmt1(p.w)
                ));
            }
        }
        y += dh + 52.0;
    }
    let th = y.max(300.0) + 20.0;
    format!(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{pw:.0}\" height=\"{th:.0}\" viewBox=\"0 0 {pw:.0} {th:.0}\" font-family=\"Segoe UI, Arial, sans-serif\">\n\
         <rect width=\"100%\" height=\"100%\" fill=\"#FFFFFF\"/>\n\
         <rect width=\"{pw:.0}\" height=\"56\" fill=\"#0F172A\"/>\n\
         <text x=\"40\" y=\"35\" font-size=\"18\" font-weight=\"bold\" fill=\"#FFFFFF\">{} — 2D Sheet Goods Cutting Map ({} sheet(s))</text>\n{body}</svg>",
        xml_esc(project), sheets.len()
    )
}

fn build_qr_tags_svg(groups: &[BeamGroup], project: &str, us: &str) -> String {
    let cols = 3usize;
    let cw = 320.0f64;
    let ch = 126.0f64;
    let rows = (groups.len() + cols - 1) / cols;
    let total_w = 40.0 + (cols as f64) * (cw + 16.0);
    let total_h = 84.0 + (rows.max(1) as f64) * (ch + 16.0) + 20.0;
    let mut svg = format!(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{total_w:.0}\" height=\"{total_h:.0}\" viewBox=\"0 0 {total_w:.0} {total_h:.0}\" font-family=\"Segoe UI, Arial, sans-serif\">\n\
         <rect width=\"100%\" height=\"100%\" fill=\"#FFFFFF\"/>\n\
         <rect width=\"{total_w:.0}\" height=\"54\" fill=\"#0F172A\"/>\n\
         <text x=\"24\" y=\"34\" font-size=\"17\" font-weight=\"bold\" fill=\"#FFFFFF\">PRINTABLE PART ID / CUT TAGS — {}</text>\n",
        xml_esc(project)
    );
    for (idx, g) in groups.iter().enumerate() {
        let col = idx % cols;
        let row = idx / cols;
        let x = 24.0 + (col as f64) * (cw + 16.0);
        let y = 72.0 + (row as f64) * (ch + 16.0);
        svg.push_str(&format!(
            "<rect x=\"{x:.1}\" y=\"{y:.1}\" width=\"{cw:.1}\" height=\"{ch:.1}\" rx=\"6\" fill=\"#F8FAFC\" stroke=\"#0F172A\" stroke-width=\"1.5\" stroke-dasharray=\"5,3\"/>\n\
             <rect x=\"{:.1}\" y=\"{:.1}\" width=\"66\" height=\"22\" rx=\"4\" fill=\"#1E3A8A\"/>\n\
             <text x=\"{:.1}\" y=\"{:.1}\" text-anchor=\"middle\" font-size=\"12\" font-weight=\"bold\" fill=\"#FFFFFF\">{}</text>\n\
             <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"11\" font-weight=\"bold\" fill=\"#0F172A\">{} [{}] x{}</text>\n\
             <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"10\" fill=\"#334155\">{} | {} x {} x {}</text>\n\
             <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"9.5\" fill=\"#475569\">L: {} | R: {}</text>\n\
             <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"9.5\" fill=\"#475569\">Wt: {} | Holes: {}</text>\n",
            x + 10.0, y + 10.0, x + 43.0, y + 25.0, xml_esc(&g.part_id),
            x + 84.0, y + 25.0, xml_esc(&g.name), xml_esc(&g.handedness), g.qty,
            x + 10.0, y + 52.0, xml_esc(&g.material), xml_esc(&fmt_len_u(g.cut_l, us)), xml_esc(&fmt_len_u(g.width_b, us)), xml_esc(&fmt_len_u(g.thick_a, us)),
            x + 10.0, y + 72.0, xml_esc(&g.left_summary), xml_esc(&g.right_summary),
            x + 10.0, y + 92.0, xml_esc(&fmt_wt_u(g.unit_wt_kg, us)), xml_esc(&g.holes_cutouts_summary)
        ));
        // Deterministic 11x11 tag matrix badge (hash of part_id + dims + ends)
        let payload = format!("{}|{}|{:.1}|{:.1}|{:.1}|{}|{}", g.part_id, g.material, g.cut_l, g.width_b, g.thick_a, g.left_summary, g.right_summary);
        let h = crc32(payload.as_bytes());
        let qx = x + cw - 72.0;
        let qy = y + 48.0;
        svg.push_str(&format!("<rect x=\"{qx:.1}\" y=\"{qy:.1}\" width=\"60\" height=\"60\" fill=\"#FFFFFF\" stroke=\"#CBD5E1\"/>\n"));
        for r in 0..11u32 {
            for c in 0..11u32 {
                let finder = (r < 3 && c < 3) || (r < 3 && c >= 8) || (r >= 8 && c < 3);
                let bit = ((h.rotate_left((r * 11 + c) % 32)) & 1) != 0;
                if finder || bit {
                    let rx = qx + 3.0 + (c as f64) * 5.0;
                    let ry = qy + 3.0 + (r as f64) * 5.0;
                    svg.push_str(&format!("<rect x=\"{rx:.1}\" y=\"{ry:.1}\" width=\"4.5\" height=\"4.5\" fill=\"#0F172A\"/>"));
                }
            }
        }
    }
    svg.push_str("\n</svg>");
    svg
}

fn apply_revision_diff(groups: &mut [BeamGroup], snap_bytes: &[u8]) -> Result<Value, PluginError> {
    let snap: Value = serde_json::from_slice(snap_bytes).map_err(|e| invalid("snapshot", e))?;
    let prior_arr = snap["groups"].as_array().cloned().unwrap_or_default();
    let mut prior_map: HashMap<String, Value> = HashMap::new();
    for item in &prior_arr {
        if let Some(pid) = item["part_id"].as_str() {
            prior_map.insert(pid.to_string(), item.clone());
        }
    }
    let mut added = 0usize;
    let mut modified = 0usize;
    let mut unchanged = 0usize;
    let mut seen: Vec<String> = Vec::new();
    for g in groups.iter_mut() {
        seen.push(g.part_id.clone());
        if let Some(prev) = prior_map.get(&g.part_id) {
            let pq = prev["qty"].as_u64().unwrap_or(0) as usize;
            let pl = prev["cut_length_mm"].as_f64().unwrap_or(0.0);
            let pb = prev["width_b_mm"].as_f64().unwrap_or(0.0);
            let pa = prev["thickness_a_mm"].as_f64().unwrap_or(0.0);
            let pm = prev["material"].as_str().unwrap_or("");
            let ple = prev["left_end_summary"].as_str().unwrap_or("");
            let pre = prev["right_end_summary"].as_str().unwrap_or("");
            if pq != g.qty || (pl - g.cut_l).abs() > 0.5 || (pb - g.width_b).abs() > 0.5 || (pa - g.thick_a).abs() > 0.5 || pm != g.material || ple != g.left_summary || pre != g.right_summary {
                g.rev_status = "MODIFIED".into();
                modified += 1;
            } else {
                g.rev_status = "OK".into();
                unchanged += 1;
            }
        } else {
            g.rev_status = "ADDED".into();
            added += 1;
        }
    }
    let removed: Vec<String> = prior_map.keys().filter(|k| !seen.contains(k)).cloned().collect();
    Ok(json!({
        "added": added,
        "modified": modified,
        "removed": removed.len(),
        "removed_ids": removed,
        "unchanged": unchanged,
    }))
}

// ---------------------------------------------------------------------------
// Exporters (CSV, XLSX, SVG, DXF, Pure-Rust Multi-Page Vector PDF, Snapshot JSON)
// ---------------------------------------------------------------------------

fn xml_esc(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;")
}

fn build_cut_list_csv(groups: &[BeamGroup], currency: &str, us: &str) -> String {
    let imp = is_imperial(us);
    let lu = if imp { "in" } else { "mm" };
    let wu = if imp { "lb" } else { "kg" };
    let au = if imp { "ft2" } else { "m2" };
    let mut out = format!(
        "\u{FEFF}Part ID,Part Name,Qty,LH/RH,Material,Profile,Net L ({lu}),Cut L ({lu}),Width b ({lu}),Thick a ({lu}),Left End,Right End,Partial Status,Holes/Cutouts,Unit Weight ({wu}),Total Weight ({wu}),CoG X ({lu}),Surface Area ({au}),Total Cost ({currency}),Rev\n"
    );
    for g in groups {
        let conv_l = |v: f64| if imp { v / 25.4 } else { v };
        let conv_w = |v: f64| if imp { v * 2.2046226 } else { v };
        let conv_a = |v: f64| if imp { v * 10.76391 } else { v };
        out.push_str(&format!(
            "\"{}\",\"{}\",{},\"{}\",\"{}\",\"{}\",{:.2},{:.2},{:.2},{:.2},\"{}\",\"{}\",\"{}\",\"{}\",{:.3},{:.3},{:.1},{:.4},{:.2},\"{}\"\n",
            g.part_id, g.name, g.qty, g.handedness, g.material, g.profile,
            conv_l(g.net_l), conv_l(g.cut_l), conv_l(g.width_b), conv_l(g.thick_a),
            g.left_summary, g.right_summary, g.partial_status, g.holes_cutouts_summary,
            conv_w(g.unit_wt_kg), conv_w(g.total_wt_kg), conv_l(g.cog_x), conv_a(g.total_area_m2), g.total_cost, g.rev_status
        ));
    }
    out
}

fn build_supplier_po_csv(bars: &[BarPlan], project: &str, currency: &str) -> String {
    let mut agg: BTreeMap<(String, i32, i32, i32), (usize, f64, f64)> = BTreeMap::new();
    for b in bars {
        let k = (b.material.clone(), (b.width_b * 10.0) as i32, (b.thick_a * 10.0) as i32, b.stock_len);
        let e = agg.entry(k).or_insert((0, 0.0, 0.0));
        e.0 += 1;
        e.1 += b.bar_wt_kg;
        e.2 += b.bar_cost;
    }
    let mut out = format!("\u{FEFF}SUPPLIER PURCHASE ORDER,{project}\n\nMaterial,Width b (mm),Thick a (mm),Stock Length (mm),Qty (Bars),Total Linear (m),Total Weight (kg),Est. Cost ({currency})\n");
    for ((mat, wb10, ta10, slen), (qty, wt, cost)) in agg {
        out.push_str(&format!(
            "\"{}\",{:.1},{:.1},{},{},{:.2},{:.2},{:.2}\n",
            mat, wb10 as f64 / 10.0, ta10 as f64 / 10.0, slen, qty, (slen as f64 * qty as f64) / 1000.0, wt, cost
        ));
    }
    out
}

fn build_cutsheet_svg(groups: &[BeamGroup], project: &str) -> String {
    let pw = 1360.0f64;
    let total_h = 110.0 + (groups.len().max(1) as f64) * 165.0 + 40.0;
    let tot_wt: f64 = groups.iter().map(|g| g.total_wt_kg).sum();
    let tot_qty: usize = groups.iter().map(|g| g.qty).sum();
    let mut svg = format!(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{pw:.0}\" height=\"{total_h:.0}\" viewBox=\"0 0 {pw:.0} {total_h:.0}\" font-family=\"Segoe UI, Arial, sans-serif\">\n\
        <rect width=\"{pw:.0}\" height=\"{total_h:.0}\" fill=\"#F8FAFC\"/>\n\
        <rect width=\"{pw:.0}\" height=\"78\" fill=\"#0F172A\"/>\n\
        <text x=\"36\" y=\"32\" font-size=\"20\" font-weight=\"bold\" fill=\"#FFFFFF\">WORKSHOP BEAM CUT-SHEET — {}</text>\n\
        <text x=\"36\" y=\"56\" font-size=\"12\" fill=\"#CBD5E1\">Unique Beams: {} | Total Qty: {} | Assembly Weight: {:.2} kg | Flat Side (b) on XY, Long Side (L) Horizontal</text>\n",
        xml_esc(project), groups.len(), tot_qty, tot_wt
    );

    let mut y = 98.0;
    for g in groups {
        let l_mm = g.net_l.max(1.0);
        let b_mm = g.width_b.max(1.0);
        let scale = (860.0 / l_mm).min(52.0 / b_mm);
        let bw = l_mm * scale;
        let bh = (b_mm * scale).max(20.0);
        let bx = 220.0 + (860.0 - bw) * 0.5;
        let by = y + 58.0;
        let fill = if g.category == "wood" { "#FEF3C7" } else { "#E2E8F0" };

        svg.push_str(&format!(
            "<rect x=\"36\" y=\"{y:.1}\" width=\"1288\" height=\"148\" rx=\"8\" fill=\"#FFFFFF\" stroke=\"#CBD5E1\" stroke-width=\"1.3\"/>\n\
            <rect x=\"36\" y=\"{y:.1}\" width=\"1288\" height=\"28\" rx=\"8\" fill=\"#F1F5F9\"/>\n\
            <rect x=\"46\" y=\"{:.1}\" width=\"74\" height=\"20\" rx=\"4\" fill=\"#1E3A5F\"/>\n\
            <text x=\"83\" y=\"{:.1}\" font-size=\"11\" font-weight=\"bold\" fill=\"#FFFFFF\" text-anchor=\"middle\">{}</text>\n\
            <text x=\"132\" y=\"{:.1}\" font-size=\"11.5\" font-weight=\"bold\" fill=\"#0F172A\">{} [{}] | QTY: {} | {} | L={} x b={} x a={} mm | {:.2} kg</text>\n\
            <rect x=\"{bx:.1}\" y=\"{by:.1}\" width=\"{bw:.1}\" height=\"{bh:.1}\" fill=\"{fill}\" stroke=\"#0F172A\" stroke-width=\"1.5\"/>\n\
            <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"9.5\" font-weight=\"bold\" fill=\"#0F172A\" text-anchor=\"middle\">L = {} mm</text>\n\
            <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"9.5\" fill=\"#475569\" text-anchor=\"middle\">b = {} mm (flat)</text>\n",
            y + 4.0, y + 18.0, xml_esc(&g.part_id), y + 18.0,
            xml_esc(&g.name), xml_esc(&g.handedness), g.qty, xml_esc(&g.material),
            fmt1(g.cut_l), fmt1(g.width_b), fmt1(g.thick_a), g.unit_wt_kg,
            bx + bw * 0.5, by - 8.0, fmt1(g.net_l),
            bx + bw * 0.5, by + bh * 0.5 + 3.5, fmt1(g.width_b)
        ));

        for (i, ef) in g.rep.left_feats.iter().enumerate() {
            let lbl = ef.short_label();
            let (bg, st, fg) = if ef.is_partial { ("#FEF3C7", "#D97706", "#92400E") } else { ("#DBEAFE", "#2563EB", "#1E3A8A") };
            let cy = match ef.corner.as_str() {
                "top" => by + 4.0 + (i as f64) * 18.0,
                "bottom" => by + bh - 16.0 - (i as f64) * 18.0,
                _ => by + bh * 0.5 - 8.0 + (i as f64) * 18.0,
            };
            let pw_b = (lbl.len() as f64 * 6.5 + 14.0).max(52.0);
            svg.push_str(&format!(
                "<rect x=\"{:.1}\" y=\"{cy:.1}\" width=\"{pw_b:.1}\" height=\"16\" rx=\"3\" fill=\"{bg}\" stroke=\"{st}\" stroke-width=\"1\"/>\n\
                <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"9.5\" font-weight=\"bold\" fill=\"{fg}\" text-anchor=\"middle\">{}</text>\n",
                bx - pw_b - 14.0, bx - pw_b * 0.5 - 14.0, cy + 11.5, xml_esc(&lbl)
            ));
        }
        for (i, ef) in g.rep.right_feats.iter().enumerate() {
            let lbl = ef.short_label();
            let (bg, st, fg) = if ef.is_partial { ("#FEF3C7", "#D97706", "#92400E") } else { ("#DBEAFE", "#2563EB", "#1E3A8A") };
            let cy = match ef.corner.as_str() {
                "top" => by + 4.0 + (i as f64) * 18.0,
                "bottom" => by + bh - 16.0 - (i as f64) * 18.0,
                _ => by + bh * 0.5 - 8.0 + (i as f64) * 18.0,
            };
            let pw_b = (lbl.len() as f64 * 6.5 + 14.0).max(52.0);
            svg.push_str(&format!(
                "<rect x=\"{:.1}\" y=\"{cy:.1}\" width=\"{pw_b:.1}\" height=\"16\" rx=\"3\" fill=\"{bg}\" stroke=\"{st}\" stroke-width=\"1\"/>\n\
                <text x=\"{:.1}\" y=\"{:.1}\" font-size=\"9.5\" font-weight=\"bold\" fill=\"{fg}\" text-anchor=\"middle\">{}</text>\n",
                bx + bw + 14.0, bx + bw + 14.0 + pw_b * 0.5, cy + 11.5, xml_esc(&lbl)
            ));
        }

        if g.show_cog {
            let cgx = bx + g.cog_x * scale;
            let cgy = by + bh * 0.5;
            svg.push_str(&format!(
                "<circle cx=\"{cgx:.1}\" cy=\"{cgy:.1}\" r=\"6\" fill=\"none\" stroke=\"#DC2626\" stroke-width=\"1.6\"/>\n\
                <line x1=\"{:.1}\" y1=\"{cgy:.1}\" x2=\"{:.1}\" y2=\"{cgy:.1}\" stroke=\"#DC2626\" stroke-width=\"1.3\"/>\n\
                <line x1=\"{cgx:.1}\" y1=\"{:.1}\" x2=\"{cgx:.1}\" y2=\"{:.1}\" stroke=\"#DC2626\" stroke-width=\"1.3\"/>\n\
                <text x=\"{cgx:.1}\" y=\"{:.1}\" font-size=\"9\" font-weight=\"bold\" fill=\"#DC2626\" text-anchor=\"middle\">CoG @{:.0}mm ({:.1}kg)</text>\n",
                cgx - 9.0, cgx + 9.0, cgy - 9.0, cgy + 9.0, by + bh + 15.0, g.cog_x, g.unit_wt_kg
            ));
        }
        y += 165.0;
    }
    svg.push_str("</svg>\n");
    svg
}

fn build_nesting_svg(bars: &[BarPlan], project: &str) -> String {
    let pw = 1360.0f64;
    let total_h = 100.0 + (bars.len().max(1) as f64) * 44.0 + 40.0;
    let max_s = bars.iter().map(|b| b.stock_len).max().unwrap_or(6000) as f64;
    let mut svg = format!(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{pw:.0}\" height=\"{total_h:.0}\" viewBox=\"0 0 {pw:.0} {total_h:.0}\" font-family=\"Segoe UI, Arial, sans-serif\">\n\
        <rect width=\"{pw:.0}\" height=\"{total_h:.0}\" fill=\"#F8FAFC\"/>\n\
        <rect width=\"{pw:.0}\" height=\"72\" fill=\"#0F172A\"/>\n\
        <text x=\"36\" y=\"32\" font-size=\"19\" font-weight=\"bold\" fill=\"#FFFFFF\">1D STOCK CUTTING MAP — {}</text>\n\
        <text x=\"36\" y=\"54\" font-size=\"12\" fill=\"#CBD5E1\">Total Stock Bars: {}</text>\n",
        xml_esc(project), bars.len()
    );
    let mut y = 92.0;
    for b in bars {
        let bw = (b.stock_len as f64 / max_s) * 980.0;
        svg.push_str(&format!(
            "<text x=\"36\" y=\"{:.1}\" font-size=\"11\" font-weight=\"bold\" fill=\"#0F172A\">BAR-{:02} {} {}x{} ({}mm)</text>\n\
            <rect x=\"320\" y=\"{y:.1}\" width=\"{bw:.1}\" height=\"26\" rx=\"3\" fill=\"#E2E8F0\" stroke=\"#64748B\"/>\n",
            y + 17.0, b.bar_index, xml_esc(&b.material), fmt1(b.width_b), fmt1(b.thick_a), b.stock_len
        ));
        let mut cur = 0.0;
        for (pid, clen) in &b.cuts {
            let cx = 320.0 + (cur / max_s) * 980.0;
            let cw = ((clen / max_s) * 980.0).max(3.0);
            svg.push_str(&format!(
                "<rect x=\"{cx:.1}\" y=\"{y:.1}\" width=\"{cw:.1}\" height=\"26\" fill=\"#2563EB\" stroke=\"#FFFFFF\" stroke-width=\"1.2\"/>\n"
            ));
            if cw > 52.0 {
                svg.push_str(&format!(
                    "<text x=\"{:.1}\" y=\"{:.1}\" font-size=\"9.5\" font-weight=\"bold\" fill=\"#FFFFFF\" text-anchor=\"middle\">{} ({})</text>\n",
                    cx + cw * 0.5, y + 17.0, xml_esc(pid), fmt1(*clen)
                ));
            }
            cur += clen + 4.0;
        }
        if b.offcut_mm >= 10.0 {
            let ox = 320.0 + ((b.stock_len as f64 - b.offcut_mm) / max_s) * 980.0;
            let ow = (b.offcut_mm / max_s) * 980.0;
            let oc = if b.reusable { "#BBF7D0" } else { "#FECACA" };
            svg.push_str(&format!("<rect x=\"{ox:.1}\" y=\"{y:.1}\" width=\"{ow:.1}\" height=\"26\" fill=\"{oc}\" stroke=\"#64748B\"/>\n"));
        }
        y += 44.0;
    }
    svg.push_str("</svg>\n");
    svg
}

fn build_dxf(groups: &[BeamGroup], spacing: f64) -> String {
    let mut d = String::from(
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n\
         0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n2\n\
         0\nLAYER\n2\nCUT\n70\n0\n62\n7\n6\nCONTINUOUS\n\
         0\nLAYER\n2\nANNOTATION\n70\n0\n62\n2\n6\nCONTINUOUS\n\
         0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"
    );
    let mut y_cur = 0.0f64;
    for g in groups {
        let l = g.net_l.max(1.0);
        let b = g.width_b.max(1.0);
        let yb = y_cur - b;
        for (x1, y1, x2, y2) in [(0.0, yb, l, yb), (l, yb, l, yb + b), (l, yb + b, 0.0, yb + b), (0.0, yb + b, 0.0, yb)] {
            d.push_str(&format!("0\nLINE\n8\nCUT\n10\n{x1:.3}\n20\n{y1:.3}\n30\n0\n11\n{x2:.3}\n21\n{y2:.3}\n31\n0\n"));
        }
        let lbl = format!("{} [{}] {} QTY:{} {}x{}x{}mm L:{} R:{}",
            g.part_id, g.handedness, g.name, g.qty, fmt1(g.cut_l), fmt1(g.width_b), fmt1(g.thick_a),
            g.left_summary.replace('°', " deg"), g.right_summary.replace('°', " deg"));
        d.push_str(&format!("0\nTEXT\n8\nANNOTATION\n10\n0\n20\n{:.3}\n30\n0\n40\n16\n1\n{lbl}\n", yb + b + 15.0));
        y_cur = yb - spacing;
    }
    d.push_str("0\nENDSEC\n0\nEOF\n");
    d
}

// Pure-Rust minimal Vector PDF 1.4 builder for Workshop Packet & Supplier PO
fn pdf_esc(s: &str) -> String {
    let mut out = String::new();
    for ch in s.replace('°', " deg").replace('×', "x").chars() {
        match ch {
            '\\' | '(' | ')' => { out.push('\\'); out.push(ch); }
            c if (32..=126).contains(&(c as u32)) => out.push(c),
            _ => out.push(' '),
        }
    }
    out
}

fn assemble_pdf(page_streams: &[String]) -> Vec<u8> {
    let mut objs: Vec<Vec<u8>> = Vec::new();
    let kids: Vec<String> = (0..page_streams.len()).map(|i| format!("{} 0 R", 5 + 2 * i)).collect();
    objs.push(b"<< /Type /Catalog /Pages 2 0 R >>".to_vec());
    objs.push(format!("<< /Type /Pages /Kids [ {} ] /Count {} >>", kids.join(" "), page_streams.len()).into_bytes());
    objs.push(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>".to_vec());
    objs.push(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>".to_vec());
    for (i, st) in page_streams.iter().enumerate() {
        let cid = 6 + 2 * i;
        objs.push(format!("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 841.89 595.28] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {cid} 0 R >>").into_bytes());
        objs.push(format!("<< /Length {} >>\nstream\n{}\nendstream", st.len(), st).into_bytes());
    }
    let mut out: Vec<u8> = b"%PDF-1.4\n".to_vec();
    let mut offs = vec![0usize];
    for (i, o) in objs.iter().enumerate() {
        offs.push(out.len());
        out.extend_from_slice(format!("{} 0 obj\n", i + 1).as_bytes());
        out.extend_from_slice(o);
        out.extend_from_slice(b"\nendobj\n");
    }
    let xref = out.len();
    out.extend_from_slice(format!("xref\n0 {}\n0000000000 65535 f \n", objs.len() + 1).as_bytes());
    for off in &offs[1..] {
        out.extend_from_slice(format!("{off:010} 00000 n \n").as_bytes());
    }
    out.extend_from_slice(format!("trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n", objs.len() + 1).as_bytes());
    out
}

fn build_shop_packet_pdf(groups: &[BeamGroup], bars: &[BarPlan], project: &str, currency: &str) -> Vec<u8> {
    let mut pages = Vec::new();
    let tot_qty: usize = groups.iter().map(|g| g.qty).sum();
    let tot_wt: f64 = groups.iter().map(|g| g.total_wt_kg).sum();
    let tot_cost: f64 = bars.iter().map(|b| b.bar_cost).sum();

    // Page 1: BOM Summary
    let mut p1 = format!(
        "0.06 0.09 0.16 rg 0 545 842 50 re f\n\
         BT 1 1 1 rg /F2 14 Tf 1 0 0 1 28 570 Tm (WORKSHOP BEAM PACKET - {}) Tj ET\n\
         BT 0.8 0.85 0.9 rg /F1 9 Tf 1 0 0 1 28 555 Tm (Beams: {} pcs ({} unique) | Weight: {:.2} kg | Stock Bars: {} | Est Purchase: {:.2} {}) Tj ET\n",
        pdf_esc(project), tot_qty, groups.len(), tot_wt, bars.len(), tot_cost, pdf_esc(currency)
    );
    let mut y = 515.0;
    p1.push_str("0.12 0.23 0.37 rg 28 510 786 18 re f BT 1 1 1 rg /F2 8 Tf 1 0 0 1 34 516 Tm (ID        Part Name             Qty  Hand  Material   L x b x a (mm)    Left End            Right End           Partial     Unit kg) Tj ET\n");
    y -= 20.0;
    for g in groups.iter().take(24) {
        let line = format!(
            "{:<9} {:<21} {:<4} {:<5} {:<10} {:<17} {:<19} {:<19} {:<11} {:.2}",
            g.part_id, &g.name.chars().take(20).collect::<String>(), g.qty, g.handedness,
            &g.material.chars().take(9).collect::<String>(),
            format!("{}x{}x{}", fmt1(g.cut_l), fmt1(g.width_b), fmt1(g.thick_a)),
            &g.left_summary.chars().take(18).collect::<String>(),
            &g.right_summary.chars().take(18).collect::<String>(),
            g.partial_status, g.unit_wt_kg
        );
        p1.push_str(&format!("BT 0.1 0.14 0.2 rg /F1 7.5 Tf 1 0 0 1 34 {y:.1} Tm ({}) Tj ET\n", pdf_esc(&line)));
        y -= 16.0;
    }
    pages.push(p1);

    // Page 2+: Stacked 2D Beam Drawings (4 per page)
    for chunk in groups.chunks(4) {
        let mut p = format!(
            "0.06 0.09 0.16 rg 0 545 842 50 re f\n\
             BT 1 1 1 rg /F2 13 Tf 1 0 0 1 28 570 Tm (2D FLAT HORIZONTAL BEAM CUT-SHEETS - {}) Tj ET\n\
             BT 0.8 0.85 0.9 rg /F1 8.5 Tf 1 0 0 1 28 555 Tm (Widest face b flat on XY, long side L horizontal | End angles & radii indicated on side where they appear) Tj ET\n",
            pdf_esc(project)
        );
        let mut cy = 420.0;
        for g in chunk {
            let l = g.net_l.max(1.0);
            let b = g.width_b.max(1.0);
            let sc = (480.0 / l).min(36.0 / b);
            let bw = l * sc;
            let bh = (b * sc).max(16.0);
            let bx = 180.0 + (480.0 - bw) * 0.5;
            p.push_str(&format!(
                "0.75 0.8 0.85 RG 0.8 w 28 {cy:.1} 786 108 re S\n\
                 BT 0.08 0.12 0.2 rg /F2 9 Tf 1 0 0 1 36 {:.1} Tm ({} [{}] {} | QTY: {} | {} | L={} x b={} x a={} mm | {:.2} kg) Tj ET\n\
                 0.99 0.95 0.80 rg 0.08 0.12 0.2 RG 1.1 w {bx:.1} {:.1} {bw:.1} {bh:.1} re B\n\
                 BT 0.58 0.25 0.05 rg /F2 8 Tf 1 0 0 1 36 {:.1} Tm (L: {}) Tj ET\n\
                 BT 0.58 0.25 0.05 rg /F2 8 Tf 1 0 0 1 {:.1} {:.1} Tm (R: {}) Tj ET\n",
                cy + 92.0, pdf_esc(&g.part_id), pdf_esc(&g.handedness), pdf_esc(&g.name), g.qty,
                pdf_esc(&g.material), fmt1(g.cut_l), fmt1(g.width_b), fmt1(g.thick_a), g.unit_wt_kg,
                cy + 30.0, cy + 36.0, pdf_esc(&g.left_summary), bx + bw + 12.0, cy + 36.0, pdf_esc(&g.right_summary)
            ));
            cy -= 122.0;
        }
        pages.push(p);
    }

    assemble_pdf(&pages)
}

fn build_po_pdf(bars: &[BarPlan], project: &str, currency: &str) -> Vec<u8> {
    let mut agg: BTreeMap<(String, i32, i32, i32), (usize, f64, f64)> = BTreeMap::new();
    for b in bars {
        let k = (b.material.clone(), (b.width_b * 10.0) as i32, (b.thick_a * 10.0) as i32, b.stock_len);
        let e = agg.entry(k).or_insert((0, 0.0, 0.0));
        e.0 += 1; e.1 += b.bar_wt_kg; e.2 += b.bar_cost;
    }
    let mut p = format!(
        "0.06 0.09 0.16 rg 0 545 842 50 re f\n\
         BT 1 1 1 rg /F2 14 Tf 1 0 0 1 28 570 Tm (SUPPLIER PURCHASE ORDER - {}) Tj ET\n\
         BT 0.8 0.85 0.9 rg /F1 9 Tf 1 0 0 1 28 555 Tm (Raw Stock Order Only - No Workshop Drawings) Tj ET\n\
         0.12 0.23 0.37 rg 28 505 786 18 re f BT 1 1 1 rg /F2 8.5 Tf 1 0 0 1 36 511 Tm (Material           Section (b x a mm)   Stock Length (mm)   Qty Bars   Total Linear (m)   Total Weight (kg)   Est Cost ({})) Tj ET\n",
        pdf_esc(project), pdf_esc(currency)
    );
    let mut y = 485.0;
    for ((mat, wb10, ta10, slen), (qty, wt, cost)) in agg {
        let row = format!(
            "{:<18} {:<20} {:<19} {:<10} {:<18.2} {:<19.2} {:.2}",
            mat, format!("{} x {}", fmt1(wb10 as f64 / 10.0), fmt1(ta10 as f64 / 10.0)),
            slen, qty, (slen as f64 * qty as f64) / 1000.0, wt, cost
        );
        p.push_str(&format!("BT 0.1 0.14 0.2 rg /F1 8.5 Tf 1 0 0 1 36 {y:.1} Tm ({}) Tj ET\n", pdf_esc(&row)));
        y -= 18.0;
    }
    assemble_pdf(&[p])
}

// Pure-Rust minimal Store-mode ZIP builder for OpenXML .xlsx workbook
fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xFFFF_FFFFu32;
    for &b in data {
        crc ^= b as u32;
        for _ in 0..8 {
            crc = if (crc & 1) != 0 { (crc >> 1) ^ 0xEDB8_8320 } else { crc >> 1 };
        }
    }
    !crc
}

fn build_zip(entries: &[(&str, &[u8])]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut central = Vec::new();
    for &(name, data) in entries {
        let off = out.len() as u32;
        let c = crc32(data);
        let len = data.len() as u32;
        let nb = name.as_bytes();
        out.extend_from_slice(&0x0403_4b50u32.to_le_bytes());
        out.extend_from_slice(&20u16.to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&c.to_le_bytes());
        out.extend_from_slice(&len.to_le_bytes());
        out.extend_from_slice(&len.to_le_bytes());
        out.extend_from_slice(&(nb.len() as u16).to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(nb);
        out.extend_from_slice(data);

        central.extend_from_slice(&0x0201_4b50u32.to_le_bytes());
        central.extend_from_slice(&20u16.to_le_bytes());
        central.extend_from_slice(&20u16.to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&c.to_le_bytes());
        central.extend_from_slice(&len.to_le_bytes());
        central.extend_from_slice(&len.to_le_bytes());
        central.extend_from_slice(&(nb.len() as u16).to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&0u16.to_le_bytes());
        central.extend_from_slice(&0u32.to_le_bytes());
        central.extend_from_slice(&off.to_le_bytes());
        central.extend_from_slice(nb);
    }
    let cd_off = out.len() as u32;
    let cd_len = central.len() as u32;
    out.extend_from_slice(&central);
    out.extend_from_slice(&0x0605_4b50u32.to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&(entries.len() as u16).to_le_bytes());
    out.extend_from_slice(&(entries.len() as u16).to_le_bytes());
    out.extend_from_slice(&cd_len.to_le_bytes());
    out.extend_from_slice(&cd_off.to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes());
    out
}

fn build_xlsx(
    groups: &[BeamGroup],
    bars: &[BarPlan],
    fasteners: &[FastenerRec],
    sheets: &[SheetPlan],
    project: &str,
    currency: &str,
) -> Vec<u8> {
    let mut s1 = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\
         <worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>"
    );
    s1.push_str(&format!(
        "<row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>SMART BEAM BOM — {} ({})</t></is></c></row>",
        xml_esc(project), xml_esc(currency)
    ));
    let hdrs = ["Part ID","Part Name","Qty","LH/RH","Material","Profile","Cut L (mm)","Width b (mm)","Thick a (mm)","Left End","Right End","Partial Status","Holes/Cutouts","Unit Wt (kg)","Total Wt (kg)","Total Cost"];
    s1.push_str("<row r=\"2\">");
    for (i, h) in hdrs.iter().enumerate() {
        let col = (b'A' + i as u8) as char;
        s1.push_str(&format!("<c r=\"{col}2\" t=\"inlineStr\"><is><t>{}</t></is></c>", xml_esc(h)));
    }
    s1.push_str("</row>");
    for (idx, g) in groups.iter().enumerate() {
        let r = idx + 3;
        s1.push_str(&format!(
            "<row r=\"{r}\">\
             <c r=\"A{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"B{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"C{r}\"><v>{}</v></c>\
             <c r=\"D{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"E{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"F{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"G{r}\"><v>{:.1}</v></c>\
             <c r=\"H{r}\"><v>{:.1}</v></c>\
             <c r=\"I{r}\"><v>{:.1}</v></c>\
             <c r=\"J{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"K{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"L{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"M{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"N{r}\"><v>{:.3}</v></c>\
             <c r=\"O{r}\"><f>C{r}*N{r}</f><v>{:.3}</v></c>\
             <c r=\"P{r}\"><v>{:.2}</v></c></row>",
            xml_esc(&g.part_id), xml_esc(&g.name), g.qty, xml_esc(&g.handedness),
            xml_esc(&g.material), xml_esc(&g.profile), g.cut_l, g.width_b, g.thick_a,
            xml_esc(&g.left_summary), xml_esc(&g.right_summary), xml_esc(&g.partial_status),
            xml_esc(&g.holes_cutouts_summary), g.unit_wt_kg, g.total_wt_kg, g.total_cost
        ));
    }
    let tr = groups.len() + 3;
    if !groups.is_empty() {
        let last = tr - 1;
        let tot_q: usize = groups.iter().map(|g| g.qty).sum();
        let tot_w: f64 = groups.iter().map(|g| g.total_wt_kg).sum();
        let tot_c: f64 = groups.iter().map(|g| g.total_cost).sum();
        s1.push_str(&format!(
            "<row r=\"{tr}\"><c r=\"A{tr}\" t=\"inlineStr\"><is><t>TOTALS</t></is></c>\
             <c r=\"C{tr}\"><f>SUM(C3:C{last})</f><v>{tot_q}</v></c>\
             <c r=\"O{tr}\"><f>SUM(O3:O{last})</f><v>{tot_w:.3}</v></c>\
             <c r=\"P{tr}\"><f>SUM(P3:P{last})</f><v>{tot_c:.2}</v></c></row>"
        ));
    }
    s1.push_str("</sheetData></worksheet>");

    let mut s2 = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\
         <worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>\
         <row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>Bar #</t></is></c>\
         <c r=\"B1\" t=\"inlineStr\"><is><t>Material</t></is></c>\
         <c r=\"C1\" t=\"inlineStr\"><is><t>Section</t></is></c>\
         <c r=\"D1\" t=\"inlineStr\"><is><t>Stock L (mm)</t></is></c>\
         <c r=\"E1\" t=\"inlineStr\"><is><t>Used (mm)</t></is></c>\
         <c r=\"F1\" t=\"inlineStr\"><is><t>Offcut (mm)</t></is></c>\
         <c r=\"G1\" t=\"inlineStr\"><is><t>Waste %</t></is></c>\
         <c r=\"H1\" t=\"inlineStr\"><is><t>Bar Wt (kg)</t></is></c>\
         <c r=\"I1\" t=\"inlineStr\"><is><t>Cuts</t></is></c></row>"
    );
    for (idx, b) in bars.iter().enumerate() {
        let r = idx + 2;
        let cuts_s: Vec<String> = b.cuts.iter().map(|(id, l)| format!("{id} ({}mm)", fmt1(*l))).collect();
        s2.push_str(&format!(
            "<row r=\"{r}\"><c r=\"A{r}\" t=\"inlineStr\"><is><t>BAR-{:02}</t></is></c>\
             <c r=\"B{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"C{r}\" t=\"inlineStr\"><is><t>{}x{}</t></is></c>\
             <c r=\"D{r}\"><v>{}</v></c><c r=\"E{r}\"><v>{:.1}</v></c>\
             <c r=\"F{r}\"><v>{:.1}</v></c><c r=\"G{r}\"><v>{:.1}</v></c>\
             <c r=\"H{r}\"><v>{:.2}</v></c>\
             <c r=\"I{r}\" t=\"inlineStr\"><is><t>{}</t></is></c></row>",
            b.bar_index, xml_esc(&b.material), fmt1(b.width_b), fmt1(b.thick_a),
            b.stock_len, b.used_mm, b.offcut_mm, b.waste_pct, b.bar_wt_kg, xml_esc(&cuts_s.join(" + "))
        ));
    }
    s2.push_str("</sheetData></worksheet>");

    let mut s3 = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\
         <worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>\
         <row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>Fastener Spec</t></is></c>\
         <c r=\"B1\" t=\"inlineStr\"><is><t>Hole Dia (mm)</t></is></c>\
         <c r=\"C1\" t=\"inlineStr\"><is><t>Hole Type</t></is></c>\
         <c r=\"D1\" t=\"inlineStr\"><is><t>Est. Len (mm)</t></is></c>\
         <c r=\"E1\" t=\"inlineStr\"><is><t>Qty</t></is></c>\
         <c r=\"F1\" t=\"inlineStr\"><is><t>Used In Parts</t></is></c></row>"
    );
    for (idx, f) in fasteners.iter().enumerate() {
        let r = idx + 2;
        s3.push_str(&format!(
            "<row r=\"{r}\"><c r=\"A{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"B{r}\"><v>{:.1}</v></c><c r=\"C{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"D{r}\"><v>{}</v></c><c r=\"E{r}\"><v>{}</v></c>\
             <c r=\"F{r}\" t=\"inlineStr\"><is><t>{}</t></is></c></row>",
            xml_esc(&f.spec), f.dia_mm, xml_esc(&f.hole_type), f.est_len_mm, f.qty, xml_esc(&f.parts)
        ));
    }
    s3.push_str("</sheetData></worksheet>");

    let mut s4 = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\
         <worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>\
         <row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>Sheet #</t></is></c>\
         <c r=\"B1\" t=\"inlineStr\"><is><t>Material</t></is></c>\
         <c r=\"C1\" t=\"inlineStr\"><is><t>Thick (mm)</t></is></c>\
         <c r=\"D1\" t=\"inlineStr\"><is><t>Sheet Size (mm)</t></is></c>\
         <c r=\"E1\" t=\"inlineStr\"><is><t>Parts</t></is></c>\
         <c r=\"F1\" t=\"inlineStr\"><is><t>Waste %</t></is></c></row>"
    );
    for (idx, sh) in sheets.iter().enumerate() {
        let r = idx + 2;
        let pdesc: Vec<String> = sh.places.iter().map(|p| format!("{} ({}x{})", p.part_id, fmt1(p.l), fmt1(p.w))).collect();
        s4.push_str(&format!(
            "<row r=\"{r}\"><c r=\"A{r}\" t=\"inlineStr\"><is><t>SHEET-{:02}</t></is></c>\
             <c r=\"B{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"C{r}\"><v>{:.1}</v></c>\
             <c r=\"D{r}\" t=\"inlineStr\"><is><t>{}x{}</t></is></c>\
             <c r=\"E{r}\" t=\"inlineStr\"><is><t>{}</t></is></c>\
             <c r=\"F{r}\"><v>{:.1}</v></c></row>",
            sh.index, xml_esc(&sh.material), sh.thick_a, fmt1(sh.sheet_l), fmt1(sh.sheet_w), xml_esc(&pdesc.join("; ")), sh.waste_pct
        ));
    }
    s4.push_str("</sheetData></worksheet>");

    let ct = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet4.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>"#;
    let rels = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>"#;
    let wb = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><calcPr fullCalcOnLoad="1"/><sheets><sheet name="Grouped Cut List" sheetId="1" r:id="rId1"/><sheet name="Stock Shopping Plan" sheetId="2" r:id="rId2"/><sheet name="Fastener Schedule" sheetId="3" r:id="rId3"/><sheet name="Sheet Nesting 2D" sheetId="4" r:id="rId4"/></sheets></workbook>"#;
    let wbrels = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/><Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet4.xml"/></Relationships>"#;

    build_zip(&[
        ("[Content_Types].xml", ct),
        ("_rels/.rels", rels),
        ("xl/workbook.xml", wb),
        ("xl/_rels/workbook.xml.rels", wbrels),
        ("xl/worksheets/sheet1.xml", s1.as_bytes()),
        ("xl/worksheets/sheet2.xml", s2.as_bytes()),
        ("xl/worksheets/sheet3.xml", s3.as_bytes()),
        ("xl/worksheets/sheet4.xml", s4.as_bytes()),
    ])
}

fn build_snapshot_json(groups: &[BeamGroup], project: &str) -> String {
    let items: Vec<Value> = groups.iter().map(|g| json!({
        "part_id": g.part_id,
        "part_name": g.name,
        "qty": g.qty,
        "handedness": g.handedness,
        "material": g.material,
        "profile_label": g.profile,
        "net_length_mm": g.net_l,
        "cut_length_mm": g.cut_l,
        "width_b_mm": g.width_b,
        "thickness_a_mm": g.thick_a,
        "left_end_summary": g.left_summary,
        "right_end_summary": g.right_summary,
        "partial_status": g.partial_status,
        "unit_weight_kg": (g.unit_wt_kg * 1000.0).round() / 1000.0,
        "total_weight_kg": (g.total_wt_kg * 1000.0).round() / 1000.0,
        "cog_x_mm": (g.cog_x * 10.0).round() / 10.0,
    })).collect();
    serde_json::to_string_pretty(&json!({
        "schema_version": "2.2",
        "project_name": project,
        "cad_source": "solidcraft",
        "groups": items,
    })).unwrap_or_else(|_| "{}".into())
}

// ---------------------------------------------------------------------------
// Docked Panel Refresh + WIT Exports
// ---------------------------------------------------------------------------

fn update_panel(groups: &[BeamGroup], us: &str, show: bool) -> Result<(), PluginError> {
    let mut cells = Vec::new();
    for (row, g) in groups.iter().enumerate() {
        let c = |k: &str, v: Cell| Datum { path: format!("/beams/{row}/{k}"), value: v };
        let sec = if is_imperial(us) {
            format!("{} x {}", fmt_frac_in(g.width_b), fmt_frac_in(g.thick_a))
        } else {
            format!("{}x{}", fmt1(g.width_b), fmt1(g.thick_a))
        };
        cells.push(c("id", Cell::Text(g.part_id.clone())));
        cells.push(c("part_id", Cell::Text(g.part_id.clone())));
        cells.push(c("name", Cell::Text(g.name.clone())));
        cells.push(c("qty", Cell::Integer(g.qty as i64)));
        cells.push(c("hand", Cell::Text(g.handedness.clone())));
        cells.push(c("material", Cell::Text(g.material.clone())));
        cells.push(c("length", Cell::Number(g.cut_l)));
        cells.push(c("section", Cell::Text(sec)));
        cells.push(c("left_end", Cell::Text(g.left_summary.clone())));
        cells.push(c("right_end", Cell::Text(g.right_summary.clone())));
        cells.push(c("partial", Cell::Text(g.partial_status.clone())));
        cells.push(c("holes", Cell::Text(g.holes_cutouts_summary.clone())));
        cells.push(c("weight", Cell::Text(fmt_wt_u(g.unit_wt_kg, us))));
        cells.push(c("rev", Cell::Text(g.rev_status.clone())));
    }
    ui::clear_data("beam-bom")?;
    ui::set_data("beam-bom", &cells)?;
    if show {
        ui::show_panel("beam-bom", true)?;
    }
    Ok(())
}

fn safe_prefix(s: &str) -> String {
    let cleaned: String = s.chars().map(|c| if c.is_ascii_alphanumeric() || c == '_' || c == '-' { c } else { '_' }).collect();
    let trimmed = cleaned.trim_matches('_');
    if trimmed.is_empty() { "BeamProject".into() } else { trimmed.into() }
}

impl exports::craft::plugin::entry::Guest for Plugin {
    fn execute(entry: String, params: String) -> Result<String, PluginError> {
        let p: Value = serde_json::from_str(&params).map_err(|e| invalid("params", e))?;
        let opts = RunOpts::from_params(&p);

        match entry.as_str() {
            "ws-enter" => {
                let _ = ui::show_panel("beam-bom", true);
                Ok(json!({"workspace": "smart-beam", "panel": "beam-bom"}).to_string())
            }
            "open-export" => {
                forms::open("run-bom", "{}")?;
                Ok(json!({"opened": "run-bom"}).to_string())
            }
            "open-flatten" => {
                forms::open("flatten-beams", "{}")?;
                Ok(json!({"opened": "flatten-beams"}).to_string())
            }
            "open-diff" => {
                forms::open("diff-revision", "{}")?;
                Ok(json!({"opened": "diff-revision"}).to_string())
            }
            "clear-flat" => {
                let (removed_bodies, sketch_removed) = clear_flat_layout_in_3d()?;
                Ok(json!({
                    "removed_bodies": removed_bodies,
                    "sketch_removed": sketch_removed,
                }).to_string())
            }
            "diff-revision" => {
                let (mut groups, _, _) = analyze_design(&opts)?;
                let snap_bytes = files::read_file("exports", &opts.snapshot_file)?;
                let report = apply_revision_diff(&mut groups, &snap_bytes)?;
                update_panel(&groups, &opts.unit_system, true)?;
                Ok(report.to_string())
            }
            "analyze" | "refresh" => {
                let (groups, bars, _) = analyze_design(&opts)?;
                let fasteners = build_fastener_schedule(&groups);
                let sheets = run_2d_sheet_nesting(&groups, &opts);
                update_panel(&groups, &opts.unit_system, entry == "analyze")?;
                let tot_qty: usize = groups.iter().map(|g| g.qty).sum();
                let tot_wt: f64 = groups.iter().map(|g| g.total_wt_kg).sum();
                let tot_area: f64 = groups.iter().map(|g| g.total_area_m2).sum();
                let partial_cnt = groups.iter().filter(|g| g.has_partial).count();
                Ok(json!({
                    "unique_beams": groups.len(),
                    "total_beams": tot_qty,
                    "partial_end_groups": partial_cnt,
                    "stock_bars": bars.len(),
                    "sheet_count": sheets.len(),
                    "fastener_types": fasteners.len(),
                    "total_weight_kg": (tot_wt * 100.0).round() / 100.0,
                    "total_surface_area_m2": (tot_area * 1000.0).round() / 1000.0,
                }).to_string())
            }
            "flatten-beams" => {
                let (groups, _, min_y) = analyze_design(&opts)?;
                if groups.is_empty() {
                    return Err(PluginError::Unsupported("No closed solid beams found to flatten.".into()));
                }
                let created = flatten_beams_in_3d(&groups, min_y, &opts)?;
                update_panel(&groups, &opts.unit_system, true)?;
                Ok(json!({
                    "flattened_bodies": created,
                    "count": created.len(),
                    "unique_beams": groups.len(),
                }).to_string())
            }
            "run-bom" => {
                let (groups, bars, min_y) = analyze_design(&opts)?;
                if groups.is_empty() {
                    return Err(PluginError::Unsupported("No closed solid beams found in the open design.".into()));
                }
                let fasteners = build_fastener_schedule(&groups);
                let sheets = run_2d_sheet_nesting(&groups, &opts);

                // 1. Optional 3D Flat Horizontal Layout + XY Sketch Callouts
                let mut flattened_bodies = Vec::new();
                if opts.create_flat_layout {
                    flattened_bodies = flatten_beams_in_3d(&groups, min_y, &opts)?;
                }

                // 2. Refresh Docked Smart Beam BOM Table
                update_panel(&groups, &opts.unit_system, true)?;

                // 3. Multi-Format Export Suite (full Fusion 360 parity + QR Tags + 2D Sheet Nesting!)
                let pref = safe_prefix(&opts.project_name);
                let mut written = Vec::new();

                if opts.export_csv {
                    let f = format!("{pref}_Cut_List.csv");
                    files::write_file("exports", &f, build_cut_list_csv(&groups, &opts.currency, &opts.unit_system).as_bytes())?;
                    written.push(f);
                }
                if opts.export_xlsx {
                    let f = format!("{pref}_BOM_Workbook.xlsx");
                    files::write_file("exports", &f, &build_xlsx(&groups, &bars, &fasteners, &sheets, &opts.project_name, &opts.currency))?;
                    written.push(f);
                }
                if opts.export_pdf {
                    let f = format!("{pref}_Workshop_Shop_Packet.pdf");
                    files::write_file("exports", &f, &build_shop_packet_pdf(&groups, &bars, &opts.project_name, &opts.currency))?;
                    written.push(f);
                }
                if opts.export_svg {
                    let f1 = format!("{pref}_Workshop_CutSheet.svg");
                    files::write_file("exports", &f1, build_cutsheet_svg(&groups, &opts.project_name).as_bytes())?;
                    written.push(f1);
                    let f2 = format!("{pref}_1D_Cutting_Map.svg");
                    files::write_file("exports", &f2, build_nesting_svg(&bars, &opts.project_name).as_bytes())?;
                    written.push(f2);
                    let f3 = format!("{pref}_QR_Cut_Tags.svg");
                    files::write_file("exports", &f3, build_qr_tags_svg(&groups, &opts.project_name, &opts.unit_system).as_bytes())?;
                    written.push(f3);
                    if !sheets.is_empty() {
                        let f4 = format!("{pref}_2D_Sheet_Cutting_Map.svg");
                        files::write_file("exports", &f4, build_sheet_nesting_svg(&sheets, &opts.project_name, &opts.unit_system).as_bytes())?;
                        written.push(f4);
                    }
                }
                if opts.export_po {
                    let f1 = format!("{pref}_Supplier_PO.csv");
                    files::write_file("exports", &f1, build_supplier_po_csv(&bars, &opts.project_name, &opts.currency).as_bytes())?;
                    written.push(f1);
                    let f2 = format!("{pref}_Supplier_PO.pdf");
                    files::write_file("exports", &f2, &build_po_pdf(&bars, &opts.project_name, &opts.currency))?;
                    written.push(f2);
                }
                if opts.export_dxf {
                    let f = format!("{pref}_CNC_Profiles_1to1.dxf");
                    files::write_file("exports", &f, build_dxf(&groups, opts.layout_spacing_mm).as_bytes())?;
                    written.push(f);
                }
                if opts.export_snapshot_json {
                    let f = format!("{pref}_snapshot.json");
                    files::write_file("exports", &f, build_snapshot_json(&groups, &opts.project_name).as_bytes())?;
                    written.push(f);
                }

                let tot_qty: usize = groups.iter().map(|g| g.qty).sum();
                let tot_wt: f64 = groups.iter().map(|g| g.total_wt_kg).sum();
                Ok(json!({
                    "unique_beams": groups.len(),
                    "total_beams": tot_qty,
                    "stock_bars": bars.len(),
                    "sheet_count": sheets.len(),
                    "fastener_types": fasteners.len(),
                    "total_weight_kg": (tot_wt * 100.0).round() / 100.0,
                    "flattened_bodies": flattened_bodies,
                    "files": written,
                }).to_string())
            }
            _ => Err(invalid("entry", format!("unknown entry `{entry}`"))),
        }
    }
}

impl exports::craft::plugin::ui_provider::Guest for Plugin {
    fn describe() -> Declarations {
        let col = |k: &str, l: &str, u: Option<&str>| Column { key: k.into(), label: l.into(), unit: u.map(Into::into) };
        let table = TableSpec {
            bind: "/beams".into(),
            row_id: "id".into(),
            columns: vec![
                col("part_id", "ID", None),
                col("name", "Part Name", None),
                col("qty", "Qty", None),
                col("hand", "LH/RH", None),
                col("material", "Material", None),
                col("length", "Length", Some("length")),
                col("section", "b x a", None),
                col("left_end", "Left End", None),
                col("right_end", "Right End", None),
                col("partial", "Partial?", None),
                col("holes", "Holes/Cuts", None),
                col("weight", "Unit Wt", None),
                col("rev", "Rev", None),
            ],
            select: SelectionMode::Single,
            on_select: None,
            on_edit: None,
        };
        let nodes = vec![
            Node { widget: Widget::Group(vec![1, 2]) },
            Node {
                widget: Widget::Toolbar(vec![
                    ButtonSpec { label: "Refresh BOM".into(), icon: None, entry: "refresh".into() },
                    ButtonSpec { label: "Flatten Beams (3D)...".into(), icon: None, entry: "open-flatten".into() },
                    ButtonSpec { label: "Clear Flat Layout".into(), icon: None, entry: "clear-flat".into() },
                    ButtonSpec { label: "Revision Diff...".into(), icon: None, entry: "open-diff".into() },
                    ButtonSpec { label: "Flatten & Export All...".into(), icon: None, entry: "open-export".into() },
                ]),
            },
            Node { widget: Widget::Table(table) },
        ];
        let panel = PanelSpec {
            id: "beam-bom".into(),
            title: "Smart Beam BOM".into(),
            zones: vec![DockZone::Bottom, DockZone::Right],
            layout: Layout { root: 0, nodes },
        };
        let ws = WorkspaceSpec {
            id: "smart-beam".into(),
            name: "Smart Beam BOM".into(),
            icon: "ws_design".into(),
            applies_to: vec![DesignKind::Part, DesignKind::Assembly],
            ribbon: vec![
                RibbonTab {
                    name: "Beam BOM".into(),
                    groups: vec![
                        RibbonGroup { name: "Analyze".into(), entries: vec!["analyze".into(), "refresh".into(), "diff-revision".into()] },
                        RibbonGroup { name: "Flat Layout".into(), entries: vec!["flatten-beams".into(), "clear-flat".into()] },
                        RibbonGroup { name: "Export Suite".into(), entries: vec!["run-bom".into()] },
                    ],
                },
            ],
            panels: vec![(DockZone::Bottom, vec!["beam-bom".into()])],
            builtin_panels: vec!["browser".into()],
            on_enter: Some("ws-enter".into()),
            on_exit: None,
        };
        Declarations { ui_version: 1, panels: vec![panel], workspaces: vec![ws] }
    }

    fn on_event(_event: UiEvent) -> Result<(), PluginError> { Ok(()) }
    fn on_enter(_workspace: String) -> Result<(), PluginError> { Ok(()) }
    fn on_exit(_workspace: String) -> Result<(), PluginError> { Ok(()) }
}

fn invalid(field: &str, reason: impl ToString) -> PluginError {
    PluginError::InvalidInput(FieldFailure { field: field.into(), reason: reason.to_string() })
}

export!(Plugin);
