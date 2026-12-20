//! The `accurate` mode, first part: heat flow between voxels (docs/SIMULATOR_SPEC.md, sections 4 and 7).
//!
//! The plastic is a grid of voxels. Each voxel has a fill (0 to 1) and a temperature. The beads come at their real time
//! with the temperature of the nozzle. Heat flows between voxels, to the plate and to the air.
//!
//! Only the top of the print (`WINDOW` mm) uses voxels of the given size. Below it, blocks of 4 × 4 × 4 voxels are
//! sufficient, because the temperature changes slowly there. Thus the work does not increase with the height.
//!
//! Not in the model: flow of liquid plastic, heat of crystals, the heat of the nozzle itself, the direction
//! of the air, and a plate that becomes colder below the print. The data of a material do not change with temperature.

use crate::checks::aux_role;
use crate::risks::Confidence;
use crate::shape::Plan;
use crate::*;
use serde::Serialize;
use std::collections::BTreeMap;

/// Heat that flows to the air near the top of the print, at full part fan and with no fan (W/(m²·K)).
/// Full fan: Farh and Gribniak, Materials 18 (2025) 4537, the value during the print.
/// No fan: an estimate. Air that rises along a wall of 2 mm takes about 25, radiation at 150 °C about 12. The test with
/// the wall of Seppala and Migler agrees with 30 to 60 (docs/findings/simulator.md).
pub(crate) const TO_AIR: f64 = 72.0;
pub(crate) const TO_STILL_AIR: f64 = 35.0;
/// The same for the high, colder part below: 10 for the air and 10 for radiation (estimate).
const TO_AIR_BELOW: f64 = 20.0;
/// Height of the part of the print that has small voxels (mm).
const WINDOW: f64 = 3.2;
/// Voxels in one block, along one side.
const BLOCK: usize = 4;
/// The blocks need only one step for each 8 steps of the voxels.
const BLOCK_STEPS: u64 = 8;
/// The bond of a bead gets its strength near the top of the print (mm).
const BOND_ZONE: f64 = 1.0;
/// The stiffness of the plastic goes away in about this range above the glass temperature (°C). Estimate. The plate keeps
/// the lowest layers at its own temperature, thus the limit is never below the temperature of the plate plus this value.
const SOFT: f64 = 10.0;
/// A layer with a smaller bond than this (mm²) does not count as the weakest layer.
const SMALL_BOND: f64 = 5.0;
/// The calculation continues for this time after the last bead (s).
const AFTER: f64 = 10.0;
/// With fewer voxels, a second thread costs more time than it saves.
const FOR_THREADS: usize = 150_000;
/// Voxel calculations each second on one core. It is the first guess; the record of real run times goes before it.
pub const SPEED: f64 = 7.0e8;
/// Voxel sizes of the estimate (mm).
pub const SIZES: [f64; 4] = [0.1, 0.2, 0.3, 0.4];

/// Heat data of a material.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct HeatData {
    /// kg/m³
    pub density: f64,
    /// J/(kg·K)
    pub specific_heat: f64,
    /// W/(m·K)
    pub conductivity: f64,
    /// Above this temperature (°C) the plastic is soft, and the beads can make a bond.
    pub glass_temperature: f64,
}

impl HeatData {
    /// mm²/s
    pub fn diffusivity(&self) -> f64 {
        self.conductivity / (self.density * self.specific_heat) * 1e6
    }
}

#[derive(Debug, Clone)]
pub struct HeatOptions {
    /// mm
    pub voxel: f64,
    pub cores: usize,
    /// Temperature of the air (°C). Without it, `Chamber` calculates it.
    pub chamber: Option<f64>,
    /// Temperature around the printer (°C).
    pub room: f64,
    /// Stop after this time (s).
    pub max_seconds: f64,
}

/// A place where the calculated temperature is a problem.
#[derive(Debug, Clone, Serialize)]
pub struct HeatRisk {
    pub risk: &'static str,
    pub kind: &'static str,
    pub confidence: Confidence,
    pub line: u32,
    pub layer: i32,
    pub to_layer: i32,
    pub time_s: f64,
    pub position: [f64; 3],
    pub object: Option<i32>,
    pub filament: i32,
    pub value: f64,
    pub limit: f64,
    pub unit: &'static str,
    /// The `fast` mode gives the same risk for this layer.
    pub in_fast: bool,
}

/// Time that the bond between two layers is above the glass temperature.
#[derive(Debug, Clone, Default, Serialize)]
pub struct Bond {
    pub p10_s: f64,
    pub median_s: f64,
    /// The layer of voxels with the shortest mean time.
    pub shortest_s: f64,
    pub shortest_z: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Heat {
    pub voxel_mm: f64,
    pub window_mm: f64,
    pub step_s: f64,
    pub steps: u64,
    /// Calculations for one voxel and one step: the work.
    pub work: f64,
    pub plastic_mm3: f64,
    /// Mean for the beads, then the lowest and the highest.
    pub chamber_c: f64,
    pub chamber_range_c: [f64; 2],
    /// `option` or `calculated`
    pub chamber_source: &'static str,
    /// Filament that gives the heat data.
    pub filament: i32,
    pub data: HeatData,
    /// The plate (°C).
    pub plate_c: f64,
    /// Temperature that the beads of each layer find below them: (object, layer).
    #[serde(skip)]
    pub found: BTreeMap<(i32, i32), f64>,
    /// The same for each event (°C). NaN: no bead, or no plastic below it.
    #[serde(skip)]
    pub bead_c: Vec<f32>,
    /// Temperature of the layer below when the next bead comes (°C): mean of the print, and the hottest layer.
    pub below_mean_c: f64,
    pub below_hottest_c: f64,
    /// The plastic is too soft to carry the next layer above this temperature (°C).
    pub soft_c: f64,
    pub bond: Bond,
    /// The worst findings first, at most 20.
    pub risks: Vec<HeatRisk>,
    pub count: usize,
    /// Findings of R3 in the `fast` mode that this calculation does not confirm: first and last layer.
    pub only_fast: Vec<[i32; 2]>,
    pub warnings: Vec<String>,
}

/// Temperature that the beads find below them.
#[derive(Default)]
struct Found {
    layers: BTreeMap<(i32, i32), Below>,
    /// For each event: sum and weight.
    beads: Vec<(f32, f32)>,
}

/// Beads on the layer below, for one object and layer.
#[derive(Clone)]
struct Below {
    line: u32,
    time_s: f64,
    position: [f64; 3],
    tool: i32,
    sum: f64,
    weight: f64,
}

/// What each step uses, as parts of one voxel.
#[derive(Clone, Copy)]
struct Rates {
    /// To a full neighbour.
    solid: f32,
    /// To the air through one full side, with the fan, and to still air.
    air: f32,
    still: f32,
    chamber: f32,
    bed: f32,
}

struct Sim {
    s: f64,
    nx: usize,
    ny: usize,
    nz: usize,
    plane: usize,
    /// Layer of voxels at the bottom of the window: always a multiple of `BLOCK`.
    base: usize,
    temp: Vec<f32>,
    next: Vec<f32>,
    fill: Vec<f32>,
    inverse: Vec<f32>,
    /// Sides of the voxel that touch the air.
    sides: Vec<f32>,
    /// 1 where the air of the chamber gets to, 0 in a closed space.
    open: Vec<f32>,
    /// Time above the glass temperature (s).
    bond: Vec<f32>,
    /// First voxel with plastic and the one after the last, by row.
    span: Vec<(u32, u32)>,
    active: usize,
    /// Rows where plastic came since the last look at `sides`.
    changed: Vec<bool>,
    /// The nozzle is above this layer: its closed spaces are closed.
    done: Vec<bool>,
    top: usize,

    bx: usize,
    by: usize,
    block_temp: Vec<f32>,
    block_fill: Vec<f32>,
    block_sides: Vec<f32>,
    /// Heat from the voxels above, not yet in the temperature.
    block_heat: Vec<f32>,

    /// The bottom of a layer is nearest to the bottom of this layer of voxels.
    joint: Vec<bool>,
    glass: f32,
    bonds: Vec<(f64, f64)>,
    histogram: Vec<f64>,
    dry: bool,
    steps: u64,
    work: f64,
    /// Heat in °C × full voxels, only for the tests.
    audit: Option<[f64; 3]>,
}

const BOND_BIN: f64 = 0.05;

impl Sim {
    fn new(bbox: &BBox, s: f64, window: f64, glass: f64, dry: bool) -> Sim {
        let cells = |mm: f64| ((mm / s).ceil() as usize + 2).next_multiple_of(BLOCK);
        let (nx, ny) = (cells(bbox.x1 - bbox.x0), cells(bbox.y1 - bbox.y0));
        let nz = ((window / s).ceil() as usize).next_multiple_of(BLOCK) + BLOCK;
        let (plane, (bx, by)) = (nx * ny, (nx / BLOCK, ny / BLOCK));
        let n = if dry { 0 } else { plane * nz };
        Sim {
            s, nx, ny, nz, plane, base: 0,
            temp: vec![0.0; n], next: vec![0.0; n], fill: vec![0.0; n], inverse: vec![0.0; n],
            sides: vec![0.0; n], open: vec![1.0; n], bond: vec![0.0; n],
            span: vec![(u32::MAX, 0); ny * nz], active: 0, changed: vec![false; ny * nz], done: vec![false; nz], top: 0,
            bx, by, block_temp: Vec::new(), block_fill: Vec::new(), block_sides: Vec::new(), block_heat: Vec::new(),
            joint: vec![false; nz], glass: glass as f32, bonds: Vec::new(), histogram: vec![0.0; 2400], dry, steps: 0, work: 0.0, audit: None,
        }
    }

    fn grow_blocks(&mut self, layers: usize) {
        let n = layers * self.bx * self.by;
        if !self.dry && self.block_temp.len() < n {
            for v in [&mut self.block_temp, &mut self.block_fill, &mut self.block_sides, &mut self.block_heat] {
                v.resize(n, 0.0);
            }
        }
    }

    /// Put the lowest `BLOCK` layers of the window into blocks, and move the window up.
    fn raise(&mut self) {
        for z in 0..BLOCK {
            self.finish_bond(z);
        }
        if !self.dry {
            for z in 0..BLOCK {
                self.close_layer(z);
            }
            for z in 0..BLOCK {
                self.look_at_sides(z);
            }
            let layer = self.base / BLOCK;
            self.grow_blocks(layer + 1);
            let volume = (BLOCK * BLOCK * BLOCK) as f32;
            for by in 0..self.by {
                for bx in 0..self.bx {
                    let b = (layer * self.by + by) * self.bx + bx;
                    let (mut heat, mut fill, mut sides) = (0.0, 0.0, 0.0);
                    for z in 0..BLOCK {
                        for y in by * BLOCK..(by + 1) * BLOCK {
                            let i = z * self.plane + y * self.nx + bx * BLOCK;
                            for i in i..i + BLOCK {
                                heat += self.fill[i] * self.temp[i];
                                fill += self.fill[i];
                                sides += self.sides[i];
                            }
                        }
                    }
                    if fill > 0.0 {
                        let old = self.block_fill[b] * volume;
                        self.block_temp[b] = (self.block_temp[b] * old + heat) / (old + fill);
                        self.block_fill[b] = (old + fill) / volume;
                        self.block_sides[b] += sides;
                    }
                }
            }
            let (cut, all) = (BLOCK * self.plane, self.nz * self.plane);
            for v in [&mut self.temp, &mut self.fill, &mut self.inverse, &mut self.sides, &mut self.bond] {
                v.copy_within(cut..all, 0);
                v[all - cut..].fill(0.0);
            }
            self.open.copy_within(cut..all, 0);
            self.open[all - cut..].fill(1.0);
        }
        self.active -= self.span[..BLOCK * self.ny].iter().map(|s| s.1.saturating_sub(s.0) as usize).sum::<usize>();
        self.span.rotate_left(BLOCK * self.ny);
        let from = (self.nz - BLOCK) * self.ny;
        self.span[from..].fill((u32::MAX, 0));
        self.changed.rotate_left(BLOCK * self.ny);
        self.changed[from..].fill(false);
        for v in [&mut self.done, &mut self.joint] {
            v.rotate_left(BLOCK);
            v[self.nz - BLOCK..].fill(false);
        }
        self.base += BLOCK;
    }

    /// Make sure that the layer of voxels `z` is in the window.
    fn go_to(&mut self, z: usize) {
        if z < self.base {
            // The next object starts at the plate: all of the first one goes into blocks.
            while self.active > 0 {
                self.raise();
            }
            self.base = z / BLOCK * BLOCK;
            self.top = z;
        }
        while z >= self.base + self.nz {
            self.raise();
        }
        self.top = self.top.max(z);
    }

    fn mark_joint(&mut self, z: usize) {
        if (self.base..self.base + self.nz).contains(&z) {
            self.joint[z - self.base] = true;
        }
    }

    /// Temperature and fill of one voxel, or of its block.
    fn at(&self, x: usize, y: usize, z: usize) -> (f32, f32) {
        if z >= self.base {
            let i = ((z - self.base) * self.ny + y) * self.nx + x;
            return (self.temp[i], self.fill[i]);
        }
        let b = (z / BLOCK * self.by + y / BLOCK) * self.bx + x / BLOCK;
        self.block_fill.get(b).map_or((0.0, 0.0), |f| (self.block_temp[b], *f))
    }

    /// Give the temperatures to the calculation of the movement.
    fn show(&self, plan: &mut Plan, bbox: &BBox) {
        plan.look(|x, y, z| {
            let cell = [(x - bbox.x0) / self.s + 1.0, (y - bbox.y0) / self.s + 1.0, z / self.s].map(|v| v as usize);
            if cell[0] >= self.nx || cell[1] >= self.ny || cell[2] >= self.base + self.nz {
                return None;
            }
            Some(self.at(cell[0], cell[1], cell[2])).filter(|v| v.1 > 0.0).map(|v| v.0)
        });
    }

    fn put(&mut self, x: usize, y: usize, z: usize, part: f32, temp: f32) {
        let row = (z - self.base) * self.ny + y;
        let s = &mut self.span[row];
        let old = s.1.saturating_sub(s.0);
        *s = (s.0.min(x as u32), s.1.max(x as u32 + 1));
        self.active += (s.1 - s.0 - old) as usize;
        if self.dry {
            return;
        }
        let i = row * self.nx + x;
        let fill = self.fill[i] + part;
        self.temp[i] = (self.temp[i] * self.fill[i] + temp * part) / fill;
        self.fill[i] = fill;
        self.inverse[i] = 1.0 / fill;
        self.changed[row] = true;
        if let Some(a) = &mut self.audit {
            a[0] += (part * temp) as f64;
        }
    }

    /// Find the spaces in a complete layer that the air of the chamber does not get to.
    fn close(&mut self, z: usize) {
        let (nx, ny) = (self.nx, self.ny);
        let fill = &self.fill[z * self.plane..(z + 1) * self.plane];
        let open = &mut self.open[z * self.plane..(z + 1) * self.plane];
        open.fill(0.0);
        let mut stack = vec![0usize];
        open[0] = 1.0;
        while let Some(i) = stack.pop() {
            // The last voxel can have plastic: it has a side that is open.
            if fill[i] >= 0.5 {
                continue;
            }
            let (x, y) = (i % nx, i / nx);
            for (ok, j) in [(x > 0, i.wrapping_sub(1)), (x + 1 < nx, i + 1), (y > 0, i.wrapping_sub(nx)), (y + 1 < ny, i + nx)] {
                if ok && open[j] == 0.0 {
                    open[j] = 1.0;
                    stack.push(j);
                }
            }
        }
    }

    fn close_layer(&mut self, z: usize) {
        self.done[z] = true;
        self.close(z);
        self.changed[z * self.ny..(z + 1) * self.ny].fill(true);
    }

    /// Sides of the voxels near a row that changed.
    fn look_at_sides(&mut self, z: usize) {
        let (nx, ny, plane) = (self.nx, self.ny, self.plane);
        for y in 1..ny - 1 {
            let row = z * ny + y;
            let c = &self.changed;
            let near = c[row - 1] || c[row] || c[row + 1] || (z > 0 && c[row - ny]) || (z + 1 < self.nz && c[row + ny]);
            if !near {
                continue;
            }
            let (x0, x1) = self.span[z * self.ny + y];
            for x in x0 as usize..x1 as usize {
                let i = z * plane + y * nx + x;
                let own = self.fill[i].min(1.0);
                let side = |j: usize| (own - self.fill[j]).max(0.0) * self.open[j];
                let mut sides = side(i - 1) + side(i + 1) + side(i - nx) + side(i + nx);
                sides += if z + 1 < self.nz { side(i + plane) } else { own };
                sides += if z > 0 { side(i - plane) } else { 0.0 };
                // A voxel with very little plastic must not become colder than the air in one step.
                self.sides[i] = sides.min(8.0 * self.fill[i]);
            }
        }
    }

    fn update_sides(&mut self) {
        let last = (self.top - self.base).min(self.nz - 1);
        for z in 0..last {
            // The bead that comes now can be thicker than one voxel: leave one more layer open.
            let rows = z * self.ny..(z + 1) * self.ny;
            if z + 1 < last && (!self.done[z] || self.changed[rows].contains(&true)) {
                self.close_layer(z);
            }
        }
        for z in 0..=last {
            self.look_at_sides(z);
        }
        self.changed.fill(false);
    }

    /// One step of the voxels, and of the blocks if it is their turn.
    fn step(&mut self, r: &Rates, dt: f64, cores: usize) {
        self.steps += 1;
        self.work += self.active as f64;
        if self.dry {
            return;
        }
        self.update_sides();
        if self.audit.is_some() {
            self.count_losses(r);
        }
        self.heat_to_blocks(r);
        let plane = self.plane;
        let (mut next, mut bond) = (std::mem::take(&mut self.next), std::mem::take(&mut self.bond));
        let to = (self.top - self.base + 1).min(self.nz);
        let cores = if self.active < FOR_THREADS { 1 } else { cores.clamp(1, to) };
        let this = &*self;
        let layers = |first: usize, next: &mut [f32], bond: &mut [f32]| {
            for (k, (next, bond)) in next.chunks_mut(plane).zip(bond.chunks_mut(plane)).enumerate() {
                this.step_layer(first + k, r, next);
                this.count_bond(first + k, dt as f32, bond);
            }
        };
        if cores == 1 {
            layers(0, &mut next[..to * plane], &mut bond[..to * plane]);
        } else {
            let each = to.div_ceil(cores);
            std::thread::scope(|scope| {
                for (k, (next, bond)) in next[..to * plane].chunks_mut(each * plane).zip(bond[..to * plane].chunks_mut(each * plane)).enumerate() {
                    let layers = &layers;
                    scope.spawn(move || layers(k * each, next, bond));
                }
            });
        }
        self.next = std::mem::replace(&mut self.temp, next);
        self.bond = bond;
        if self.steps % BLOCK_STEPS == 0 {
            self.step_blocks(r);
        }
    }

    /// Below the window: the plate, or the blocks. Temperature and fill for one row, and how near they are.
    fn row_below(&self, y: usize, r: &Rates, temp: &mut [f32], fill: &mut [f32]) -> f32 {
        if self.base == 0 {
            temp.fill(r.bed);
            fill.fill(f32::MAX);
            return 2.0;
        }
        let row = ((self.base / BLOCK - 1) * self.by + y / BLOCK) * self.bx;
        for x in 0..self.nx {
            let b = row + x / BLOCK;
            (temp[x], fill[x]) = self.block_fill.get(b).map_or((0.0, 0.0), |f| (self.block_temp[b], *f));
        }
        2.0 / (1 + BLOCK) as f32
    }

    fn step_layer(&self, z: usize, r: &Rates, out: &mut [f32]) {
        let (nx, plane) = (self.nx, self.plane);
        let (mut temp_below, mut fill_below) = (Vec::new(), Vec::new());
        if z == 0 {
            (temp_below, fill_below) = (vec![0.0; nx], vec![0.0; nx]);
        }
        let zero = vec![0.0f32; nx];
        for y in 1..self.ny - 1 {
            let (x0, x1) = self.span[z * self.ny + y];
            if x0 >= x1 {
                continue;
            }
            let (x0, n) = (x0 as usize, (x1 - x0) as usize);
            let i = z * plane + y * nx + x0;
            let near = if z == 0 { self.row_below(y, r, &mut temp_below, &mut fill_below) } else { 1.0 };
            let (t, p) = (&self.temp, &self.fill);
            let below = if z == 0 { (&temp_below[x0..x0 + n], &fill_below[x0..x0 + n]) } else { (&t[i - plane..][..n], &p[i - plane..][..n]) };
            let above = if z + 1 == self.nz { (&zero[..n], &zero[..n]) } else { (&t[i + plane..][..n], &p[i + plane..][..n]) };
            let around = [(&t[i - 1..][..n], &p[i - 1..][..n]), (&t[i + 1..][..n], &p[i + 1..][..n]), (&t[i - nx..][..n], &p[i - nx..][..n]), (&t[i + nx..][..n], &p[i + nx..][..n])];
            let own = (&t[i..][..n], &p[i..][..n], &self.inverse[i..][..n], &self.sides[i..][..n]);
            let out = &mut out[y * nx + x0..][..n];
            for k in 0..n {
                let (t, p) = (own.0[k], own.1[k]);
                let flow = |o: (&[f32], &[f32])| o.1[k].min(p) * (o.0[k] - t);
                let solid = flow(around[0]) + flow(around[1]) + flow(around[2]) + flow(around[3]) + flow(above) + near * flow(below);
                out[k] = t + own.2[k] * (r.solid * solid + own.3[k] * r.air * (r.chamber - t));
            }
        }
    }

    fn heat_to_blocks(&mut self, r: &Rates) {
        if self.base == 0 {
            return;
        }
        let (mut temp, mut fill) = (vec![0.0; self.nx], vec![0.0; self.nx]);
        for y in 1..self.ny - 1 {
            let (x0, x1) = self.span[y];
            if x0 >= x1 {
                continue;
            }
            let near = self.row_below(y, r, &mut temp, &mut fill);
            let row = ((self.base / BLOCK - 1) * self.by + y / BLOCK) * self.bx;
            for x in x0 as usize..x1 as usize {
                let i = y * self.nx + x;
                let shared = fill[x].min(self.fill[i]);
                if shared > 0.0 {
                    self.block_heat[row + x / BLOCK] += r.solid * near * shared * (self.temp[i] - temp[x]);
                }
            }
        }
    }

    fn step_blocks(&mut self, r: &Rates) {
        let (bx, by) = (self.bx, self.by);
        let layer = bx * by;
        let volume = (BLOCK * BLOCK * BLOCK) as f32;
        let solid = r.solid * BLOCK_STEPS as f32 / (BLOCK * BLOCK) as f32;
        let still = r.still * BLOCK_STEPS as f32 / volume;
        let old = self.block_temp.clone();
        for i in 0..old.len() {
            let p = self.block_fill[i];
            if p <= 0.0 {
                continue;
            }
            let t = old[i];
            let (x, y) = (i % bx, i / bx % by);
            let flow = |ok: bool, j: usize| if ok { self.block_fill[j].min(p) * (old[j] - t) } else { 0.0 };
            let mut sum = flow(x > 0, i.wrapping_sub(1)) + flow(x + 1 < bx, i + 1) + flow(y > 0, i.wrapping_sub(bx)) + flow(y + 1 < by, i + bx);
            sum += flow(i + layer < old.len(), i + layer) + flow(i >= layer, i.wrapping_sub(layer));
            let plate = if i < layer { 2.0 * p * (r.bed - t) } else { 0.0 };
            let air = self.block_sides[i] * (r.chamber - t);
            self.block_temp[i] = t + (solid * (sum + plate) + still * air + self.block_heat[i] / volume) / p;
            self.block_heat[i] = 0.0;
            if let Some(a) = &mut self.audit {
                a[1] -= (still * air * volume) as f64;
                a[2] -= (solid * plate * volume) as f64;
            }
        }
    }

    /// The bond is as warm as the mean of the two voxels, as in the measurements of Seppala and Migler.
    fn count_bond(&self, z: usize, dt: f32, bond: &mut [f32]) {
        let top = self.top - self.base;
        if z == 0 || z + ((BOND_ZONE / self.s) as usize) < top {
            return;
        }
        for y in 1..self.ny - 1 {
            let (x0, x1) = self.span[z * self.ny + y];
            if x0 >= x1 {
                continue;
            }
            let (row, n) = (y * self.nx + x0 as usize, (x1 - x0) as usize);
            let i = z * self.plane + row;
            let (a, b) = (&self.temp[i..][..n], &self.temp[i - self.plane..][..n]);
            let out = &mut bond[row..][..n];
            for k in 0..n {
                out[k] += if a[k] + b[k] > 2.0 * self.glass { dt } else { 0.0 };
            }
        }
    }

    fn finish_bond(&mut self, z: usize) {
        if self.dry || z == 0 || !self.joint[z] {
            return;
        }
        let (mut sum, mut weight) = (0.0, 0.0);
        for i in z * self.plane..(z + 1) * self.plane {
            if self.fill[i] >= 0.5 && self.fill[i - self.plane] >= 0.5 {
                let t = self.bond[i] as f64;
                let last = self.histogram.len() - 1;
                self.histogram[((t / BOND_BIN) as usize).min(last)] += 1.0;
                sum += t;
                weight += 1.0;
            }
        }
        if weight * self.s * self.s >= SMALL_BOND {
            self.bonds.push((sum / weight, (self.base + z) as f64 * self.s));
        }
    }

    fn bond_result(&mut self) -> Bond {
        for z in 0..self.nz {
            self.finish_bond(z);
        }
        let all: f64 = self.histogram.iter().sum();
        let part = |q: f64| {
            let mut sum = 0.0;
            let bin = self.histogram.iter().position(|h| { sum += h; sum >= q * all && sum > 0.0 });
            bin.map_or(0.0, |b| (b as f64 + 0.5) * BOND_BIN)
        };
        let shortest = self.bonds.iter().copied().min_by(|a, b| a.0.total_cmp(&b.0)).unwrap_or_default();
        Bond { p10_s: part(0.1), median_s: part(0.5), shortest_s: shortest.0, shortest_z: shortest.1 }
    }

    /// For the tests: heat that goes to the air and the plate in this step.
    fn count_losses(&mut self, r: &Rates) {
        let (mut air, mut plate) = (0.0, 0.0);
        for z in 0..self.nz {
            for y in 1..self.ny - 1 {
                let (x0, x1) = self.span[z * self.ny + y];
                for x in x0..x1 {
                    let i = z * self.plane + y * self.nx + x as usize;
                    if self.fill[i] > 0.0 {
                        air += (self.sides[i] * r.air * (self.temp[i] - r.chamber)) as f64;
                        plate += if z + self.base == 0 { (2.0 * r.solid * self.fill[i] * (self.temp[i] - r.bed)) as f64 } else { 0.0 };
                    }
                }
            }
        }
        let a = self.audit.as_mut().expect("an audit");
        a[1] += air;
        a[2] += plate;
    }

    #[cfg(test)]
    fn heat(&self) -> f64 {
        let fine: f64 = self.fill.iter().zip(&self.temp).map(|(p, t)| if *p > 0.0 { (p * t) as f64 } else { 0.0 }).sum();
        let blocks: f64 = self.block_fill.iter().zip(&self.block_temp).zip(&self.block_heat).map(|((p, t), h)| (p * t * 64.0 + h) as f64).sum();
        fine + blocks
    }
}

pub(crate) fn height_parts(z0: f64, z1: f64, s: f64) -> Vec<(usize, f64)> {
    let (z0, z1) = (z0.max(0.0), z1.max(1e-3));
    let all = (z1 - z0).max(1e-9);
    let (a, b) = (((z0 + 1e-6) / s) as usize, ((z1 - 1e-6) / s) as usize);
    let part = |k: usize| ((k + 1) as f64 * s).min(z1) - (k as f64 * s).max(z0);
    (a..=b.max(a)).map(|k| (k, part(k).max(0.0) / all)).filter(|p| p.1 > 1e-6).collect()
}

/// Temperature of the room (°C), if nobody gives it.
pub const ROOM: f64 = 23.0;

/// How the air in one type of printer becomes warm.
struct Enclosure {
    /// Part of the heat flow of the air that goes to the plate. The other part goes through the walls.
    from_plate: f64,
    /// The electronics, the motors and the nozzle make the air warmer (°C).
    from_printer: f64,
    /// The chamber fan at full speed, compared with the plate and the walls together.
    fan_flow: f64,
    /// Part of the temperature of the air that follows the walls and the frame. The other part follows the plate.
    from_walls: f64,
    /// Time for 63% of a change (s): the air, and the walls with the frame.
    air_time: f64,
    walls_time: f64,
}

/// Bambu Lab X1 Carbon, door and lid closed. The final temperatures fit values that users measured. The times fit one print
/// of ABS on our printer, without the chamber fan (docs/findings/simulator.md): an estimate.
const X1C: Enclosure = Enclosure { from_plate: 0.3, from_printer: 7.0, fan_flow: 3.0, from_walls: 0.5, air_time: 600.0, walls_time: 3600.0 };

/// The air in the closed printer.
struct Chamber {
    air: f64,
    walls: f64,
    room: f64,
    bed: f64,
    time: f64,
    fan: f64,
    auto: Option<(f64, f64)>,
}

impl Chamber {
    fn new(room: f64) -> Chamber {
        Chamber { air: room, walls: room, room, bed: room, time: 0.0, fan: 0.0, auto: None }
    }

    fn fan(&self) -> f64 {
        match self.auto {
            Some((start, full)) => ((self.air - start) / (full - start).max(0.1)).clamp(0.0, 1.0),
            None => self.fan,
        }
    }

    fn go_to(&mut self, time: f64) {
        while time - self.time > 1e-6 {
            let dt = (time - self.time).min(5.0);
            let out = X1C.fan_flow * self.fan();
            let last = self.room + (X1C.from_plate * (self.bed - self.room).max(0.0) + X1C.from_printer) / (1.0 + out);
            let goal = last + X1C.from_walls * (self.walls - last);
            self.air += (goal - self.air) * (1.0 - (-dt * (1.0 + out) / X1C.air_time).exp());
            self.walls += (last - self.walls) * (1.0 - (-dt / X1C.walls_time).exp());
            self.time += dt;
        }
    }
}

/// What one run gives.
struct Done {
    plastic: f64,
    /// Mean, lowest and highest temperature of the air during the beads.
    chamber: [f64; 3],
}

struct Run<'a> {
    prog: &'a Program,
    timing: &'a Timing,
    lim: &'a Limits,
    data: HeatData,
    o: HeatOptions,
}

impl Run<'_> {
    /// All beads of the print in their order of time. `below` gets the temperature that each bead finds.
    fn run(&self, sim: &mut Sim, bbox: &BBox, found: &mut Found, plan: &mut Option<Plan>) -> Result<Done, String> {
        let (s, d) = (self.o.voxel, &self.data);
        let dt = s * s / (8.0 * d.diffusivity());
        let to_air = |h: f64| (h * dt / (d.density * d.specific_heat * s * 1e-3)) as f32;
        let aux: Vec<bool> = self.prog.roles.iter().map(|r| aux_role(r)).collect();
        let mut r = Rates { solid: 0.125, air: to_air(TO_STILL_AIR), still: to_air(TO_AIR_BELOW), chamber: 0.0, bed: 25.0 };
        let (mut nozzle, mut plastic) = (220.0, 0.0);
        let (mut waits, mut clock) = (0.0, None::<f64>);
        let mut chamber = Chamber::new(self.o.room);
        let (mut sum, mut printing, mut low, mut high) = (0.0, 0.0, f64::MAX, f64::MIN);
        let began = std::time::Instant::now();
        found.beads = vec![(0.0, 0.0); self.prog.events.len()];
        for (i, ev) in self.prog.events.iter().enumerate() {
            let t0 = self.timing.start[i] + waits;
            waits += self.timing.thermal.get(i).copied().unwrap_or(0.0);
            chamber.go_to(t0);
            let m = match ev {
                Event::Temp { target, bed: true, .. } if *target > 0.0 => {
                    r.bed = *target as f32;
                    chamber.bed = *target;
                    continue;
                }
                Event::Temp { target, bed: false, .. } if *target > 150.0 => {
                    nozzle = *target;
                    continue;
                }
                Event::Fan { fan: 0 | 1, speed, .. } => {
                    r.air = to_air(TO_STILL_AIR + (TO_AIR - TO_STILL_AIR) * speed.clamp(0.0, 1.0));
                    continue;
                }
                Event::Fan { fan: 3, speed, .. } => {
                    (chamber.fan, chamber.auto) = (*speed, None);
                    continue;
                }
                Event::ChamberAuto { start, full, .. } => {
                    chamber.auto = Some((*start, *full));
                    continue;
                }
                Event::Move(m) if m.kind == MoveKind::Extrude && m.section == Section::Print && m.de > 0.0 => m,
                _ => continue,
            };
            let air = self.o.chamber.unwrap_or(chamber.air);
            r.chamber = air as f32;
            (low, high) = (low.min(air), high.max(air));
            sum += air * self.timing.dur[i];
            printing += self.timing.dur[i];
            // The time before the first bead is not interesting.
            let mut end = clock.unwrap_or(t0 + dt);
            let dur = self.timing.dur[i].max(1e-9);
            let mut from = 0.0;
            while from < 1.0 {
                let to = ((end - t0) / dur).clamp(from, 1.0);
                if to > from {
                    self.put(sim, bbox, (i, m), (from, to), nozzle, t0, aux[m.role as usize], found);
                    from = to;
                }
                if from < 1.0 {
                    sim.step(&r, dt, self.o.cores);
                    end += dt;
                    if sim.steps % 256 == 0 && began.elapsed().as_secs_f64() > self.o.max_seconds {
                        return Err(format!("the heat calculation stopped at the time limit of {:.0} s", self.o.max_seconds));
                    }
                }
            }
            plastic += m.de * self.lim.filament_area(m.tool);
            clock = Some(end);
            if let Some(p) = plan.as_mut().filter(|p| p.ends[p.groups()] == i && p.groups() + 1 < p.ends.len()) {
                sim.show(p, bbox);
            }
        }
        // The bonds of the last layers need some more time.
        for _ in 0..(AFTER / dt) as u64 {
            sim.step(&r, dt, self.o.cores);
        }
        if let Some(p) = plan {
            sim.show(p, bbox);
        }
        Ok(Done { plastic, chamber: [sum / f64::max(printing, 1e-9), low, high] })
    }

    #[allow(clippy::too_many_arguments)]
    fn put(&self, sim: &mut Sim, bbox: &BBox, (event, m): (usize, &Move), (a, b): (f64, f64), nozzle: f64, t0: f64, aux: bool, found: &mut Found) {
        let s = self.o.voxel;
        let volume = m.de * self.lim.filament_area(m.tool) * (b - a);
        let len = m.xy_len();
        let height = if m.layer_height > 0.0 { m.layer_height } else { 0.2 };
        let width = if m.width > 0.0 { m.width } else { 0.42 };
        let parts = height_parts(m.to[2] - height, m.to[2], s);
        sim.go_to(parts.last().expect("a height").0);
        let (nl, nw) = ((len * (b - a) / (s / 2.0)).ceil().max(1.0) as usize, (width / (s / 2.0)).ceil() as usize);
        let side = if len > 0.0 { [(m.from[1] - m.to[1]) / len, (m.to[0] - m.from[0]) / len] } else { [1.0, 0.0] };
        let each = volume / (nl * nw) as f64 / (s * s * s);
        // The first voxel that the new bead does not touch, and the one where its bond is.
        let bottom = (m.to[2] - height) / s;
        let under = (bottom + 1e-6) as usize;
        sim.mark_joint(bottom.round() as usize);
        for k in 0..nl {
            let f = a + (b - a) * (k as f64 + 0.5) / nl as f64;
            let (x, y) = (m.from[0] + f * (m.to[0] - m.from[0]), m.from[1] + f * (m.to[1] - m.from[1]));
            for w in 0..nw {
                let off = ((w as f64 + 0.5) / nw as f64 - 0.5) * width;
                // One free voxel at each edge of the grid.
                let (x, y) = ((x + off * side[0] - bbox.x0) / s + 1.0, (y + off * side[1] - bbox.y0) / s + 1.0);
                if x < 1.0 || y < 1.0 || x >= (sim.nx - 1) as f64 || y >= (sim.ny - 1) as f64 {
                    continue;
                }
                let (x, y) = (x as usize, y as usize);
                if under > 0 && !aux && !sim.dry {
                    let (t, fill) = sim.at(x, y, under - 1);
                    if fill > 0.3 {
                        let e = found.layers.entry((m.object, m.layer as i32)).or_insert_with(|| Below {
                            line: m.line, time_s: t0, position: m.from, tool: m.tool, sum: 0.0, weight: 0.0,
                        });
                        e.sum += t as f64 * each;
                        e.weight += each;
                        let bead = &mut found.beads[event];
                        *bead = (bead.0 + t * each as f32, bead.1 + each as f32);
                    }
                }
                for &(z, part) in &parts {
                    sim.put(x, y, z.max(sim.base), (each * part) as f32, nozzle as f32);
                }
            }
        }
    }
}

fn bounds(prog: &Program) -> Result<BBox, String> {
    BBox::of_print(prog, 1.0).ok_or("the file has no beads".into())
}

/// The filament with the most plastic that has heat data.
fn pick(materials: &[Material], prog: &Program) -> Result<(i32, HeatData, Vec<String>), String> {
    let mut plastic: BTreeMap<i32, f64> = BTreeMap::new();
    for ev in &prog.events {
        if let Event::Move(m) = ev {
            if m.kind == MoveKind::Extrude && m.section == Section::Print {
                *plastic.entry(m.tool + 1).or_default() += m.de;
            }
        }
    }
    let of = |m: &Material| plastic.get(&m.filament).copied().unwrap_or(0.0);
    let known: Vec<_> = materials.iter().filter_map(|m| Some((m, m.heat()?))).collect();
    let (best, data) = known.iter().max_by(|a, b| of(a.0).total_cmp(&of(b.0))).ok_or("no filament of this print has heat data (effect \"heat\" in materials/)")?;
    let mut warnings = Vec::new();
    for m in materials.iter().filter(|m| m.filament != best.filament && m.heat() != Some(*data)) {
        warnings.push(format!("filament {} uses the heat data of filament {}", m.filament, best.filament));
    }
    Ok((best.filament, *data, warnings))
}

/// Work (voxel calculations) and steps for each voxel size, without the calculation itself.
#[derive(Debug, Clone, Serialize)]
pub struct Estimate {
    pub voxel_mm: f64,
    pub steps: u64,
    pub work: f64,
    pub seconds: f64,
    pub memory_mb: f64,
}

/// `speed`: voxel calculations each second for the cores in use.
pub fn estimate(prog: &Program, timing: &Timing, lim: &Limits, materials: &[Material], sizes: &[f64], speed: f64) -> Result<Vec<Estimate>, String> {
    let (_, data, _) = pick(materials, prog)?;
    let bbox = bounds(prog)?;
    let one = |&voxel: &f64| {
        let o = HeatOptions { voxel, cores: 1, chamber: None, room: ROOM, max_seconds: f64::MAX };
        let mut sim = Sim::new(&bbox, voxel, WINDOW, data.glass_temperature, true);
        Run { prog, timing, lim, data, o }.run(&mut sim, &bbox, &mut Found::default(), &mut None)?;
        let blocks = sim.bx * sim.by * (sim.top / BLOCK + 1);
        let memory = (sim.plane * sim.nz * 7 + blocks * 5) as f64 * 4.0 / 1e6;
        Ok(Estimate { voxel_mm: voxel, steps: sim.steps, work: sim.work, seconds: sim.work / speed, memory_mb: memory })
    };
    sizes.iter().map(one).collect()
}

/// `plan` gets the temperatures for the calculation of the movement. `short`: the layers with the risk R3 in the `fast` mode (object, first layer, last layer).
pub fn heat(prog: &Program, timing: &Timing, lim: &Limits, materials: &[Material], short: &[(i32, i32, i32)], o: &HeatOptions, plan: &mut Option<Plan>) -> Result<Heat, String> {
    let (filament, data, mut warnings) = pick(materials, prog)?;
    let bbox = bounds(prog)?;
    let mut sim = Sim::new(&bbox, o.voxel, WINDOW, data.glass_temperature, false);
    let mut found = Found::default();
    let done = Run { prog, timing, lim, data, o: o.clone() }.run(&mut sim, &bbox, &mut found, plan)?;
    let below = found.layers;
    let bond = sim.bond_result();
    if o.chamber.is_none() {
        warnings.push("temperature in the chamber: calculated from the plate and the chamber fan, not measured".into());
    }

    let limit = data.glass_temperature.max(bed(prog)) + SOFT;
    let is_short = |object: i32, layer: i32| short.iter().any(|s| s.0 == object && (s.1..=s.2).contains(&layer));
    let like = materials.iter().any(|m| m.filament == filament && m.is_like("heat"));
    let mut risks: Vec<HeatRisk> = Vec::new();
    let mut hot: Vec<(i32, i32)> = Vec::new();
    let (mut sum, mut weight, mut hottest) = (0.0, 0.0, 0.0f64);
    for (&(object, layer), b) in &below {
        let value = b.sum / b.weight;
        sum += b.sum;
        weight += b.weight;
        hottest = hottest.max(value);
        if value <= limit {
            continue;
        }
        hot.push((object, layer));
        let in_fast = is_short(object, layer);
        match risks.last_mut() {
            Some(r) if r.object.unwrap_or(-1) == object && r.to_layer + 1 == layer && r.in_fast == in_fast => {
                r.to_layer = layer;
                r.value = r.value.max(value);
            }
            _ => risks.push(HeatRisk {
                risk: "R3", kind: "soft_layer", confidence: if like { Confidence::Low } else { Confidence::Medium },
                line: b.line, layer, to_layer: layer, time_s: b.time_s, position: b.position,
                object: (object >= 0).then_some(object), filament: b.tool + 1,
                value, limit, unit: "°C", in_fast,
            }),
        }
    }
    risks.sort_by(|a, b| b.value.total_cmp(&a.value).then(a.line.cmp(&b.line)));
    let count = risks.len();
    risks.truncate(20);
    let only_fast = short.iter().filter(|s| !hot.iter().any(|h| h.0 == s.0 && (s.1..=s.2).contains(&h.1))).map(|s| [s.1, s.2]).collect();
    Ok(Heat {
        voxel_mm: o.voxel,
        window_mm: sim.nz as f64 * o.voxel,
        step_s: o.voxel * o.voxel / (8.0 * data.diffusivity()),
        steps: sim.steps,
        work: sim.work,
        plastic_mm3: done.plastic,
        chamber_c: o.chamber.unwrap_or(done.chamber[0]),
        chamber_range_c: [done.chamber[1], done.chamber[2]],
        chamber_source: if o.chamber.is_some() { "option" } else { "calculated" },
        filament,
        data,
        plate_c: bed(prog),
        bead_c: found.beads.iter().map(|b| b.0 / b.1).collect(),
        found: below.iter().map(|(k, b)| (*k, b.sum / b.weight)).collect(),
        below_mean_c: sum / f64::max(weight, 1e-9),
        below_hottest_c: hottest,
        soft_c: limit,
        bond,
        risks,
        count,
        only_fast,
        warnings,
    })
}

/// The last temperature of the plate that is not off.
fn bed(prog: &Program) -> f64 {
    prog.events.iter().rev().find_map(|e| if let Event::Temp { target, bed: true, .. } = e { (*target > 0.0).then_some(*target) } else { None }).unwrap_or(25.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    const RATES: Rates = Rates { solid: 0.125, air: 0.0, still: 0.0, chamber: 25.0, bed: 55.0 };

    /// A full block, `n` voxels in x and y and `nz` high, with one temperature.
    fn cube(n: usize, nz: usize, s: f64, window: f64, temp: f32) -> Sim {
        let mm = n as f64 * s;
        let mut sim = Sim::new(&BBox { x0: 0.0, y0: 0.0, x1: mm, y1: mm }, s, window, 60.0, false);
        sim.audit = Some([0.0; 3]);
        for z in 0..nz {
            sim.go_to(z);
            for y in 1..=n {
                for x in 1..=n {
                    sim.put(x, y, z, 1.0, temp);
                }
            }
        }
        sim
    }

    /// Heat in = heat that is still there + heat to the air + heat to the plate.
    fn balance(sim: &Sim) -> f64 {
        let a = sim.audit.unwrap();
        (a[0] - sim.heat() - a[1] - a[2]) / a[0]
    }

    #[test]
    fn one_voxel_cools_like_the_formula() {
        // No flow to other plastic: T = chamber + (T0 - chamber)·exp(-5 sides · rate · steps)
        let mut sim = cube(1, 1, 0.2, 3.2, 200.0);
        let r = Rates { solid: 0.0, air: 0.002, ..RATES };
        for _ in 0..100 {
            sim.step(&r, 0.1, 1);
        }
        let want = 25.0 + 175.0 * (-5.0f64 * 0.002 * 100.0).exp();
        assert!((sim.at(1, 1, 0).0 as f64 - want).abs() < 0.5, "{} {want}", sim.at(1, 1, 0).0);
    }

    #[test]
    fn a_slab_on_the_plate_cools_like_the_formula() {
        // Plate on one side, no flow on the other: the Fourier series of a slab.
        let nz = 16;
        let mut sim = cube(8, nz, 0.2, 3.2, 200.0);
        let steps = 400;
        for _ in 0..steps {
            sim.step(&RATES, 0.1, 1);
        }
        let time = 0.125 * steps as f64 / (nz * nz) as f64; // diffusivity · t / height²
        for z in [0, 7, 15] {
            let x = (z as f64 + 0.5) / nz as f64;
            let series: f64 = (0..50).map(|n| {
                let k = (n as f64 + 0.5) * std::f64::consts::PI;
                2.0 / k * (k * x).sin() * (-k * k * time).exp()
            }).sum();
            let want = 55.0 + 145.0 * series;
            let got = sim.at(4, 4, z).0 as f64;
            assert!((got - want).abs() < 1.0, "voxel {z}: {got} {want}");
        }
        assert!(balance(&sim).abs() < 1e-4, "{}", balance(&sim));
    }

    #[test]
    fn blocks_below_the_window_give_the_same_result() {
        let r = Rates { air: 0.003, still: 0.003, ..RATES };
        let run = |window: f64| {
            let mut sim = cube(12, 4, 0.2, window, 200.0);
            for z in 4..48 {
                sim.go_to(z);
                for y in 1..=12 {
                    for x in 1..=12 {
                        sim.put(x, y, z, 1.0, 200.0);
                    }
                }
                for _ in 0..40 {
                    sim.step(&r, 0.1, 1);
                }
            }
            assert!(balance(&sim).abs() < 1e-3, "{}", balance(&sim));
            sim
        };
        let (all, some) = (run(20.0), run(3.2));
        assert!(all.base == 0 && some.base > 20);
        for z in [47, 44, 40, 36] {
            let (a, b) = (all.at(6, 6, z).0, some.at(6, 6, z).0);
            assert!((a - b).abs() < 1.0, "voxel {z}: {a} {b}");
        }
        // Deep in the print a block has the mean of its voxels.
        let (a, b) = (all.at(6, 6, 10).0, some.at(6, 6, 10).0);
        assert!((a - b).abs() < 3.0, "deep: {a} {b}");
    }

    #[test]
    fn two_cores_give_the_same_result() {
        let run = |cores| {
            let mut sim = cube(200, 8, 0.2, 3.2, 200.0);
            for _ in 0..5 {
                sim.step(&Rates { air: 0.01, ..RATES }, 0.1, cores);
            }
            assert!(sim.active > FOR_THREADS);
            sim.temp.iter().map(|t| t.to_bits()).collect::<Vec<_>>()
        };
        assert!(run(1) == run(2));
    }

    #[test]
    fn a_closed_space_has_no_open_sides() {
        let mut sim = Sim::new(&BBox { x0: 0.0, y0: 0.0, x1: 4.0, y1: 4.0 }, 0.2, 3.2, 60.0, false);
        for z in 0..5 {
            sim.go_to(z);
            for y in 1..=10 {
                for x in 1..=10 {
                    if x == 1 || y == 1 || x == 10 || y == 10 {
                        sim.put(x, y, z, 1.0, 200.0);
                    }
                }
            }
        }
        sim.update_sides();
        let sides = |z: usize| sim.sides[z * sim.plane + 5 * sim.nx + 1];
        assert_eq!((sides(1), sides(4)), (1.0, 3.0)); // only outside; then outside, inside and above
    }

    #[test]
    fn a_bead_can_be_in_two_layers_of_voxels() {
        let p = height_parts(0.28, 0.48, 0.2);
        assert_eq!(p.iter().map(|p| p.0).collect::<Vec<_>>(), [1, 2]);
        assert!((p[0].1 - 0.6).abs() < 1e-6 && (p[1].1 - 0.4).abs() < 1e-6);
        assert_eq!(height_parts(0.0, 0.2, 0.2).len(), 1);
    }

    fn air(bed: f64, room: f64, auto: bool, hours: f64) -> f64 {
        let mut c = Chamber::new(room);
        c.bed = bed;
        c.auto = auto.then_some((35.0, 40.0));
        c.go_to(hours * 3600.0);
        c.air
    }

    /// Temperatures that users measured in the closed printer, with the plate, the room, and the automatic chamber fan.
    #[test]
    fn chamber_like_the_measurements() {
        for (bed, room, auto, measured) in [(55.0, 16.0, true, 35.0), (55.0, 22.0, false, 40.0), (100.0, 22.0, false, 50.0), (110.0, 21.0, false, 55.0)] {
            let t = air(bed, room, auto, 4.0);
            assert!((t - measured).abs() < 5.0, "plate {bed}, room {room}: {t} and not {measured}");
        }
    }

    /// Our printer, 2026-12-19: ABS, plate 90 °C, no chamber fan. Minutes and the temperature that the printer reported.
    #[test]
    fn chamber_like_our_print() {
        let mut c = Chamber::new(23.0);
        (c.air, c.bed) = (28.0, 90.0);
        for (minutes, measured) in [(6.0, 33.0), (12.0, 36.0), (18.0, 38.0), (24.0, 39.0), (30.0, 40.0), (39.0, 41.0)] {
            c.go_to(minutes * 60.0);
            assert!((c.air - measured).abs() < 1.5, "{minutes} min: {} and not {measured}", c.air);
        }
    }

    #[test]
    fn chamber_fan_and_time() {
        let (auto, off) = (air(55.0, 23.0, true, 4.0), air(55.0, 23.0, false, 4.0));
        assert!((35.0..37.0).contains(&auto) && off > auto + 2.0, "{auto} {off}");
        assert!(air(55.0, 23.0, false, 0.1) < off - 10.0);
        let mut c = Chamber::new(23.0);
        (c.bed, c.fan) = (100.0, 1.0);
        c.go_to(4.0 * 3600.0);
        assert!(c.air < air(100.0, 23.0, false, 4.0) - 10.0);
    }
}
