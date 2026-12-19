//! Deposition raster: where material lands, which colour ends up on top, whether the nozzle
//! ever runs into plastic that is already there, and how quickly each spot gets a new layer on
//! top of it (too quickly = the layer below has not cooled).

use crate::config::Limits;
use crate::machine::{Event, MoveKind, Program, Section};
use crate::planner::Timing;
use serde::Serialize;

#[derive(Debug, Clone, Copy, Serialize)]
pub struct BBox {
    pub x0: f64,
    pub y0: f64,
    pub x1: f64,
    pub y1: f64,
}

impl BBox {
    /// Bounding box of all extrusion in the print section, plus a margin.
    pub fn of_print(prog: &Program, margin: f64) -> Option<BBox> {
        let mut b = BBox { x0: f64::MAX, y0: f64::MAX, x1: f64::MIN, y1: f64::MIN };
        let mut any = false;
        for ev in &prog.events {
            if let Event::Move(m) = ev {
                if m.kind == MoveKind::Extrude && m.section == Section::Print {
                    for p in [m.from, m.to] {
                        b.x0 = b.x0.min(p[0]);
                        b.y0 = b.y0.min(p[1]);
                        b.x1 = b.x1.max(p[0]);
                        b.y1 = b.y1.max(p[1]);
                    }
                    any = true;
                }
            }
        }
        any.then(|| BBox { x0: b.x0 - margin, y0: b.y0 - margin, x1: b.x1 + margin, y1: b.y1 + margin })
    }
}

#[derive(Debug, Clone, Copy)]
pub struct RasterOptions {
    /// Cell size (mm).
    pub cell: f64,
    /// Radius of the nozzle's flat tip (mm). Above it the nozzle is modelled as a 45° cone.
    pub tip_radius: f64,
    /// Height tolerance (mm) before material counts as being in the nozzle's way.
    pub eps: f64,
    pub collisions: bool,
}

impl Default for RasterOptions {
    fn default() -> Self {
        RasterOptions { cell: 0.1, tip_radius: 0.4, eps: 0.02, collisions: true }
    }
}

#[derive(Debug, Clone, Copy, Serialize)]
pub struct CollisionAt {
    pub line: u32,
    pub x: f64,
    pub y: f64,
    pub z: f64,
    pub depth_mm: f64,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct RasterStats {
    pub deposited_mm3: f64,
    pub outside_mm3: f64,
    /// Path samples (0.1 mm apart) where the nozzle would cut into existing plastic.
    pub collision_samples: u64,
    pub collision_moves: u64,
    pub max_interference_mm: f64,
    pub worst_collision: Option<CollisionAt>,
    pub first_collision_lines: Vec<u32>,
    /// Cells that received a new layer on top of an earlier one.
    pub reheat_cells: u64,
    /// Percentiles of the time between a spot's layer and the next layer on top of it (s).
    pub reheat_p1_s: f64,
    pub reheat_p5_s: f64,
    pub reheat_p50_s: f64,
    /// Share of re-covered area that got its next layer sooner than the minimum layer time.
    pub reheat_below_min_frac: f64,
    pub min_layer_time_s: f64,
}

pub struct Grid {
    pub bbox: BBox,
    pub cell: f64,
    pub nx: usize,
    pub ny: usize,
    pub height: Vec<f32>,
    pub top: Vec<i8>,
    // Separate top view for quality scoring only, allocated on the first print aid.
    // The main raster always includes every bead for collisions and equivalence.
    model: Option<(Vec<i8>, Vec<f32>)>,
    pub last_t: Vec<f32>,
    pub vol: Vec<Vec<f32>>,
    coarse: Vec<f32>,
    cf: usize,
    cnx: usize,
    cny: usize,
    pub max_h: f64,
    scratch: Vec<usize>,
}

const HBINS: usize = 160;
fn hbin(t: f64) -> usize {
    // 20 bins per decade from 0.01 s
    let v = ((t.max(1e-3).log10() + 2.0) * 20.0).floor();
    (v.max(0.0) as usize).min(HBINS - 1)
}
fn hbin_lo(b: usize) -> f64 {
    10f64.powf(b as f64 / 20.0 - 2.0)
}

/// Histogram of times. Neighbouring cells often fall in the same bin, so it remembers the last bin and the
/// times that are certainly in it: `hbin` (a logarithm) runs only for the others. The counts are the same.
struct Hist {
    n: [u64; HBINS],
    /// Per bin, the times that are certainly in it: a little inside its edges, where rounding cannot change the bin.
    sure: [(f64, f64); HBINS],
    bin: usize,
}

impl Hist {
    fn new() -> Hist {
        let sure = std::array::from_fn(|b| {
            let lo = if b == 0 { f64::NEG_INFINITY } else { hbin_lo(b) * (1.0 + 1e-9) };
            let hi = if b == HBINS - 1 { f64::INFINITY } else { hbin_lo(b + 1) * (1.0 - 1e-9) };
            (lo, hi)
        });
        Hist { n: [0; HBINS], sure, bin: 0 }
    }

    fn add(&mut self, t: f64) {
        let (lo, hi) = self.sure[self.bin];
        if !(t > lo && t < hi) {
            self.bin = hbin(t);
        }
        self.n[self.bin] += 1;
    }
}

impl Grid {
    pub fn new(bbox: BBox, cell: f64) -> Grid {
        let nx = ((bbox.x1 - bbox.x0) / cell).ceil().max(1.0) as usize;
        let ny = ((bbox.y1 - bbox.y0) / cell).ceil().max(1.0) as usize;
        let cf = 5;
        let (cnx, cny) = (nx.div_ceil(cf), ny.div_ceil(cf));
        Grid {
            bbox,
            cell,
            nx,
            ny,
            height: vec![0.0; nx * ny],
            top: vec![-1; nx * ny],
            model: None,
            last_t: vec![-1.0; nx * ny],
            vol: Vec::new(),
            coarse: vec![0.0; cnx * cny],
            cf,
            cnx,
            cny,
            max_h: 0.0,
            scratch: Vec::with_capacity(64),
        }
    }

    fn idx(&self, x: f64, y: f64) -> Option<usize> {
        let ix = ((x - self.bbox.x0) / self.cell).floor();
        let iy = ((y - self.bbox.y0) / self.cell).floor();
        if ix < 0.0 || iy < 0.0 || ix >= self.nx as f64 || iy >= self.ny as f64 {
            None
        } else {
            Some(iy as usize * self.nx + ix as usize)
        }
    }

    fn cells_within(&mut self, x: f64, y: f64, r: f64) {
        self.scratch.clear();
        let c = self.cell;
        let ix0 = (((x - r - self.bbox.x0) / c).floor().max(0.0)) as usize;
        let iy0 = (((y - r - self.bbox.y0) / c).floor().max(0.0)) as usize;
        let ix1 = (((x + r - self.bbox.x0) / c).floor()).min(self.nx as f64 - 1.0);
        let iy1 = (((y + r - self.bbox.y0) / c).floor()).min(self.ny as f64 - 1.0);
        if ix1 < 0.0 || iy1 < 0.0 {
            return;
        }
        let (ix1, iy1) = (ix1 as usize, iy1 as usize);
        let r2 = r * r;
        for iy in iy0..=iy1 {
            let cy = self.bbox.y0 + (iy as f64 + 0.5) * c - y;
            for ix in ix0..=ix1 {
                let cx = self.bbox.x0 + (ix as f64 + 0.5) * c - x;
                if cx * cx + cy * cy <= r2 {
                    self.scratch.push(iy * self.nx + ix);
                }
            }
        }
    }

    /// How deep the toolhead (everything above the nozzle) at (x, y, z) would sit in existing material.
    fn head_interference(&self, x: f64, y: f64, z: f64, head_h: f64, head_r: f64) -> Option<f64> {
        if z + head_h >= self.max_h {
            return None;
        }
        let cc = self.cell * self.cf as f64;
        let mut depth: f64 = 0.0;
        for cy in 0..self.cny {
            let dy = self.bbox.y0 + (cy as f64 + 0.5) * cc - y;
            if dy.abs() > head_r {
                continue;
            }
            for cx in 0..self.cnx {
                let h = self.coarse[cy * self.cnx + cx] as f64;
                if h <= z + head_h {
                    continue;
                }
                let dx = self.bbox.x0 + (cx as f64 + 0.5) * cc - x;
                if dx * dx + dy * dy <= head_r * head_r {
                    depth = depth.max(h - z - head_h);
                }
            }
        }
        (depth > 0.0).then_some(depth)
    }

    /// How deep the nozzle at (x, y, z) would cut into existing material, if at all.
    fn interference(&self, x: f64, y: f64, z: f64, tip: f64, eps: f64) -> Option<f64> {
        if z + eps >= self.max_h {
            return None;
        }
        let reach = tip + (self.max_h - z);
        // coarse pre-check
        let cc = self.cell * self.cf as f64;
        let cx0 = (((x - reach - self.bbox.x0) / cc).floor().max(0.0)) as usize;
        let cy0 = (((y - reach - self.bbox.y0) / cc).floor().max(0.0)) as usize;
        let cx1 = ((x + reach - self.bbox.x0) / cc).floor();
        let cy1 = ((y + reach - self.bbox.y0) / cc).floor();
        if cx1 < 0.0 || cy1 < 0.0 {
            return None;
        }
        let (cx1, cy1) = ((cx1 as usize).min(self.cnx - 1), (cy1 as usize).min(self.cny - 1));
        let mut hit = false;
        'o: for cy in cy0..=cy1 {
            for cx in cx0..=cx1 {
                if self.coarse[cy * self.cnx + cx] as f64 > z + eps {
                    hit = true;
                    break 'o;
                }
            }
        }
        if !hit {
            return None;
        }
        let c = self.cell;
        let ix0 = (((x - reach - self.bbox.x0) / c).floor().max(0.0)) as usize;
        let iy0 = (((y - reach - self.bbox.y0) / c).floor().max(0.0)) as usize;
        let ix1 = (((x + reach - self.bbox.x0) / c).floor() as usize).min(self.nx - 1);
        let iy1 = (((y + reach - self.bbox.y0) / c).floor() as usize).min(self.ny - 1);
        let mut depth: f64 = 0.0;
        for iy in iy0..=iy1 {
            let dy = self.bbox.y0 + (iy as f64 + 0.5) * c - y;
            for ix in ix0..=ix1 {
                let h = self.height[iy * self.nx + ix] as f64;
                if h <= z + eps {
                    continue;
                }
                let dx = self.bbox.x0 + (ix as f64 + 0.5) * c - x;
                let d = (dx * dx + dy * dy).sqrt();
                if d > reach {
                    continue;
                }
                let allowed = z + (d - tip).max(0.0);
                if h > allowed + eps {
                    depth = depth.max(h - allowed);
                }
            }
        }
        (depth > 0.0).then_some(depth)
    }

    #[allow(clippy::too_many_arguments)]
    fn stamp(
        &mut self,
        x: f64,
        y: f64,
        z: f64,
        w: f64,
        share: f64,
        tool: i32,
        auxiliary: bool,
        t: f64,
        lh: f64,
        st: &mut RasterStats,
        hist: &mut Hist,
        min_lt: f64,
        below: &mut u64,
    ) {
        let r = (w * 0.5).max(self.cell * 0.5);
        self.cells_within(x, y, r);
        if self.scratch.is_empty() {
            if let Some(i) = self.idx(x, y) {
                self.scratch.push(i);
            } else {
                st.outside_mm3 += share;
                return;
            }
        }
        let ti = tool.max(0) as usize;
        while self.vol.len() <= ti {
            self.vol.push(vec![0.0; self.nx * self.ny]);
        }
        let each = share / self.scratch.len() as f64;
        let new_level = 0.25 * lh.max(0.02);
        if auxiliary && self.model.is_none() {
            self.model = Some((self.top.clone(), self.height.clone()));
        }
        for k in 0..self.scratch.len() {
            let i = self.scratch[k];
            if !auxiliary {
                if let Some((tools, heights)) = &mut self.model {
                    let prev = heights[i] as f64;
                    if z > prev + new_level {
                        heights[i] = z as f32;
                    }
                    if z >= prev - self.cell.min(0.05) {
                        tools[i] = tool as i8;
                    }
                }
            }
            let h = self.height[i] as f64;
            if z > h + new_level {
                if h > 0.0 && self.last_t[i] >= 0.0 && z - h <= 1.6 * lh.max(0.02) {
                    let dt = t - self.last_t[i] as f64;
                    hist.add(dt);
                    st.reheat_cells += 1;
                    if dt < min_lt {
                        *below += 1;
                    }
                }
                self.height[i] = z as f32;
                self.top[i] = tool as i8;
                let (ix, iy) = (i % self.nx, i / self.nx);
                let ci = (iy / self.cf) * self.cnx + ix / self.cf;
                if (self.coarse[ci] as f64) < z {
                    self.coarse[ci] = z as f32;
                }
                if z > self.max_h {
                    self.max_h = z;
                }
            } else if z >= h - self.cell.min(0.05) {
                self.top[i] = tool as i8;
            }
            self.last_t[i] = t as f32;
            self.vol[ti][i] += each as f32;
        }
        st.deposited_mm3 += share;
    }

    pub fn tool_volume(&self, tool: usize) -> f64 {
        self.vol.get(tool).map(|v| v.iter().map(|&x| x as f64).sum()).unwrap_or(0.0)
    }

    /// Top view coloured by the filament on top, shaded by height.
    pub fn write_top_png(&self, lim: &Limits, path: &std::path::Path) -> std::io::Result<()> {
        let step = (self.nx / 2400).max(1);
        let (w, h) = (self.nx / step, self.ny / step);
        let mut rgb = vec![0u8; w * h * 3];
        let maxh = self.max_h.max(1e-6);
        for py in 0..h {
            let iy = self.ny - 1 - py * step;
            for px in 0..w {
                let i = iy * self.nx + px * step;
                let o = (py * w + px) * 3;
                if self.top[i] < 0 {
                    rgb[o..o + 3].copy_from_slice(&[24, 24, 28]);
                } else {
                    let c = lim.color_rgb(self.top[i] as i32);
                    let s = 0.55 + 0.45 * (self.height[i] as f64 / maxh);
                    for k in 0..3 {
                        rgb[o + k] = (c[k] as f64 * s).min(255.0) as u8;
                    }
                }
            }
        }
        crate::png::write_rgb(path, w, h, &rgb)
    }
}

pub fn rasterize(prog: &Program, timing: &Timing, lim: &Limits, bbox: BBox, o: &RasterOptions) -> (Grid, RasterStats) {
    let mut g = Grid::new(bbox, o.cell);
    let mut st = RasterStats { min_layer_time_s: lim.min_layer_time(0), ..Default::default() };
    let mut hist = Hist::new();
    let mut below = 0u64;
    let min_lt = lim.min_layer_time(0);
    let auxiliary: Vec<bool> = prog.roles.iter().map(|role| {
        let role = role.to_ascii_lowercase();
        ["support", "brim", "skirt", "prime tower", "raft"].iter().any(|s| role.starts_with(s))
    }).collect();
    for (i, ev) in prog.events.iter().enumerate() {
        let Event::Move(m) = ev else { continue };
        if matches!(m.kind, MoveKind::Retract | MoveKind::Unretract) {
            continue;
        }
        let (t0, dt) = (timing.start[i], timing.dur[i]);
        if o.collisions && m.section == Section::Print {
            let len = m.xyz_len();
            let n = (len / 0.1).ceil().max(1.0) as usize;
            let mut worst: f64 = 0.0;
            let mut at = (0.0, 0.0, 0.0);
            let mut hits = 0;
            for k in 1..=n {
                let f = k as f64 / n as f64;
                let x = m.from[0] + (m.to[0] - m.from[0]) * f;
                let y = m.from[1] + (m.to[1] - m.from[1]) * f;
                let z = m.from[2] + (m.to[2] - m.from[2]) * f;
                let nozzle = g.interference(x, y, z, o.tip_radius, o.eps);
                let head = g.head_interference(x, y, z, lim.nozzle_height - 1.0, lim.head_radius);
                if let Some(d) = nozzle.into_iter().chain(head).reduce(f64::max) {
                    hits += 1;
                    if d > worst {
                        worst = d;
                        at = (x, y, z);
                    }
                }
            }
            if hits > 0 {
                st.collision_samples += hits;
                st.collision_moves += 1;
                if st.first_collision_lines.len() < 20 {
                    st.first_collision_lines.push(m.line);
                }
                if worst > st.max_interference_mm {
                    st.max_interference_mm = worst;
                    st.worst_collision = Some(CollisionAt { line: m.line, x: at.0, y: at.1, z: at.2, depth_mm: worst });
                }
            }
        }
        if m.kind != MoveKind::Extrude {
            continue;
        }
        let vol = m.de * lim.filament_area(m.tool);
        let aux = auxiliary[m.role as usize];
        let len = m.xy_len();
        let lh = m.layer_height.max(0.02);
        if len < 1e-6 {
            g.stamp(m.to[0], m.to[1], m.to[2], lim.nozzle_diameter, vol, m.tool, aux, t0 + dt, lh, &mut st, &mut hist, min_lt, &mut below);
            continue;
        }
        let w = if m.width > 0.0 { m.width } else { (vol / (len * lh)).clamp(0.05, 3.0) };
        let step = o.cell * 0.5;
        let n = (len / step).ceil().max(1.0) as usize;
        let share = vol / n as f64;
        for k in 0..n {
            let f = (k as f64 + 0.5) / n as f64;
            let x = m.from[0] + (m.to[0] - m.from[0]) * f;
            let y = m.from[1] + (m.to[1] - m.from[1]) * f;
            let z = m.from[2] + (m.to[2] - m.from[2]) * f;
            g.stamp(x, y, z, w, share, m.tool, aux, t0 + dt * f, lh, &mut st, &mut hist, min_lt, &mut below);
        }
    }
    let total: u64 = hist.n.iter().sum();
    if total > 0 {
        let pct = |p: f64| -> f64 {
            let target = (total as f64 * p).ceil() as u64;
            let mut acc = 0;
            for (b, &c) in hist.n.iter().enumerate() {
                acc += c;
                if acc >= target {
                    return hbin_lo(b);
                }
            }
            hbin_lo(HBINS - 1)
        };
        st.reheat_p1_s = pct(0.01);
        st.reheat_p5_s = pct(0.05);
        st.reheat_p50_s = pct(0.5);
        st.reheat_below_min_frac = below as f64 / total as f64;
    }
    (g, st)
}

#[derive(Debug, Clone, Serialize)]
pub struct ToolEq {
    pub tool: usize,
    pub ref_mm3: f64,
    pub cand_mm3: f64,
    /// Share of this filament that sits somewhere else (0 = identical, 1 = disjoint), per 0.1 mm cell.
    pub misplaced_frac: f64,
    /// Same, on 1 mm blocks: tolerant of different infill patterns.
    pub misplaced_1mm_frac: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Equivalence {
    pub tools: Vec<ToolEq>,
    pub covered_ref: u64,
    pub covered_cand: u64,
    pub covered_both: u64,
    /// Share of the footprint covered in both files.
    pub footprint_agreement: f64,
    /// Share of cells covered in both whose top colour matches: "does it look the same from above".
    pub top_color_agreement: f64,
    pub height_mean_abs_diff_mm: f64,
    /// Share of covered cells whose top height differs by more than 0.05 mm.
    pub height_differs_frac: f64,
    /// Share of the reference's *details* that survive: see `detail_kept`.
    pub detail_kept: f64,
    pub detail_kept_worst: f64,
    pub detail_cells: u64,
    pub model: ModelDetail,
}

#[derive(Debug, Clone, Serialize)]
pub struct ModelDetail {
    pub footprint_agreement: f64,
    pub detail_kept: f64,
    pub detail_kept_worst: f64,
    pub detail_regions: Vec<DetailRegion>,
    pub strokes: Strokes,
}

/// Connected pieces of the reference's detail that the candidate does not have at all: see `lost_strokes`.
#[derive(Debug, Clone, Default, Serialize)]
pub struct Strokes {
    pub detail_mm2: f64,
    pub lost_mm2: f64,
    /// `lost_mm2` as a share of `detail_mm2`.
    pub lost_share: f64,
    pub lost_count: u64,
    /// Bed bounds and area of the largest lost pieces.
    pub largest: Vec<LostStroke>,
}

#[derive(Debug, Clone, Serialize)]
pub struct LostStroke {
    pub bounds_mm: [f64; 4],
    pub area_mm2: f64,
}

/// Bounds in bed coordinates, and counts of differing edge samples in this tile.
#[derive(Debug, Clone, Serialize)]
pub struct DetailRegion {
    pub bounds_mm: [f64; 4],
    pub missing: u64,
    pub extra: u64,
    pub colour: u64,
    pub height: u64,
}

/// A step in height at least this big is an edge one can see (mm).
const EDGE: f32 = 0.35;
/// Tops this far apart still count as the same: thicker layers round heights.
const SAME_HEIGHT: f32 = 0.3;

/// Of the cells next to an edge in `a` (its outline, a change of colour or a step in height), the share that
/// `b` gets right. Unlike the whole-surface numbers it is not drowned out by large blank areas.
/// Returns (share kept, share kept in the worst fifth of the 5 mm squares that hold details, cells looked at).
/// The worst squares matter: a title can be ruined while a large QR code beside it is fine.
pub fn detail_kept(a: &Grid, b: &Grid) -> (f64, f64, u64) {
    detail_analysis(a, b, false).0
}

fn surface(g: &Grid, model_only: bool) -> (&[i8], &[f32]) {
    if model_only {
        if let Some((tools, heights)) = &g.model {
            return (tools, heights);
        }
    }
    (&g.top, &g.height)
}

/// Strokes of `a` that are not in `b`. `detail_kept` counts cells beside edges, so one lost stroke between many good
/// ones hardly changes it, and lines that are only a little wider do. Here, as in look.py, a cell is lost only if no
/// cell of `b` within one cell has its filament and height. Lost cells that touch make a piece. A piece counts only if
/// it is at least 0.3 mm wide somewhere: a thinner one is the edge of a stroke that is still there.
/// Detail is what is not the main surface: another filament than the most common one, or another height.
pub fn lost_strokes(a: &Grid, b: &Grid, model_only: bool) -> Strokes {
    let (nx, ny) = (a.nx, a.ny);
    let (at, ah) = surface(a, model_only);
    let (bt, bh) = surface(b, model_only);
    let level = |h: f32| (h / SAME_HEIGHT).round() as i32;
    let mut seen = std::collections::BTreeMap::new();
    for i in (0..nx * ny).filter(|&i| at[i] >= 0) {
        *seen.entry((at[i], level(ah[i]))).or_insert(0u64) += 1;
    }
    let Some((&(tool, lv), _)) = seen.iter().max_by_key(|e| *e.1) else {
        return Strokes::default();
    };
    let detail = |i: usize| at[i] >= 0 && (at[i] != tool || (ah[i] - lv as f32 * SAME_HEIGHT).abs() > SAME_HEIGHT);
    let around = |i: usize| {
        let (x, y) = (i % nx, i / nx);
        (y.saturating_sub(1)..(y + 2).min(ny)).flat_map(move |v| (x.saturating_sub(1)..(x + 2).min(nx)).map(move |u| v * nx + u))
    };
    let total = (0..nx * ny).filter(|&i| detail(i)).count() as f64;
    let mut lost: Vec<bool> = (0..nx * ny)
        .map(|i| detail(i) && !around(i).any(|k| bt[k] == at[i] && (bh[k] - ah[i]).abs() <= SAME_HEIGHT))
        .collect();
    let width = (0.3 / a.cell).round().max(1.0) as usize;
    let wide: Vec<bool> = (0..nx * ny)
        .map(|i| i % nx + width <= nx && i / nx + width <= ny && (0..width * width).all(|k| lost[i + k / width * nx + k % width]))
        .collect();
    let area = a.cell * a.cell;
    let mut pieces = Vec::new();
    for start in 0..nx * ny {
        if !lost[start] {
            continue;
        }
        lost[start] = false;
        let (mut todo, mut cells, mut counts) = (vec![start], 0u64, false);
        let (mut x0, mut y0, mut x1, mut y1) = (nx, ny, 0, 0);
        while let Some(i) = todo.pop() {
            cells += 1;
            counts |= wide[i];
            (x0, y0, x1, y1) = (x0.min(i % nx), y0.min(i / nx), x1.max(i % nx + 1), y1.max(i / nx + 1));
            for k in around(i) {
                if lost[k] {
                    lost[k] = false;
                    todo.push(k);
                }
            }
        }
        if counts {
            let (px, py) = (|x: usize| a.bbox.x0 + x as f64 * a.cell, |y: usize| a.bbox.y0 + y as f64 * a.cell);
            pieces.push(LostStroke { bounds_mm: [px(x0), py(y0), px(x1), py(y1)], area_mm2: cells as f64 * area });
        }
    }
    pieces.sort_by(|x, y| y.area_mm2.total_cmp(&x.area_mm2));
    let lost_mm2 = pieces.iter().fold(0.0, |s, p| s + p.area_mm2);
    let lost_count = pieces.len() as u64;
    pieces.truncate(5);
    Strokes { detail_mm2: total * area, lost_mm2, lost_share: lost_mm2 / (total * area).max(1e-9), lost_count, largest: pieces }
}

fn detail_analysis(a: &Grid, b: &Grid, model_only: bool) -> ((f64, f64, u64), Vec<DetailRegion>) {
    let (nx, ny) = (a.nx, a.ny);
    let (at, ah) = surface(a, model_only);
    let (bt, bh) = surface(b, model_only);
    let differs = |i: usize, j: usize| at[i] != at[j] || (ah[i] - ah[j]).abs() >= EDGE;
    let reach = (0.2 / a.cell).round().max(1.0) as usize;
    let mut near = vec![false; nx * ny];
    for y in 0..ny {
        for x in 0..nx {
            let i = y * nx + x;
            if x + 1 < nx && differs(i, i + 1) {
                for k in (x + 1).saturating_sub(reach)..(x + 1 + reach).min(nx) {
                    near[y * nx + k] = true;
                }
            }
            if y + 1 < ny && differs(i, i + nx) {
                for k in (y + 1).saturating_sub(reach)..(y + 1 + reach).min(ny) {
                    near[k * nx + x] = true;
                }
            }
        }
    }
    let tile = (5.0 / a.cell).round().max(1.0) as usize;
    let tx = nx.div_ceil(tile);
    let mut tiles = vec![(0u64, 0u64); tx * ny.div_ceil(tile)];
    let mut differences = vec![[0u64; 4]; tiles.len()];
    let (mut n, mut lost) = (0u64, 0u64);
    for i in 0..nx * ny {
        if near[i] {
            let bad = (at[i] != bt[i] || (ah[i] - bh[i]).abs() > SAME_HEIGHT) as u64;
            let index = i / nx / tile * tx + i % nx / tile;
            let t = &mut tiles[index];
            if bad != 0 {
                let kind = if bt[i] < 0 {
                    0
                } else if at[i] < 0 {
                    1
                } else if at[i] != bt[i] {
                    2
                } else {
                    3
                };
                differences[index][kind] += 1;
            }
            (t.0, t.1) = (t.0 + 1, t.1 + bad);
            (n, lost) = (n + 1, lost + bad);
        }
    }
    if n == 0 {
        return ((1.0, 1.0, 0), vec![]);
    }
    // half the cells beside an edge belong to the background, which stays right even when the feature is gone
    let share = |n: u64, lost: u64| (1.0 - 2.0 * lost as f64 / n as f64).max(0.0);
    // squares with hardly any detail say little; leave them out unless there is nothing else
    let busy = (4.0 / a.cell) as u64;
    let mut each: Vec<f64> = tiles.iter().filter(|t| t.0 >= busy).map(|t| share(t.0, t.1)).collect();
    if each.is_empty() {
        each.push(share(n, lost));
    }
    each.sort_by(|x, y| x.total_cmp(y));
    let worst = &each[..each.len().div_ceil(5)];
    let mut indices: Vec<_> = (0..tiles.len()).filter(|&i| tiles[i].1 > 0).collect();
    indices.sort_by_key(|&i| std::cmp::Reverse(tiles[i].1));
    let regions = indices.into_iter().take(5).map(|i| {
        let x = a.bbox.x0 + (i % tx * tile) as f64 * a.cell;
        let y = a.bbox.y0 + (i / tx * tile) as f64 * a.cell;
        let side = tile as f64 * a.cell;
        let [missing, extra, colour, height] = differences[i];
        DetailRegion {
            bounds_mm: [x, y, (x + side).min(a.bbox.x1), (y + side).min(a.bbox.y1)],
            missing, extra, colour, height,
        }
    }).collect();
    ((share(n, lost), worst.iter().sum::<f64>() / worst.len() as f64, n), regions)
}

impl Grid {
    /// What `compare` needs of this grid, with the print's time, so a reference is only drawn once.
    pub fn save(&self, total_s: f64, path: &std::path::Path) -> std::io::Result<()> {
        let mut b: Vec<u8> = b"GRID3".to_vec();
        b.push(self.model.is_some() as u8);
        for v in [self.bbox.x0, self.bbox.y0, self.bbox.x1, self.bbox.y1, self.cell, self.max_h, total_s, self.vol.len() as f64] {
            b.extend(v.to_le_bytes());
        }
        b.extend(self.top.iter().map(|t| *t as u8));
        if let Some((tools, heights)) = &self.model {
            b.extend(tools.iter().map(|t| *t as u8));
            b.extend(heights.iter().flat_map(|x| x.to_le_bytes()));
        }
        for v in std::iter::once(&self.height).chain(&self.vol) {
            b.extend(v.iter().flat_map(|x| x.to_le_bytes()));
        }
        let tmp = path.with_extension(format!("tmp{}", std::process::id()));
        std::fs::write(&tmp, b)?;
        std::fs::rename(tmp, path)
    }

    /// The grid and time written by `save`; None if the file is missing or damaged.
    pub fn load(path: &std::path::Path) -> Option<(Grid, f64)> {
        let b = std::fs::read(path).ok()?;
        let (&has_model, head) = b.strip_prefix(b"GRID3")?.split_first()?;
        let f = |i: usize| head.get(i * 8..i * 8 + 8).map(|x| f64::from_le_bytes(x.try_into().unwrap()));
        let bbox = BBox { x0: f(0)?, y0: f(1)?, x1: f(2)?, y1: f(3)? };
        let mut g = Grid::new(bbox, f(4)?);
        g.max_h = f(5)?;
        let (total, tools, n) = (f(6)?, f(7)? as usize, g.nx * g.ny);
        let body = &head[64..];
        let size = n * (1 + 4 * (1 + tools) + 5 * has_model as usize);
        if has_model > 1 || body.len() != size {
            return None;
        }
        g.top = body[..n].iter().map(|t| *t as i8).collect();
        let mut data = &body[n..];
        if has_model == 1 {
            let tags = data[..n].iter().map(|t| *t as i8).collect();
            let heights = data[n..5 * n].chunks_exact(4).map(|x| f32::from_le_bytes(x.try_into().unwrap())).collect();
            g.model = Some((tags, heights));
            data = &data[5 * n..];
        }
        let mut v = data.chunks_exact(4 * n).map(|c| c.chunks_exact(4).map(|x| f32::from_le_bytes(x.try_into().unwrap())).collect());
        g.height = v.next()?;
        g.vol = v.collect();
        Some((g, total))
    }
}

pub fn compare(a: &Grid, b: &Grid) -> Equivalence {
    assert_eq!((a.nx, a.ny), (b.nx, b.ny), "grids must share a bounding box");
    let n = a.nx * a.ny;
    let (mut ca, mut cb, mut both, mut same, mut either) = (0u64, 0u64, 0u64, 0u64, 0u64);
    let (mut dh, mut hdiff) = (0.0, 0u64);
    for i in 0..n {
        let (ha, hb) = (a.height[i] > 0.0, b.height[i] > 0.0);
        ca += ha as u64;
        cb += hb as u64;
        if ha || hb {
            either += 1;
            let d = (a.height[i] - b.height[i]).abs() as f64;
            dh += d;
            if d > 0.05 {
                hdiff += 1;
            }
        }
        if ha && hb {
            both += 1;
            if a.top[i] == b.top[i] {
                same += 1;
            }
        }
    }
    let nt = a.vol.len().max(b.vol.len());
    let mut tools = Vec::new();
    let blk = (1.0 / a.cell).round().max(1.0) as usize;
    let (bx, by) = (a.nx.div_ceil(blk), a.ny.div_ceil(blk));
    for t in 0..nt {
        let va = a.vol.get(t);
        let vb = b.vol.get(t);
        let get = |v: Option<&Vec<f32>>, i: usize| v.map(|v| v[i] as f64).unwrap_or(0.0);
        let (mut sa, mut sb, mut l1) = (0.0, 0.0, 0.0);
        let mut ba = vec![0.0f64; bx * by];
        let mut bb = vec![0.0f64; bx * by];
        for i in 0..n {
            let (x, y) = (get(va, i), get(vb, i));
            sa += x;
            sb += y;
            l1 += (x - y).abs();
            let bi = (i / a.nx / blk) * bx + (i % a.nx) / blk;
            ba[bi] += x;
            bb[bi] += y;
        }
        if sa + sb < 1e-9 {
            continue;
        }
        let l1b: f64 = ba.iter().zip(&bb).map(|(x, y)| (x - y).abs()).sum();
        tools.push(ToolEq {
            tool: t,
            ref_mm3: sa,
            cand_mm3: sb,
            misplaced_frac: l1 / (sa + sb),
            misplaced_1mm_frac: l1b / (sa + sb),
        });
    }
    let ((kept, worst, cells), regions) = detail_analysis(a, b, false);
    let footprint_agreement = if either > 0 { both as f64 / either as f64 } else { 1.0 };
    let model = if a.model.is_some() || b.model.is_some() {
        let mut union = 0;
        let mut common = 0;
        for (&x, &y) in surface(a, true).1.iter().zip(surface(b, true).1) {
            union += (x > 0.0 || y > 0.0) as u64;
            common += (x > 0.0 && y > 0.0) as u64;
        }
        let ((detail_kept, detail_kept_worst, _), detail_regions) = detail_analysis(a, b, true);
        ModelDetail {
            footprint_agreement: if union > 0 { common as f64 / union as f64 } else { 1.0 },
            detail_kept, detail_kept_worst, detail_regions,
            strokes: lost_strokes(a, b, true),
        }
    } else {
        ModelDetail { footprint_agreement, detail_kept: kept, detail_kept_worst: worst, detail_regions: regions, strokes: lost_strokes(a, b, false) }
    };
    Equivalence {
        model,
        detail_kept: kept,
        detail_kept_worst: worst,
        detail_cells: cells,
        tools,
        covered_ref: ca,
        covered_cand: cb,
        covered_both: both,
        footprint_agreement,
        top_color_agreement: if both > 0 { same as f64 / both as f64 } else { 1.0 },
        height_mean_abs_diff_mm: if either > 0 { dh / either as f64 } else { 0.0 },
        height_differs_frac: if either > 0 { hdiff as f64 / either as f64 } else { 0.0 },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A white 20 x 20 mm slab, 2 mm high, with black lines of the given width on top (0 = none).
    fn slab(line: f64, height: f32) -> Grid {
        let mut g = Grid::new(BBox { x0: 0.0, y0: 0.0, x1: 24.0, y1: 24.0 }, 0.1);
        for y in 20..220 {
            for x in 20..220 {
                let i = y * g.nx + x;
                let black = (x - 20) % 40 < (line * 10.0).round() as usize;
                g.height[i] = if black { height } else { 2.0 };
                g.top[i] = black as i8;
            }
        }
        g
    }

    #[test]
    fn identical_keeps_every_detail() {
        assert_eq!(detail_kept(&slab(0.4, 2.0), &slab(0.4, 2.0)).0, 1.0);
        assert!(compare(&slab(0.4, 2.0), &slab(0.4, 2.0)).model.detail_regions.is_empty());
    }

    #[test]
    fn localises_missing_edges_and_distinguishes_print_aids() {
        let mut a = slab(0.4, 2.0);
        let mut b = slab(0.4, 2.0);
        a.bbox.x0 += 80.0;
        a.bbox.x1 += 80.0;
        a.model = Some((a.top.clone(), a.height.clone()));
        b.model = Some((b.top.clone(), b.height.clone()));
        for x in 20..30 {
            b.top[20 * b.nx + x] = -1;
            b.model.as_mut().unwrap().0[20 * b.nx + x] = -1;
            b.top[219 * b.nx + x] = -1;
        }
        let eq = compare(&a, &b);
        assert!(eq.detail_kept < eq.model.detail_kept);
        let r = eq.model.detail_regions;
        assert_eq!(r[0].bounds_mm, [80.0, 0.0, 85.0, 5.0]);
        assert_eq!((r[0].missing, r.len()), (10, 1));
    }

    #[test]
    fn lost_text_counts_even_when_most_of_the_surface_is_blank() {
        let e = compare(&slab(0.3, 2.0), &slab(0.0, 2.0));
        assert!(e.top_color_agreement > 0.9, "barely visible in the whole: {}", e.top_color_agreement);
        assert!(e.detail_kept < 0.4, "but the lines are gone: {}", e.detail_kept);
    }

    #[test]
    fn wider_lines_lose_less_than_missing_lines() {
        let (a, wide, none) = (slab(0.4, 2.0), slab(0.5, 2.0), slab(0.0, 2.0));
        assert!(detail_kept(&a, &wide).0 > detail_kept(&a, &none).0);
        assert!(detail_kept(&a, &wide).0 < 1.0);
    }

    #[test]
    fn one_lost_stroke_is_found_and_a_wider_one_is_not() {
        let a = slab(0.4, 2.0);
        let mut b = slab(0.8, 2.0);
        assert_eq!(lost_strokes(&a, &b, false).lost_count, 0);
        let wider = detail_kept(&a, &b).0;
        b = slab(0.4, 2.0);
        for y in 20..220 {
            for x in 60..64 {
                b.top[y * b.nx + x] = 0;
            }
        }
        assert!(detail_kept(&a, &b).0 > wider, "the edge score likes a lost stroke more than wider ones");
        let s = lost_strokes(&a, &b, false);
        assert_eq!(s.lost_count, 1);
        assert!((s.lost_share - 0.2).abs() < 1e-6 && (s.lost_mm2 - 8.0).abs() < 1e-6, "{s:?}");
        assert!(s.largest[0].bounds_mm.iter().zip([6.0, 2.0, 6.4, 22.0]).all(|(p, q)| (p - q).abs() < 1e-6), "{s:?}");
    }

    #[test]
    fn a_lost_raised_stroke_in_one_colour_is_found() {
        let (mut a, mut b) = (slab(0.4, 2.6), slab(0.0, 2.0));
        a.top.iter_mut().chain(&mut b.top).for_each(|t| *t = (*t).min(0));
        let s = lost_strokes(&a, &b, false);
        assert_eq!((s.lost_count, s.lost_share), (5, 1.0));
        assert_eq!(lost_strokes(&a, &a, false).lost_count, 0);
    }

    #[test]
    fn raised_detail_in_one_colour_counts() {
        let (mut a, mut b) = (slab(0.4, 2.6), slab(0.0, 2.0));
        for g in [&mut a, &mut b] {
            g.top.iter_mut().for_each(|t| *t = (*t).min(0));
        }
        assert!(detail_kept(&a, &b).0 < 0.5);
    }

    #[test]
    fn one_ruined_corner_shows_in_the_worst_areas() {
        let a = slab(0.4, 2.0);
        let mut b = slab(0.4, 2.0);
        for y in 20..60 {
            for x in 20..220 {
                b.top[y * 240 + x] = 0;
            }
        }
        let (all, worst, _) = detail_kept(&a, &b);
        assert!(all > 0.75 && worst < 0.5, "all {all}, worst {worst}");
    }

    #[test]
    fn a_saved_grid_compares_the_same() {
        let (mut a, b) = (slab(0.4, 2.6), slab(0.3, 2.2));
        a.vol = vec![vec![0.5; a.nx * a.ny], vec![0.25; a.nx * a.ny]];
        a.model = Some((b.top.clone(), b.height.clone()));
        let p = std::env::temp_dir().join(format!("grid-test-{}", std::process::id()));
        a.save(123.5, &p).unwrap();
        let (c, t) = Grid::load(&p).unwrap();
        assert_eq!(t, 123.5);
        assert_eq!(format!("{:?}", compare(&a, &b)), format!("{:?}", compare(&c, &b)));
        std::fs::write(&p, &std::fs::read(&p).unwrap()[..1000]).unwrap();
        assert!(Grid::load(&p).is_none(), "a damaged file is not used");
        std::fs::remove_file(&p).unwrap();
        assert!(Grid::load(&p).is_none());
    }

    #[test]
    fn rounding_to_thicker_layers_is_not_a_loss() {
        let (a, mut b) = (slab(0.4, 2.0), slab(0.4, 2.0));
        b.height.iter_mut().filter(|h| **h > 0.0).for_each(|h| *h += 0.2);
        assert_eq!(detail_kept(&a, &b).0, 1.0);
    }
}
