//! The `accurate` mode, second part: how the plastic moves (docs/SIMULATOR_SPEC.md, section 7).
//!
//! 1. Shrinkage. Large blocks for the full print: the layers come in groups, each block cools as the heat calculation says,
//!    and the bond to the plate breaks where the tension is too high. Small blocks near the worst overhangs: each layer
//!    shrinks on the layer below, and the edge goes up.
//! 2. Gravity. Each bead without support is a thin beam with held ends. It has the stiffness of its temperature at the time when
//!    its other end gets support.
//! 3. Force of the nozzle. The plastic in the height map goes up by the calculated movement, then C1 and C2 look again. The
//!    force to push this plastic away acts against the bond to the plate.
//!
//! All results have a low confidence. Not in the model: creep, flow of liquid plastic, plastic that stays bent, the gap
//! between a support and the model (the support is glued), and thin walls in large blocks, which are too stiff in bending.

use crate::checks::{aux_role, moved_hits};
use crate::heat::{height_parts, HeatRisk};
use crate::risks::Confidence;
use crate::solid::{Block, Plate, Solid};
use crate::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::time::Instant;

/// Stiffness of the bond to the plate (N/mm³). Estimate: a bond of 0.9 MPa breaks at 0.045 mm. The bond in materials/ belongs to it.
pub const PLATE: f64 = 20.0;
/// The most large blocks, and the most groups of layers for the full height.
const MOST_BLOCKS: usize = 8000;
const GROUPS: f64 = 24.0;
/// A block with less plastic than this does not count.
const LITTLE: f64 = 0.03;
/// Size of the small blocks (mm), of their area and of the area that gets points for its overhang.
const SMALL: f64 = 0.4;
const AREA: f64 = 12.0;
const TILE: f64 = 6.0;
/// Small blocks: layers below the overhang, and layers from there up.
const BELOW: usize = 4;
const ABOVE: usize = 12;
/// The worst overhangs that get a calculation, and the smallest interesting one (cells of `SMALL`).
const SPOTS: usize = 3;
const FEW: u32 = 10;
/// Limits for a risk (mm). Estimates. Plate: the height that a person can see. Curl: part of the layer height.
pub(crate) const LIFT: f64 = 0.1;
const CURL: f64 = 0.5;
const SAG: f64 = 0.5;
/// When more than this part of the area on the plate is loose, the print is lost: the calculation stops there.
const LOST: f64 = 0.5;
/// mm/s²
const GRAVITY: f64 = 9810.0;

/// The steps that a person can turn off (spec 7.3).
pub const STEPS: [&str; 3] = ["shrinkage", "gravity", "force"];

/// Data of a material. The lists have the form [temperature (°C), value]; between two points the value is on the line.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ShapeData {
    /// 1/°C, below the glass temperature
    pub expansion: f64,
    pub poisson: f64,
    /// MPa
    pub stiffness: Vec<[f64; 2]>,
    pub yield_stress: Vec<[f64; 2]>,
    /// Bond to the plate (MPa), by the temperature of the plate.
    pub plate_bond: Vec<[f64; 2]>,
}

pub fn at(points: &[[f64; 2]], t: f64) -> f64 {
    let k = points.partition_point(|p| p[0] <= t);
    match (k.checked_sub(1).and_then(|k| points.get(k)), points.get(k)) {
        (Some(a), Some(b)) => a[1] + (t - a[0]) / (b[0] - a[0]) * (b[1] - a[1]),
        (Some(p), None) | (None, Some(p)) => p[1],
        _ => 0.0,
    }
}

pub(crate) fn beads(prog: &Program) -> impl Iterator<Item = (usize, &Move)> {
    prog.events.iter().enumerate().filter_map(|(i, e)| match e {
        Event::Move(m) if m.kind == MoveKind::Extrude && m.section == Section::Print && m.de > 0.0 => Some((i, m)),
        _ => None,
    })
}

pub(crate) fn height(m: &Move) -> f64 {
    if m.layer_height > 0.0 { m.layer_height } else { 0.2 }
}

pub(crate) fn width(m: &Move) -> f64 {
    if m.width > 0.0 { m.width } else { 0.42 }
}

/// Points in a bead, at most `step` apart, with the part of the bead that each one has.
fn points(m: &Move, step: f64, mut f: impl FnMut(f64, f64, f64)) {
    let (len, w) = (m.xy_len(), width(m));
    let (nl, nw) = ((len / step).ceil().max(1.0) as usize, (w / step).ceil().max(2.0) as usize);
    let side = if len > 0.0 { [(m.from[1] - m.to[1]) / len, (m.to[0] - m.from[0]) / len] } else { [1.0, 0.0] };
    for k in 0..nl {
        let t = (k as f64 + 0.5) / nl as f64;
        for j in 0..nw {
            let off = ((j as f64 + 0.5) / nw as f64 - 0.5) * w;
            let p = |a: usize| m.from[a] + t * (m.to[a] - m.from[a]) + off * side[a];
            f(p(0), p(1), 1.0 / (nl * nw) as f64);
        }
    }
}

/// The large blocks and the groups of layers. The heat calculation fills `heat`.
pub struct Plan {
    h: [f64; 3],
    cells: [usize; 3],
    corner: [f64; 2],
    blocks: Vec<Block>,
    /// The event after which each group is complete.
    pub ends: Vec<usize>,
    /// Temperature of each block at the end of each group (°C).
    heat: Vec<Vec<f32>>,
}

impl Plan {
    pub fn new(prog: &Program, lim: &Limits) -> Result<Plan, String> {
        // The blocks must end where the plastic ends: the lift at a corner outside the part is too large.
        let none = BBox { x0: f64::MAX, y0: f64::MAX, x1: f64::MIN, y1: f64::MIN };
        let bbox = beads(prog).fold(none, |b, (_, m)| {
            let w = 0.5 * width(m);
            BBox {
                x0: b.x0.min(m.from[0].min(m.to[0]) - w), y0: b.y0.min(m.from[1].min(m.to[1]) - w),
                x1: b.x1.max(m.from[0].max(m.to[0]) + w), y1: b.y1.max(m.from[1].max(m.to[1]) + w),
            }
        });
        if bbox.x1 <= bbox.x0 {
            return Err("the file has no beads".into());
        }
        let (top, layer) = beads(prog).fold((0.0f64, 0.05f64), |a, (_, m)| (a.0.max(m.to[2]), a.1.max(height(m))));
        let hz = layer.max(top / GROUPS);
        let mut hx = f64::max(1.0, hz);
        loop {
            let plan = Plan::of(prog, lim, &bbox, [hx, hx, hz], (top / hz - 1e-6).ceil() as usize);
            if plan.blocks.len() <= MOST_BLOCKS {
                return Ok(plan);
            }
            hx *= (plan.blocks.len() as f64 / MOST_BLOCKS as f64).sqrt().max(1.1);
        }
    }

    /// `most`: the largest size of a block.
    fn of(prog: &Program, lim: &Limits, bbox: &BBox, most: [f64; 3], layers: usize) -> Plan {
        let size = [bbox.x1 - bbox.x0, bbox.y1 - bbox.y0];
        let cells = [(size[0] / most[0]).ceil() as usize, (size[1] / most[1]).ceil() as usize, layers];
        let h = [size[0] / cells[0] as f64, size[1] / cells[1] as f64, most[2]];
        let mut all = vec![(0.0f64, 0.0f64, 0usize); cells.iter().product()];
        let (mut ends, mut now, mut last) = (Vec::new(), None::<usize>, 0);
        for (i, m) in beads(prog) {
            let z = (((m.to[2] - 1e-3) / h[2]).max(0.0) as usize).min(layers - 1);
            // Supports have their own layers: one step down is not a new object.
            if now.is_some_and(|n| z > n || z + 1 < n) {
                ends.push(last);
            }
            if now.is_none_or(|n| z > n || z + 1 < n) {
                now = Some(z);
            }
            last = i;
            let volume = m.de * lim.filament_area(m.tool);
            let bottom = m.to[2] - height(m);
            let parts = height_parts(bottom, m.to[2], h[2]);
            points(m, h[0].min(h[1]) / 2.0, |x, y, part| {
                let (x, y) = ((((x - bbox.x0) / h[0]) as usize).min(cells[0] - 1), (((y - bbox.y0) / h[1]) as usize).min(cells[1] - 1));
                for &(z, high) in parts.iter().filter(|p| p.0 < layers) {
                    let c = &mut all[(z * cells[1] + y) * cells[0] + x];
                    if c.0 == 0.0 {
                        c.2 = ends.len();
                    }
                    c.0 += volume * part * high;
                }
                if bottom < 0.05 {
                    all[y * cells[0] + x].1 += volume * part / height(m);
                }
            });
        }
        ends.push(last);
        let one = h[0] * h[1] * h[2];
        let blocks = all.iter().enumerate().filter(|(_, c)| c.0 / one > LITTLE).map(|(i, c)| Block {
            cell: [i % cells[0], i / cells[0] % cells[1], i / cells[0] / cells[1]],
            fill: (c.0 / one).min(1.0),
            group: c.2,
            foot: c.1.min(h[0] * h[1]),
        });
        Plan { h, cells, corner: [bbox.x0, bbox.y0], blocks: blocks.collect(), ends, heat: Vec::new() }
    }

    /// Keep the temperatures at the end of a group. `temp`: the temperature at a place in mm, if there is plastic.
    pub fn look(&mut self, temp: impl Fn(f64, f64, f64) -> Option<f32>) {
        let group = self.heat.len();
        let mut mean = vec![(0.0f32, 0.0f32); self.cells[2]];
        let mut now: Vec<f32> = self.blocks.iter().map(|b| {
            let (mut sum, mut n) = (0.0, 0.0f32);
            for k in (0..32).filter(|_| b.group <= group) {
                let part = |k: usize, n: f64| (k as f64 + 0.5) / n;
                let x = self.corner[0] + (b.cell[0] as f64 + part(k % 4, 4.0)) * self.h[0];
                let y = self.corner[1] + (b.cell[1] as f64 + part(k / 4 % 4, 4.0)) * self.h[1];
                if let Some(t) = temp(x, y, (b.cell[2] as f64 + part(k / 16, 2.0)) * self.h[2]) {
                    sum += t;
                    n += 1.0;
                }
            }
            mean[b.cell[2]].0 += sum;
            mean[b.cell[2]].1 += n;
            if n > 0.0 { sum / n } else { f32::NAN }
        }).collect();
        for (t, b) in now.iter_mut().zip(&self.blocks).filter(|(t, _)| t.is_nan()) {
            let (sum, n) = mean[b.cell[2]];
            *t = if n > 0.0 { sum / n } else { 0.0 };
        }
        self.heat.push(now);
    }

    pub fn groups(&self) -> usize {
        self.heat.len()
    }
}

/// The movement of small blocks: `lift` has one list for each layer, for the time when the next layer comes.
struct Curl {
    spot: Spot,
    lift: Vec<(f64, Vec<f32>)>,
    most: f64,
    at: [f64; 3],
    /// Layer of that place.
    layer: u32,
}

#[derive(Clone)]
struct Spot {
    event: usize,
    corner: [f64; 2],
    z: f64,
    layer: f64,
    cells: u32,
}

const SIDE: usize = (AREA / SMALL) as usize;

/// What C1 and C2 need to know about the plastic that moved.
pub struct Moved<'a> {
    plan: &'a Plan,
    /// After each group: movement in Z of each node of the grid (mm), NaN where there is no plastic.
    lift: Vec<Vec<f32>>,
    most: Vec<f64>,
    curls: Vec<Curl>,
}

impl Moved<'_> {
    /// Groups that are complete when this event starts.
    fn group(&self, event: usize) -> usize {
        self.plan.ends.partition_point(|e| *e < event).min(self.lift.len())
    }

    /// More than the plastic moves up at this event, at any place (mm).
    pub fn most(&self, event: usize) -> f64 {
        let blocks = self.group(event).checked_sub(1).map_or(0.0, |g| self.most[g]);
        blocks + self.curls.iter().filter(|c| c.spot.event < event).map(|c| c.most).fold(0.0, f64::max)
    }

    /// How much plastic with its top at `z` is higher than in the G-code (mm).
    pub fn lift(&self, event: usize, x: f64, y: f64, z: f64) -> f64 {
        let mut up = 0.0;
        if let Some(g) = self.group(event).checked_sub(1) {
            let (p, size) = (self.plan, self.plan.cells.map(|c| c + 1));
            let k = ((z / p.h[2] - 0.05).ceil().max(0.0) as usize).min(p.cells[2]);
            let (fx, fy) = ((x - p.corner[0]) / p.h[0], (y - p.corner[1]) / p.h[1]);
            let (mut sum, mut weight) = (0.0, 0.0);
            for (dx, dy) in [(0, 0), (1, 0), (0, 1), (1, 1)] {
                let (ix, iy) = (fx.floor() as i64 + dx, fy.floor() as i64 + dy);
                if ix < 0 || iy < 0 || ix >= size[0] as i64 || iy >= size[1] as i64 {
                    continue;
                }
                let u = self.lift[g][(k * size[1] + iy as usize) * size[0] + ix as usize] as f64;
                let w = (1.0 - (fx - ix as f64).abs()) * (1.0 - (fy - iy as f64).abs());
                if !u.is_nan() && w > 0.0 {
                    sum += w * u;
                    weight += w;
                }
            }
            up += if weight > 0.0 { sum / weight } else { 0.0 };
        }
        let small = self.curls.iter().filter(|c| c.spot.event < event).filter_map(|c| {
            let (ix, iy) = ((x - c.spot.corner[0]) / SMALL, (y - c.spot.corner[1]) / SMALL);
            if ix < 0.0 || iy < 0.0 || ix >= SIDE as f64 || iy >= SIDE as f64 {
                return None;
            }
            let l = c.lift.iter().find(|l| (l.0 - z).abs() < 0.4 * c.spot.layer)?;
            Some(l.1[iy as usize * SIDE + ix as usize] as f64)
        });
        up + small.fold(0.0, f64::max)
    }
}

/// Results of the shrinkage in large blocks.
#[derive(Debug, Clone, Default, Serialize)]
pub struct Warp {
    pub block_mm: [f64; 3],
    pub blocks: usize,
    pub groups: usize,
    /// The bond to the plate (MPa), and the largest tension that it must carry.
    pub plate_bond_mpa: f64,
    pub plate_tension_mpa: f64,
    /// Area on the plate, and the part that comes loose (mm²).
    pub foot_mm2: f64,
    pub loose_mm2: f64,
    /// The largest movement away from the plate, and of plastic at the top while the print continues (mm).
    pub lift_mm: f64,
    pub top_lift_mm: f64,
    /// The print came loose when the plastic had this height (mm). The numbers are for this time.
    pub lost_at_mm: Option<f64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct CurlResult {
    pub position: [f64; 3],
    pub layer: u32,
    /// How much higher the edge is when the next layer comes (mm).
    pub lift_mm: f64,
    pub limit_mm: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct SagResult {
    pub position: [f64; 3],
    pub layer: u32,
    pub length_mm: f64,
    /// Temperature at the middle when the other end gets support (°C).
    pub temp_c: f64,
    pub sag_mm: f64,
}

/// How strong one foot holds against a force of the nozzle.
#[derive(Debug, Clone, Serialize)]
pub struct Foot {
    pub object: Option<i32>,
    pub area_mm2: f64,
    pub height_mm: f64,
    /// Side force at the top that makes the object loose (N).
    pub holds_n: f64,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct Force {
    /// Moves where C1 or C2 find plastic that moved up into their way.
    pub hits: usize,
    /// The largest force to push it away (N).
    pub most_n: f64,
    pub feet: Vec<Foot>,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct Shape {
    pub filament: i32,
    /// Steps that a person turned off.
    pub without: Vec<String>,
    pub warp: Option<Warp>,
    pub curl: Vec<CurlResult>,
    pub sag: Vec<SagResult>,
    pub force: Option<Force>,
    /// Steps of the solver × blocks: the work.
    pub work: f64,
    pub risks: Vec<HeatRisk>,
    pub count: usize,
    pub warnings: Vec<String>,
    /// How far the start and the end of each bead are up at the end of the print (mm). NaN: not known.
    #[serde(skip)]
    pub lifts: Vec<[f32; 2]>,
}

/// All that the steps need.
pub struct Input<'a> {
    pub text: &'a str,
    pub prog: &'a Program,
    pub timing: &'a Timing,
    pub lim: &'a Limits,
    pub tip: f64,
    pub facts: &'a Facts,
    pub heat: &'a Heat,
    pub data: &'a ShapeData,
    pub without: &'a [String],
    pub until: Instant,
}

const LATE: &str = "the calculation of the movement stopped at the time limit";

impl Input<'_> {
    fn does(&self, step: &str) -> bool {
        !self.without.iter().any(|w| w == step)
    }

    fn strain(&self, t: f64) -> f64 {
        let glass = self.heat.data.glass_temperature;
        self.data.expansion * (t.min(glass) - glass)
    }

    fn stiffness(&self, t: f64) -> f64 {
        at(&self.data.stiffness, t)
    }

    #[allow(clippy::too_many_arguments)]
    fn risk(&self, risk: &'static str, kind: &'static str, event: usize, position: [f64; 3], value: f64, limit: f64, unit: &'static str) -> HeatRisk {
        let m = match &self.prog.events[event] {
            Event::Move(m) => m,
            _ => unreachable!("only moves have risks"),
        };
        HeatRisk {
            risk, kind, confidence: Confidence::Low, line: m.line, layer: m.layer as i32, to_layer: m.layer as i32, time_s: self.timing.start[event],
            position, object: (m.object >= 0).then_some(m.object), filament: m.tool + 1, value, limit, unit, in_fast: false,
        }
    }

    fn warp<'p>(&self, plan: &'p Plan, out: &mut Shape) -> Result<Moved<'p>, String> {
        let bond = at(&self.data.plate_bond, self.heat.plate_c);
        let mut s = Solid::new(plan.h, plan.cells, self.data.poisson, Some(Plate { stiffness: PLATE, limit: bond }), plan.blocks.clone());
        s.until = Some(self.until);
        let mut moved = Moved { plan, lift: Vec::new(), most: Vec::new(), curls: Vec::new() };
        let (mut tension, mut worst) = (0.0f64, None::<(f64, usize, [f64; 3])>);
        let mut top_lift = 0.0f64;
        let mut lost = None;
        for (g, heat) in plan.heat.iter().enumerate() {
            for b in (0..plan.blocks.len()).filter(|b| plan.blocks[*b].group <= g) {
                s.set(b, self.stiffness(heat[b] as f64), self.strain(heat[b] as f64));
            }
            s.balance(&[]);
            if s.late {
                return Err(LATE.into());
            }
            tension = tension.max(s.tension());
            let mut lift = vec![f32::NAN; s.size.iter().product()];
            let mut most = 0.0f64;
            for (i, l) in lift.iter_mut().enumerate() {
                let c = [i % s.size[0], i / s.size[0] % s.size[1], i / s.size[0] / s.size[1]];
                let Some(n) = s.node(c).filter(|n| s.here[*n]) else { continue };
                let up = s.moved[3 * n + 2];
                *l = up as f32;
                most = most.max(up);
                if c[2] == 0 && s.loose[n] && worst.is_none_or(|w| up > w.0) {
                    let event = plan.ends[g.min(plan.ends.len() - 1)];
                    worst = Some((up, event, [plan.corner[0] + c[0] as f64 * plan.h[0], plan.corner[1] + c[1] as f64 * plan.h[1], 0.0]));
                }
            }
            if g + 1 < plan.heat.len() {
                top_lift = top_lift.max(most);
            }
            moved.lift.push(lift);
            moved.most.push(most);
            let (foot, loose) = s.feet();
            if loose > LOST * foot {
                let top = plan.blocks.iter().filter(|b| b.group <= g).map(|b| b.cell[2] + 1).max().unwrap_or(0) as f64 * plan.h[2];
                lost = Some(top);
                let p = worst.map_or([plan.corner[0], plan.corner[1], 0.0], |w| w.2);
                out.risks.push(self.risk("R7", "shrinkage_pulls_print_loose", plan.ends[g], p, 100.0 * loose / foot, 100.0 * LOST, "%"));
                break;
            }
        }
        let (foot, loose) = s.feet();
        let lift = worst.map_or(0.0, |w| w.0);
        if let Some((up, event, p)) = worst.filter(|w| w.0 > LIFT) {
            out.risks.push(self.risk("R8", "lifts_from_plate", event, p, up, LIFT, "mm"));
        }
        out.work += s.steps as f64 * plan.blocks.len() as f64;
        out.warp = Some(Warp {
            block_mm: plan.h, blocks: plan.blocks.len(), groups: plan.groups(), plate_bond_mpa: bond, plate_tension_mpa: tension,
            foot_mm2: foot, loose_mm2: loose + 0.0, lift_mm: lift, top_lift_mm: top_lift, lost_at_mm: lost,
        });
        Ok(moved)
    }

    /// The places with the most wall that has nothing below it.
    fn spots(&self) -> Vec<Spot> {
        let Some(bbox) = BBox::of_print(self.prog, 1.0) else { return Vec::new() };
        let (nx, ny) = (((bbox.x1 - bbox.x0) / SMALL) as usize + 1, ((bbox.y1 - bbox.y0) / SMALL) as usize + 1);
        let mut high = vec![0.0f32; nx * ny];
        let mut found: BTreeMap<(i32, i32, i32), Spot> = BTreeMap::new();
        let gap = self.lim.space.support_gap + 0.05;
        for (event, m) in beads(self.prog) {
            let role = self.prog.roles[m.role as usize].to_ascii_lowercase();
            let bottom = m.to[2] - height(m);
            let wall = role.contains("wall") && !aux_role(&role) && bottom > gap;
            let mut hang: Vec<(f64, f64)> = Vec::new();
            points(m, SMALL / 2.0, |x, y, _| {
                let i = ((y - bbox.y0) / SMALL) as usize * nx + ((x - bbox.x0) / SMALL) as usize;
                if i < high.len() && (high[i] as f64) < m.to[2] - 1e-3 {
                    if wall && (high[i] as f64) < bottom - gap {
                        hang.push((x, y));
                    }
                    high[i] = m.to[2] as f32;
                }
            });
            for (x, y) in hang {
                let (tx, ty) = ((x / TILE).floor(), (y / TILE).floor());
                let key = ((m.to[2] / 0.01).round() as i32, tx as i32, ty as i32);
                let corner = [(tx + 0.5) * TILE - AREA / 2.0, (ty + 0.5) * TILE - AREA / 2.0];
                found.entry(key).or_insert(Spot { event, corner, z: m.to[2], layer: height(m), cells: 0 }).cells += 1;
            }
        }
        let mut all: Vec<Spot> = found.into_values().filter(|s| s.cells >= FEW).collect();
        all.sort_by(|a, b| b.cells.cmp(&a.cells).then(a.event.cmp(&b.event)));
        let mut out: Vec<Spot> = Vec::new();
        for s in all {
            let far = |o: &Spot| (o.corner[0] - s.corner[0]).hypot(o.corner[1] - s.corner[1]) >= AREA || (o.z - s.z).abs() > 4.0;
            if out.len() < SPOTS && out.iter().all(far) {
                out.push(s);
            }
        }
        out
    }

    /// Small blocks: each layer cools and shrinks before the next one comes.
    fn curl(&self, spot: Spot, work: &mut f64) -> Result<Curl, String> {
        let h = spot.layer;
        let first = ((spot.z - h) / h + 0.5) as i64 - BELOW as i64;
        let (first, layers) = (first.max(0), BELOW + ABOVE);
        let base = spot.z - h * ((spot.z / h).round() - first as f64);
        let mut fill = vec![0.0f64; SIDE * SIDE * layers];
        let mut temp = vec![None::<f64>; layers];
        let mut number = vec![0u32; layers];
        for (_, m) in beads(self.prog) {
            let z = ((m.to[2] - base) / h).round() - 1.0;
            let box_ = |a: usize| m.from[a].min(m.to[a]) - 1.0 < spot.corner[a] + AREA && m.from[a].max(m.to[a]) + 1.0 > spot.corner[a];
            if z < 0.0 || z >= layers as f64 || !box_(0) || !box_(1) {
                continue;
            }
            let volume = m.de * self.lim.filament_area(m.tool);
            number[z as usize] = m.layer;
            if let Some(t) = self.heat.found.get(&(m.object, m.layer as i32)) {
                temp[z as usize] = Some(*t);
            }
            points(m, SMALL / 2.0, |x, y, part| {
                let (x, y) = ((x - spot.corner[0]) / SMALL, (y - spot.corner[1]) / SMALL);
                if x >= 0.0 && y >= 0.0 && x < SIDE as f64 && y < SIDE as f64 {
                    fill[(z as usize * SIDE + y as usize) * SIDE + x as usize] += volume * part / (SMALL * SMALL * h);
                }
            });
        }
        let blocks: Vec<Block> = fill.iter().enumerate().filter(|f| *f.1 > 0.3).map(|(i, f)| {
            Block { cell: [i % SIDE, i / SIDE % SIDE, i / SIDE / SIDE], fill: f.min(1.0), group: i / SIDE / SIDE, foot: 0.0 }
        }).collect();
        let mut s = Solid::new([SMALL, SMALL, h], [SIDE, SIDE, layers], self.data.poisson, None, blocks.clone());
        s.until = Some(self.until);
        // The bottom does not move. The cut sides do not move in their own direction.
        s.hold(|p| [p[2] == 0 || p[0] == 0 || p[0] == SIDE, p[2] == 0 || p[1] == 0 || p[1] == SIDE, p[2] == 0]);
        let glass = self.heat.data.glass_temperature;
        let usual = self.heat.below_mean_c;
        let cold = |k: usize| temp.get(k).copied().flatten().unwrap_or(usual);
        let mut out = Curl { most: 0.0, at: [spot.corner[0], spot.corner[1], spot.z], layer: number[BELOW.min(layers - 1)], lift: Vec::new(), spot };
        for k in 0..layers - 1 {
            for b in 0..blocks.len() {
                match blocks[b].group {
                    g if g == k => {
                        // It comes without stress, then it cools until the next layer comes.
                        s.set(b, self.stiffness(glass), 0.0);
                        s.set(b, self.stiffness(cold(k + 1)), if k + 1 < BELOW { 0.0 } else { self.strain(cold(k + 1)) });
                    }
                    _ => {}
                }
            }
            if k + 1 < BELOW {
                continue;
            }
            s.balance(&[]);
            if s.late {
                return Err(LATE.into());
            }
            let top = base + (k + 1) as f64 * h;
            let mut lift = vec![0.0f32; SIDE * SIDE];
            for b in blocks.iter().filter(|b| b.group == k) {
                let up = [(0, 0), (1, 0), (0, 1), (1, 1)].iter().filter_map(|d| s.node([b.cell[0] + d.0, b.cell[1] + d.1, k + 1]));
                let up = up.map(|n| s.moved[3 * n + 2]).sum::<f64>() / 4.0;
                lift[b.cell[1] * SIDE + b.cell[0]] = up as f32;
                if up > out.most {
                    let p = [0, 1].map(|a| out.spot.corner[a] + (b.cell[a] as f64 + 0.5) * SMALL);
                    (out.most, out.at, out.layer) = (up, [p[0], p[1], top], number[k]);
                }
            }
            out.lift.push((top, lift));
        }
        *work += s.steps as f64 * blocks.len() as f64;
        Ok(out)
    }

    /// Sag of each long bead without support.
    fn sag(&self, out: &mut Shape) {
        let hangs: HashMap<usize, f64> = self.facts.hangs().collect();
        let (mut fan, mut nozzle) = (0.0, 220.0);
        let mut worst: BTreeMap<i32, HeatRisk> = BTreeMap::new();
        for (i, ev) in self.prog.events.iter().enumerate() {
            let m = match ev {
                Event::Fan { fan: 0 | 1, speed, .. } => {
                    fan = speed.clamp(0.0, 1.0);
                    continue;
                }
                Event::Temp { target, bed: false, .. } if *target > 150.0 => {
                    nozzle = *target;
                    continue;
                }
                Event::Move(m) => m,
                _ => continue,
            };
            let Some(&length) = hangs.get(&i) else { continue };
            let speed = m.xy_len() / self.timing.dur[i].max(1e-9);
            let bead = Bead { length, width: width(m), height: height(m), time: length / 2.0 / speed.max(1.0) };
            let (temp, sag) = bead.sag(nozzle, self.heat.chamber_c, fan, &self.heat.data, &self.data.stiffness);
            let r = SagResult { position: m.from, layer: m.layer, length_mm: length, temp_c: temp, sag_mm: sag };
            if sag > SAG && worst.get(&m.object).is_none_or(|w| w.value < sag) {
                worst.insert(m.object, self.risk("R5", "sag", i, m.from, sag, SAG, "mm"));
            }
            out.sag.push(r);
        }
        out.sag.sort_by(|a, b| b.sag_mm.total_cmp(&a.sag_mm).then(a.layer.cmp(&b.layer)));
        out.sag.truncate(20);
        out.risks.extend(worst.into_values());
    }

    fn force(&self, moved: &Moved, out: &mut Shape) {
        let feet = feet(self.prog);
        let bond = at(&self.data.plate_bond, self.heat.plate_c);
        let mut f = Force::default();
        let hold = |object: i32| feet.iter().find(|x| x.objects.contains_key(&object)).map(|x| bond * x.modulus);
        for x in &feet {
            for (&object, &top) in x.objects.iter().filter(|o| *o.0 >= 0 || x.objects.len() == 1) {
                f.feet.push(Foot { object: (object >= 0).then_some(object), area_mm2: x.area, height_mm: top, holds_n: bond * x.modulus / top.max(0.1) });
            }
        }
        f.feet.sort_by(|a, b| a.holds_n.total_cmp(&b.holds_n));
        f.feet.truncate(20);
        let mut worst: BTreeMap<(&str, i32), HeatRisk> = BTreeMap::new();
        let mut keep = |r: HeatRisk| {
            let key = (r.kind, r.object.unwrap_or(-1));
            if worst.get(&key).is_none_or(|w| r.value > w.value) {
                worst.insert(key, r);
            }
        };
        for h in moved_hits(self.text, self.prog, self.timing, self.lim, self.tip, moved) {
            f.hits += 1;
            let kind = if h.check == 1 { "nozzle_hits_moved_plastic" } else { "toolhead_hits_moved_plastic" };
            keep(self.risk("R8", kind, h.event, h.position, h.over, h.limit, "mm"));
            if h.check != 1 {
                continue;
            }
            // The nozzle pushes plastic away as wide as its tip, as deep as the plastic is too high.
            let force = at(&self.data.yield_stress, self.heat.below_mean_c) * h.over * 2.0 * self.tip;
            f.most_n = f.most_n.max(force);
            if let Some(hold) = hold(h.object).map(|m| m / h.position[2].max(0.1)).filter(|limit| force > *limit) {
                keep(self.risk("R7", "nozzle_pushes_print_loose", h.event, h.position, force, hold, "N"));
            }
        }
        out.risks.extend(worst.into_values());
        out.force = Some(f);
    }
}

/// A bead with nothing below it and held ends.
struct Bead {
    length: f64,
    width: f64,
    height: f64,
    /// Time from the middle of the bead to its end (s).
    time: f64,
}

impl Bead {
    /// Temperature of its middle (°C) and sag (mm). The weight is carried by bending and, when the bead is longer, by tension.
    fn sag(&self, nozzle: f64, air: f64, fan: f64, heat: &heat::HeatData, stiffness: &[[f64; 2]]) -> (f64, f64) {
        let (w, h, l) = (self.width, self.height, self.length);
        let area = w * h;
        // W/(m²·K); then s, with mm² and mm
        let to_air = heat::TO_STILL_AIR + (heat::TO_AIR - heat::TO_STILL_AIR) * fan;
        let time = heat.density * heat.specific_heat * area / (to_air * 2.0 * (w + h)) * 1e-3;
        let temp = air + (nozzle - air) * (-self.time / time).exp();
        let e = at(stiffness, temp);
        // N/mm: density in kg/m³ is 1e-12 t/mm³
        let load = heat.density * 1e-12 * GRAVITY * area;
        let (bend, pull) = (384.0 * e * w * h.powi(3) / 12.0 / l.powi(4), 64.0 * e * area / (3.0 * l.powi(4)));
        let (mut low, mut high) = (0.0, l);
        for _ in 0..60 {
            let mid = 0.5 * (low + high);
            if bend * mid + pull * mid.powi(3) < load { low = mid } else { high = mid }
        }
        (temp, low)
    }
}

/// Plastic on the plate that is in one piece.
struct Piece {
    /// Objects that stand on it, and their height.
    objects: BTreeMap<i32, f64>,
    area: f64,
    /// The smallest section modulus for a side force (mm³).
    modulus: f64,
}

fn feet(prog: &Program) -> Vec<Piece> {
    let Some(bbox) = BBox::of_print(prog, 1.0) else { return Vec::new() };
    let (nx, ny) = (((bbox.x1 - bbox.x0) / SMALL) as usize + 2, ((bbox.y1 - bbox.y0) / SMALL) as usize + 2);
    const NOBODY: i32 = i32::MIN;
    let mut owner = vec![NOBODY; nx * ny];
    let mut tops: BTreeMap<i32, f64> = BTreeMap::new();
    for (_, m) in beads(prog) {
        let top = tops.entry(m.object).or_default();
        *top = top.max(m.to[2]);
        if m.to[2] - height(m) < 0.05 {
            points(m, SMALL / 2.0, |x, y, _| {
                let i = ((y - bbox.y0) / SMALL) as usize * nx + ((x - bbox.x0) / SMALL) as usize;
                if let Some(o) = owner.get_mut(i) {
                    *o = (*o).max(m.object);
                }
            });
        }
    }
    let mut out = Vec::new();
    for start in 0..owner.len() {
        if owner[start] == NOBODY {
            continue;
        }
        let mut cells: Vec<[f64; 2]> = Vec::new();
        let mut objects = BTreeMap::new();
        let mut next = vec![start];
        let mut take = |i: usize, next: &mut Vec<usize>| {
            let o = std::mem::replace(&mut owner[i], NOBODY);
            if o != NOBODY {
                objects.insert(o, tops[&o]);
                cells.push([(i % nx) as f64 * SMALL, (i / nx) as f64 * SMALL]);
                next.push(i);
            }
        };
        take(start, &mut next);
        while let Some(i) = next.pop() {
            let (x, y) = (i % nx, i / nx);
            for (a, b) in [(x.wrapping_sub(1), y), (x + 1, y), (x, y.wrapping_sub(1)), (x, y + 1)] {
                if a < nx && b < ny {
                    take(b * nx + a, &mut next);
                }
            }
        }
        let n = cells.len() as f64;
        let one = SMALL * SMALL;
        let c = [0, 1].map(|a| cells.iter().map(|p| p[a]).sum::<f64>() / n);
        let modulus = (0..12).map(|k| {
            let (s, t) = (k as f64 * std::f64::consts::PI / 12.0).sin_cos();
            let far = |p: &[f64; 2]| (p[0] - c[0]) * t + (p[1] - c[1]) * s;
            let sum: f64 = cells.iter().map(|p| one * (far(p).powi(2) + one / 12.0)).sum();
            sum / (cells.iter().map(|p| far(p).abs()).fold(0.0, f64::max) + SMALL / 2.0)
        }).fold(f64::MAX, f64::min);
        out.push(Piece { objects, area: n * one, modulus });
    }
    out
}

/// All steps that are on. `plan` has the temperatures of the heat calculation.
pub fn shape(i: &Input, plan: &Plan) -> Result<Shape, String> {
    let mut out = Shape { filament: i.heat.filament, without: i.without.to_vec(), ..Shape::default() };
    let mut moved = Moved { plan, lift: Vec::new(), most: Vec::new(), curls: Vec::new() };
    if i.does("shrinkage") {
        moved = i.warp(plan, &mut out)?;
        for spot in i.spots() {
            let limit = CURL * spot.layer;
            let c = i.curl(spot, &mut out.work)?;
            out.curl.push(CurlResult { position: c.at, layer: c.layer, lift_mm: c.most, limit_mm: limit });
            if c.most > limit {
                out.risks.push(i.risk("R5", "curl", c.spot.event, c.at, c.most, limit, "mm"));
            }
            moved.curls.push(c);
        }
    }
    let last = moved.lift.len().checked_sub(1).map(|g| plan.ends[g]);
    out.lifts = beads(i.prog).map(|(event, m)| match last {
        Some(last) if event <= last => [m.from, m.to].map(|p| moved.lift(usize::MAX, p[0], p[1], m.to[2]) as f32),
        _ => [f32::NAN; 2],
    }).collect();
    if i.does("gravity") {
        i.sag(&mut out);
    }
    if i.does("force") {
        i.force(&moved, &mut out);
    }
    out.risks.sort_by(|a, b| (b.value / b.limit).total_cmp(&(a.value / a.limit)).then(a.line.cmp(&b.line)));
    out.count = out.risks.len();
    out.risks.truncate(20);
    Ok(out)
}
