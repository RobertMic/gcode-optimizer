//! Turns an interpreted, timed program into metrics: time breakdowns, the physical lower bound,
//! flow utilisation, limit violations and (optionally) deposition checks.

use crate::config::Limits;
use crate::machine::{interpret, Event, InterpOptions, MoveKind, Program, Section};
use crate::planner::{plan, Model, Thermal, Timing};
use crate::raster::{rasterize, BBox, Grid, RasterOptions, RasterStats};
use serde::Serialize;
use std::collections::BTreeMap;

#[derive(Debug, Clone)]
pub struct AnalyzeOptions {
    pub model: Model,
    pub thermal: Thermal,
    pub interp: InterpOptions,
    pub raster: Option<RasterOptions>,
    /// Use this bounding box for the raster (so two files can be compared cell by cell).
    pub bbox: Option<BBox>,
}

impl Default for AnalyzeOptions {
    fn default() -> Self {
        AnalyzeOptions {
            model: Model::Slicer,
            thermal: Thermal::default(),
            interp: InterpOptions::default(),
            raster: None,
            bbox: None,
        }
    }
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct RoleStat {
    pub time_s: f64,
    pub volume_mm3: f64,
    pub path_mm: f64,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct Floor {
    /// Model volume / max flow: no printer can lay this plastic down faster.
    pub extrusion_s: f64,
    /// Purge volume / max flow.
    pub flush_s: f64,
    /// AMS unload + load time.
    pub filament_swap_s: f64,
    /// Machine start and end G-code as simulated (treated as fixed).
    pub start_end_s: f64,
    pub total_s: f64,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct FlowStat {
    pub extrusion_time_s: f64,
    /// Mean flow while extruding (mm³/s).
    pub mean_flow: f64,
    /// Share of extrusion time spent at ≥ 95 % of the flow cap.
    pub at_cap_frac: f64,
    /// Extrusion time per 10 % band of the flow cap (index 10 = above cap).
    pub hist_s: Vec<f64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Violation {
    pub kind: String,
    pub line: u32,
    pub value: f64,
    pub limit: f64,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct Counts {
    pub layers: u32,
    pub filament_changes: u32,
    pub moves: u64,
    pub retractions: u64,
    pub travel_mm: f64,
    pub extrude_mm: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Report {
    pub model: Model,
    pub total_s: f64,
    pub total_with_heating_s: f64,
    pub heating_wait_s: f64,
    pub sections_s: BTreeMap<String, f64>,
    pub roles: BTreeMap<String, RoleStat>,
    pub travel_s: f64,
    pub retract_wipe_s: f64,
    pub volume_by_tool_mm3: Vec<f64>,
    pub flush_by_tool_mm3: Vec<f64>,
    pub model_volume_mm3: f64,
    pub floor: Floor,
    /// floor.total_s / total_s: 1.0 would mean nothing but the unavoidable.
    pub efficiency: f64,
    pub flow: FlowStat,
    pub counts: Counts,
    pub violation_counts: BTreeMap<String, u64>,
    pub violations: Vec<Violation>,
    /// The worst violation of each kind (`violations` has only the first 200).
    pub worst_violations: BTreeMap<String, Violation>,
    pub layer_times_s: Vec<f64>,
    pub layer_travel_s: Vec<f64>,
    pub raster: Option<RasterStats>,
    pub warnings: Vec<String>,
}

pub struct Analysis {
    pub program: Program,
    pub timing: Timing,
    pub report: Report,
    pub grid: Option<Grid>,
    pub bbox: Option<BBox>,
}

fn grow(v: &mut Vec<f64>, i: usize) -> &mut f64 {
    if v.len() <= i {
        v.resize(i + 1, 0.0);
    }
    &mut v[i]
}

pub fn analyze(text: &str, lim: &Limits, o: &AnalyzeOptions) -> Analysis {
    let prog = interpret(text, lim, &o.interp);
    let timing = plan(&prog, lim, &o.model, Some(&o.thermal));

    let mut sections: BTreeMap<String, f64> = Section::ALL.iter().map(|s| (s.name().to_string(), 0.0)).collect();
    let mut roles: BTreeMap<String, RoleStat> = BTreeMap::new();
    let (mut travel_s, mut retract_s) = (0.0, 0.0);
    let mut vol_tool = Vec::new();
    let mut flush_tool = Vec::new();
    let mut fl = Floor::default();
    let mut flow = FlowStat { hist_s: vec![0.0; 11], ..Default::default() };
    let mut flow_vol = 0.0;
    let mut at_cap = 0.0;
    let mut c = Counts { layers: prog.layer_count, ..Default::default() };
    let mut vcount: BTreeMap<String, u64> = BTreeMap::new();
    let mut viol = Vec::new();
    let worst: std::cell::RefCell<BTreeMap<String, Violation>> = Default::default();
    let mut layer_t = vec![0.0; prog.layer_count as usize + 1];
    let mut layer_tr = vec![0.0; prog.layer_count as usize + 1];
    let push_v = |kind: &str, line: u32, value: f64, limit: f64, v: &mut Vec<Violation>, vc: &mut BTreeMap<String, u64>| {
        *vc.entry(kind.to_string()).or_default() += 1;
        let one = Violation { kind: kind.to_string(), line, value, limit };
        let mut w = worst.borrow_mut();
        if w.get(kind).is_none_or(|b| (value - limit).abs() > (b.value - b.limit).abs()) {
            w.insert(kind.to_string(), one.clone());
        }
        if v.len() < 200 {
            v.push(one);
        }
    };
    let mut lh_seen: Vec<(u32, f64)> = Vec::new();

    // filament before the last change, the one now, and how much of it has been melted since (mm)
    let (mut before, mut tool, mut melted) = (-1i32, -1i32, 0.0f64);
    for (i, ev) in prog.events.iter().enumerate() {
        let d = timing.dur[i];
        *sections.get_mut(ev.section().name()).unwrap() += d + timing.thermal[i];
        match ev {
            Event::Move(m) => {
                c.moves += 1;
                if m.section == Section::Print && (m.layer as usize) < layer_t.len() {
                    layer_t[m.layer as usize] += d;
                    if m.kind != MoveKind::Extrude {
                        layer_tr[m.layer as usize] += d;
                    }
                }
                let area = lim.filament_area(m.tool);
                let q = lim.qmax(m.tool);
                if m.tool != tool {
                    (before, tool, melted) = (tool, m.tool, 0.0);
                }
                match m.kind {
                    MoveKind::Travel => {
                        c.travel_mm += m.xyz_len();
                        if m.section == Section::Print {
                            travel_s += d;
                        }
                    }
                    MoveKind::Retract | MoveKind::Wipe => {
                        if m.kind == MoveKind::Retract {
                            c.retractions += 1;
                        }
                        if m.section == Section::Print {
                            retract_s += d;
                        }
                    }
                    MoveKind::Unretract => {
                        if m.section == Section::Print {
                            retract_s += d;
                        }
                    }
                    MoveKind::Extrude => {}
                }
                let melt_vol = m.melt * area;
                if m.melt > 0.0 {
                    let dist = if m.xyz_len() > 0.0 { m.xyz_len() } else { m.de.abs() };
                    let q_peak = melt_vol / dist * timing.peak[i];
                    // just after a change the nozzle still holds the old filament; Bambu's change script purges the
                    // first 23.7 mm, and a little of what follows, at the old one's speed
                    let changing = matches!(m.section, Section::Flush | Section::ToolChange);
                    let old = changing && before >= 0 && melted < 40.0;
                    let q_max = if old { q.max(lim.qmax(before)) } else { q };
                    if m.section != Section::ToolChange {
                        melted += m.melt;       // (pushing back the filament pulled out before the cut does not count)
                    }
                    if q_peak > q_max * 1.03 && m.section != Section::Start && m.section != Section::End {
                        push_v("flow_above_cap", m.line, q_peak, q_max, &mut viol, &mut vcount);
                    }
                    if m.section == Section::Flush {
                        *grow(&mut flush_tool, m.tool.max(0) as usize) += melt_vol;
                        fl.flush_s += melt_vol / q;
                    }
                }
                if m.kind == MoveKind::Extrude && m.section == Section::Print {
                    let v = m.de * area;
                    *grow(&mut vol_tool, m.tool.max(0) as usize) += v;
                    let r = roles.entry(prog.roles[m.role as usize].clone()).or_default();
                    r.time_s += d;
                    r.volume_mm3 += v;
                    r.path_mm += m.xy_len();
                    c.extrude_mm += m.xy_len();
                    fl.extrusion_s += v / q;
                    flow.extrusion_time_s += d;
                    flow_vol += v;
                    if d > 0.0 {
                        let ratio = v / d / q;
                        let b = ((ratio * 10.0).floor() as usize).min(10);
                        flow.hist_s[b] += d;
                        if ratio >= 0.95 {
                            at_cap += d;
                        }
                    }
                    if m.to[2] < -1e-6 {
                        push_v("z_below_bed", m.line, m.to[2], 0.0, &mut viol, &mut vcount);
                    }
                    let lh = m.layer_height;
                    // not layers, by design: bridges are round strands (height = width), and the prime
                    // tower ends each wipe with one thick bead
                    let role = &prog.roles[m.role as usize];
                    let bridge = role.contains("ridge") || role.contains("rime tower");
                    // (heights in the file are differences of rounded Z values: 0.28 also shows up as 0.280003)
                    if !bridge && (lh < lim.min_layer_height - 1e-4 || lh > lim.max_layer_height + 1e-4)
                        && !lh_seen.iter().any(|&(l, h)| l == m.layer && (h - lh).abs() < 1e-9)
                    {
                        lh_seen.push((m.layer, lh));
                        let bound = if lh > lim.max_layer_height { lim.max_layer_height } else { lim.min_layer_height };
                        push_v("layer_height", m.line, lh, bound, &mut viol, &mut vcount);
                    }
                }
                if m.section == Section::Print || m.section == Section::Flush || m.section == Section::ToolChange {
                    if m.feed > lim.max_speed[0].max(lim.max_speed[1]) * 1.001 && m.kind != MoveKind::Retract && m.kind != MoveKind::Unretract {
                        push_v("feed_clamped_by_firmware", m.line, m.feed, lim.max_speed[0], &mut viol, &mut vcount);
                    }
                    if m.kind == MoveKind::Extrude && m.accel > lim.max_accel_extruding * 1.001 {
                        push_v("accel_clamped_by_firmware", m.line, m.accel, lim.max_accel_extruding, &mut viol, &mut vcount);
                    }
                }
            }
            Event::ToolChange { to, section, .. } => {
                if *to >= 0 && *section != Section::Start {
                    c.filament_changes += 1;
                }
                fl.filament_swap_s += d;
            }
            Event::Temp { line, target, bed, section, tool, .. } => {
                if !*bed && *target > 0.0 && matches!(section, Section::Print | Section::Flush | Section::ToolChange) {
                    let (lo, hi) = lim.temp_range(*tool);
                    if *target < lo - 1e-6 || *target > hi + 1e-6 {
                        push_v("nozzle_temp_out_of_range", *line, *target, if *target > hi { hi } else { lo }, &mut viol, &mut vcount);
                    }
                }
            }
            _ => {}
        }
    }
    fl.start_end_s = sections["start"] + sections["end"];
    // filament swap time is already inside start/end for the swaps that happen there
    let swap_in_body: f64 = prog
        .events
        .iter()
        .enumerate()
        .filter(|(_, e)| matches!(e, Event::ToolChange { section, .. } if *section != Section::Start && *section != Section::End))
        .map(|(i, _)| timing.dur[i])
        .sum();
    fl.filament_swap_s = swap_in_body;
    fl.total_s = fl.extrusion_s + fl.flush_s + fl.filament_swap_s + fl.start_end_s;
    flow.mean_flow = if flow.extrusion_time_s > 0.0 { flow_vol / flow.extrusion_time_s } else { 0.0 };
    flow.at_cap_frac = if flow.extrusion_time_s > 0.0 { at_cap / flow.extrusion_time_s } else { 0.0 };

    let bbox = o.bbox.or_else(|| BBox::of_print(&prog, 3.0));
    let (grid, rstats) = match (&o.raster, bbox) {
        (Some(ro), Some(b)) => {
            let (g, s) = rasterize(&prog, &timing, lim, b, ro);
            (Some(g), Some(s))
        }
        _ => (None, None),
    };
    if let Some(s) = &rstats {
        if s.collision_samples > 0 {
            *vcount.entry("nozzle_collision".into()).or_default() += s.collision_moves;
        }
    }

    let report = Report {
        model: o.model,
        total_s: timing.total,
        total_with_heating_s: timing.total_thermal,
        heating_wait_s: timing.total_thermal - timing.total,
        sections_s: sections,
        roles,
        travel_s,
        retract_wipe_s: retract_s,
        volume_by_tool_mm3: vol_tool.clone(),
        flush_by_tool_mm3: flush_tool,
        model_volume_mm3: vol_tool.iter().sum(),
        efficiency: if timing.total > 0.0 { fl.total_s / timing.total } else { 0.0 },
        floor: fl,
        flow,
        counts: c,
        violation_counts: vcount,
        violations: viol,
        worst_violations: worst.into_inner(),
        layer_times_s: layer_t,
        layer_travel_s: layer_tr,
        raster: rstats,
        warnings: prog.warnings.iter().chain(&lim.differences).cloned().collect(),
    };
    Analysis { program: prog, timing, report, grid, bbox }
}

pub fn hms(s: f64) -> String {
    let s = s.max(0.0).round() as u64;
    if s >= 3600 {
        format!("{}h{:02}m{:02}s", s / 3600, s % 3600 / 60, s % 60)
    } else {
        format!("{}m{:02}s", s / 60, s % 60)
    }
}
