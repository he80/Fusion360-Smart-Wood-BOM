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
    self, ButtonSpec, Column, Declarations, DockZone, Layout, Node, PanelSpec, SelectionMode,
    TableSpec, UiEvent, Widget,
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

// ---------------------------------------------------------------------------
// Options (1-to-1 Parity with Fusion 360 Add-In Dialog)
// ---------------------------------------------------------------------------

struct RunOpts {
    project_name: String,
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
    pine_price: f64,
    steel_price: f64,
    aluminum_price: f64,
}

impl RunOpts {
    fn from_params(p: &Value) -> Self {
        Self {
            project_name: p["project_name"].as_str().unwrap_or("BeamProject").trim().to_string(),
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
    for ((mat, wb10, ta10, _prof), mut items) in sec_cuts {
        let wb = wb10 as f64 / 10.0;
        let ta = ta10 as f64 / 10.0;
        let spec = resolve_material(&mat, opts);
        let max_stock = *spec.stock_lengths.last().unwrap_or(&6000);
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
            for &s in spec.stock_lengths {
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

// ---------------------------------------------------------------------------
// Exporters (CSV, XLSX, SVG, DXF, Pure-Rust Multi-Page Vector PDF, Snapshot JSON)
// ---------------------------------------------------------------------------

fn xml_esc(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;")
}

fn build_cut_list_csv(groups: &[BeamGroup], currency: &str) -> String {
    let mut out = format!(
        "\u{FEFF}Part ID,Part Name,Qty,LH/RH,Material,Profile,Net L (mm),Cut L (mm),Width b (mm),Thick a (mm),Left End,Right End,Partial Status,Unit Weight (kg),Total Weight (kg),CoG X (mm),Surface Area (m2),Total Cost ({currency})\n"
    );
    for g in groups {
        out.push_str(&format!(
            "\"{}\",\"{}\",{},\"{}\",\"{}\",\"{}\",{:.1},{:.1},{:.1},{:.1},\"{}\",\"{}\",\"{}\",{:.3},{:.3},{:.1},{:.4},{:.2}\n",
            g.part_id, g.name, g.qty, g.handedness, g.material, g.profile,
            g.net_l, g.cut_l, g.width_b, g.thick_a,
            g.left_summary, g.right_summary, g.partial_status,
            g.unit_wt_kg, g.total_wt_kg, g.cog_x, g.total_area_m2, g.total_cost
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

fn build_xlsx(groups: &[BeamGroup], bars: &[BarPlan], project: &str, currency: &str) -> Vec<u8> {
    let mut s1 = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\
         <worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>"
    );
    s1.push_str(&format!(
        "<row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>SMART BEAM BOM — {} ({})</t></is></c></row>",
        xml_esc(project), xml_esc(currency)
    ));
    let hdrs = ["Part ID","Part Name","Qty","LH/RH","Material","Profile","Cut L (mm)","Width b (mm)","Thick a (mm)","Left End","Right End","Partial Status","Unit Wt (kg)","Total Wt (kg)","Total Cost"];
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
             <c r=\"M{r}\"><v>{:.3}</v></c>\
             <c r=\"N{r}\"><f>C{r}*M{r}</f><v>{:.3}</v></c>\
             <c r=\"O{r}\"><v>{:.2}</v></c></row>",
            xml_esc(&g.part_id), xml_esc(&g.name), g.qty, xml_esc(&g.handedness),
            xml_esc(&g.material), xml_esc(&g.profile), g.cut_l, g.width_b, g.thick_a,
            xml_esc(&g.left_summary), xml_esc(&g.right_summary), xml_esc(&g.partial_status),
            g.unit_wt_kg, g.total_wt_kg, g.total_cost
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
             <c r=\"N{tr}\"><f>SUM(N3:N{last})</f><v>{tot_w:.3}</v></c>\
             <c r=\"O{tr}\"><f>SUM(O3:O{last})</f><v>{tot_c:.2}</v></c></row>"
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

    let ct = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>"#;
    let rels = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>"#;
    let wb = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><calcPr fullCalcOnLoad="1"/><sheets><sheet name="Grouped Cut List" sheetId="1" r:id="rId1"/><sheet name="Stock Shopping Plan" sheetId="2" r:id="rId2"/></sheets></workbook>"#;
    let wbrels = br#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/></Relationships>"#;

    build_zip(&[
        ("[Content_Types].xml", ct),
        ("_rels/.rels", rels),
        ("xl/workbook.xml", wb),
        ("xl/_rels/workbook.xml.rels", wbrels),
        ("xl/worksheets/sheet1.xml", s1.as_bytes()),
        ("xl/worksheets/sheet2.xml", s2.as_bytes()),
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

fn update_panel(groups: &[BeamGroup], show: bool) -> Result<(), PluginError> {
    let mut cells = Vec::new();
    for (row, g) in groups.iter().enumerate() {
        let c = |k: &str, v: Cell| Datum { path: format!("/beams/{row}/{k}"), value: v };
        cells.push(c("id", Cell::Text(g.part_id.clone())));
        cells.push(c("part_id", Cell::Text(g.part_id.clone())));
        cells.push(c("name", Cell::Text(g.name.clone())));
        cells.push(c("qty", Cell::Integer(g.qty as i64)));
        cells.push(c("hand", Cell::Text(g.handedness.clone())));
        cells.push(c("material", Cell::Text(g.material.clone())));
        cells.push(c("length", Cell::Number(g.cut_l)));
        cells.push(c("section", Cell::Text(format!("{}x{}", fmt1(g.width_b), fmt1(g.thick_a)))));
        cells.push(c("left_end", Cell::Text(g.left_summary.clone())));
        cells.push(c("right_end", Cell::Text(g.right_summary.clone())));
        cells.push(c("partial", Cell::Text(g.partial_status.clone())));
        cells.push(c("weight", Cell::Text(format!("{:.2}", g.unit_wt_kg))));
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
            "open-export" => {
                forms::open("run-bom", "{}")?;
                Ok(json!({"opened": "run-bom"}).to_string())
            }
            "open-flatten" => {
                forms::open("flatten-beams", "{}")?;
                Ok(json!({"opened": "flatten-beams"}).to_string())
            }
            "analyze" | "refresh" => {
                let (groups, bars, _) = analyze_design(&opts)?;
                update_panel(&groups, entry == "analyze")?;
                let tot_qty: usize = groups.iter().map(|g| g.qty).sum();
                let tot_wt: f64 = groups.iter().map(|g| g.total_wt_kg).sum();
                let tot_area: f64 = groups.iter().map(|g| g.total_area_m2).sum();
                let partial_cnt = groups.iter().filter(|g| g.has_partial).count();
                Ok(json!({
                    "unique_beams": groups.len(),
                    "total_beams": tot_qty,
                    "partial_end_groups": partial_cnt,
                    "stock_bars": bars.len(),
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
                update_panel(&groups, true)?;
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

                // 1. Optional 3D Flat Horizontal Layout + XY Sketch Callouts
                let mut flattened_bodies = Vec::new();
                if opts.create_flat_layout {
                    flattened_bodies = flatten_beams_in_3d(&groups, min_y, &opts)?;
                }

                // 2. Refresh Docked Smart Beam BOM Table
                update_panel(&groups, true)?;

                // 3. Multi-Format Export Suite (all toggles match Fusion 360 dialog!)
                let pref = safe_prefix(&opts.project_name);
                let mut written = Vec::new();

                if opts.export_csv {
                    let f = format!("{pref}_Cut_List.csv");
                    files::write_file("exports", &f, build_cut_list_csv(&groups, &opts.currency).as_bytes())?;
                    written.push(f);
                }
                if opts.export_xlsx {
                    let f = format!("{pref}_BOM_Workbook.xlsx");
                    files::write_file("exports", &f, &build_xlsx(&groups, &bars, &opts.project_name, &opts.currency))?;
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
                col("section", "b x a (mm)", None),
                col("left_end", "Left End", None),
                col("right_end", "Right End", None),
                col("partial", "Partial?", None),
                col("weight", "Unit kg", None),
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
                    ButtonSpec { label: "Flatten & Export All (Excel/PDF/SVG/DXF)...".into(), icon: None, entry: "open-export".into() },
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
        Declarations { ui_version: 1, panels: vec![panel], workspaces: vec![] }
    }

    fn on_event(_event: UiEvent) -> Result<(), PluginError> { Ok(()) }
    fn on_enter(_workspace: String) -> Result<(), PluginError> { Ok(()) }
    fn on_exit(_workspace: String) -> Result<(), PluginError> { Ok(()) }
}

fn invalid(field: &str, reason: impl ToString) -> PluginError {
    PluginError::InvalidInput(FieldFailure { field: field.into(), reason: reason.to_string() })
}

export!(Plugin);
