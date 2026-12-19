//! Quality and strength of the simulated plastic (docs/SIMULATOR_SPEC.md, section 9).
//!
//! All values come from the beads in the G-code, not from the slicer's settings. Both scores go from 0 to 1.
//! They compare prints of the same model. They do not tell how much load a part holds.
//!
//! Each layer is drawn on a grid. A layer contains all beads that go through its height, so a bead that is two
//! layers high is in both. The result does not depend on the order of the beads in the file.

use crate::checks::aux_role;
use crate::config::Limits;
use crate::machine::{Event, Move, MoveKind, Program, Section};
use serde::Serialize;

/// Cell size (mm) for a usual print. A large print gets larger cells.
const CELL: f64 = 0.2;
const MAX_CELLS: f64 = 120e6;
/// The layers are always divided into this many parts, so each computer gives the same sums.
const PARTS: usize = 8;
/// A strip of surface that is narrower than this is a step of a slope (mm).
const STEP: f64 = 2.0;
/// The weakest layer: ignore tips with less than this part of the largest section.
const TIP: f64 = 0.05;

const OUTER: u8 = 1;
const DENSE: u8 = 2;
const SPARSE: u8 = 4;
/// Empty inside the part: the space between infill lines, or a hollow part.
const VOID: u8 = 8;
/// Empty between beads that must touch: a hole. Narrower than `HOLLOW` (mm), and not next to sparse infill.
const GAP: u8 = 16;
const HOLLOW: f64 = 1.5;
/// Round threads over a gap. They must not touch, so they do not count for holes.
const BRIDGE: u8 = 32;
/// A bead has round sides: each open side has this part of height² less plastic than a rectangle.
const ROUND: f64 = 1.0 - std::f64::consts::FRAC_PI_4;
const PLASTIC: u8 = OUTER | DENSE | SPARSE | BRIDGE;

#[derive(Debug, Clone, Serialize)]
pub struct Scores {
    pub quality: Quality,
    pub strength: Strength,
    /// Grid for the two scores (mm).
    pub cell: f64,
    /// What the risks took off.
    pub losses: Losses,
}

#[derive(Debug, Clone, Serialize)]
pub struct Quality {
    pub score: f64,
    /// Small shapes that remain, and how sharp the hot end can draw them. Without a reference: only the hot end.
    pub detail: f64,
    /// 1: layer lines that nobody sees, 0: very thick ones.
    pub lines: f64,
    /// 1: slow, even visible surfaces, 0: fast ones.
    pub finish: f64,
    /// Part of the surface on which layer lines show.
    pub relief: f64,
    /// Part of the solid areas that has no plastic.
    pub holes: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Strength {
    pub score: f64,
    /// Bending stiffness against a solid part of the same shape.
    pub stiffness: f64,
    /// The same for a load along X, Y and Z, for the largest object.
    pub stiffness_xyz: [f64; 3],
    /// How well the layers hold together: thick layers get less pressure.
    pub bond: f64,
    /// The weakest layer against solid plastic, and its height on the plate (mm).
    pub weakest: f64,
    pub weakest_z: f64,
    pub objects: usize,
}

fn full(c: u8) -> bool {
    c & (OUTER | DENSE | GAP) != 0
}

fn clamp(x: f64) -> f64 {
    x.clamp(0.0, 1.0)
}

struct Bead {
    a: [f64; 2],
    b: [f64; 2],
    r: f64,
    h: f64,
    top: f64,
    volume: f64,
    feed: f64,
    class: u8,
    top_surface: bool,
}

impl Bead {
    fn length(&self) -> f64 {
        (self.b[0] - self.a[0]).hypot(self.b[1] - self.a[1])
    }
}

fn bead(prog: &Program, lim: &Limits, m: &Move) -> Option<Bead> {
    let role = prog.roles[m.role as usize].as_str();
    if m.kind != MoveKind::Extrude || m.section != Section::Print || aux_role(role) {
        return None;
    }
    let h = m.layer_height.max(0.02);
    let mut top = m.from[2].max(m.to[2]);
    if (m.from[2] - m.to[2]).abs() > 1e-4 {
        top = (top / h - 0.01).ceil() * h; // a spiral has no layers: make some
    }
    let class = match role {
        "Outer wall" | "Overhang wall" => OUTER,
        "Sparse infill" => SPARSE,
        "Bridge" | "Internal Bridge" => BRIDGE,
        _ => DENSE,
    };
    Some(Bead {
        a: [m.from[0], m.from[1]],
        b: [m.to[0], m.to[1]],
        r: (m.width / 2.0).max(0.05),
        h,
        top: (top * 100.0).round() / 100.0,
        volume: m.de.max(0.0) * lim.filament_area(m.tool),
        feed: m.feed,
        class,
        top_surface: role == "Top surface",
    })
}

// ---------------------------------------------------------------------------------------------
// Grid

#[derive(Clone, Copy)]
struct Grid {
    x0: f64,
    y0: f64,
    nx: usize,
    ny: usize,
    cell: f64,
}

impl Grid {
    fn x(&self, i: usize) -> f64 {
        (i as f64 + 0.5) * self.cell
    }
    fn draw(&self, b: &Bead, map: &mut [u8], flag: u8) {
        let (ax, ay, bx, by) = (b.a[0] - self.x0, b.a[1] - self.y0, b.b[0] - self.x0, b.b[1] - self.y0);
        let l = b.length().max(1e-9);
        let (nx, ny) = (-(by - ay) / l * b.r, (bx - ax) / l * b.r);
        let quad = [(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)];
        let row = |v: f64| (v / self.cell - 0.5).ceil().max(0.0) as usize;
        for j in row(ay.min(by) - b.r)..row(ay.max(by) + b.r).min(self.ny) {
            let y = self.x(j);
            // the bead is convex, so each row has one interval
            let (mut lo, mut hi) = (f64::MAX, f64::MIN);
            for (cx, cy) in [(ax, ay), (bx, by)] {
                let d = b.r * b.r - (y - cy) * (y - cy);
                if d >= 0.0 {
                    lo = lo.min(cx - d.sqrt());
                    hi = hi.max(cx + d.sqrt());
                }
            }
            for k in 0..4 {
                let (p, q) = (quad[k], quad[(k + 1) % 4]);
                if (p.1 - y) * (q.1 - y) <= 0.0 && p.1 != q.1 {
                    let x = p.0 + (y - p.1) / (q.1 - p.1) * (q.0 - p.0);
                    lo = lo.min(x);
                    hi = hi.max(x);
                }
            }
            if lo < hi {
                let (i0, i1) = (row(lo), row(hi).min(self.nx));
                for c in &mut map[j * self.nx + i0.min(i1)..j * self.nx + i1] {
                    *c |= flag;
                }
            }
        }
    }
}

/// Groups of cells that touch each other, made from runs in each row.
#[derive(Default)]
struct Groups {
    /// Row, first cell, end.
    runs: Vec<(u32, u32, u32)>,
    parent: Vec<u32>,
    area: Vec<f64>,
    edge: Vec<f64>,
}

impl Groups {
    fn root(&mut self, mut i: u32) -> u32 {
        while self.parent[i as usize] != i {
            let up = self.parent[self.parent[i as usize] as usize];
            self.parent[i as usize] = up;
            i = up;
        }
        i
    }

    /// Find the groups of the cells for which `inside` is true. Area in cells, edge in cell sides.
    fn find(&mut self, g: &Grid, inside: impl Fn(usize) -> bool) {
        self.runs.clear();
        self.parent.clear();
        self.area.clear();
        self.edge.clear();
        let (mut above, mut start) = (0, 0);
        for j in 0..g.ny {
            let mut i = 0;
            let mut up = above;
            while i < g.nx {
                if !inside(j * g.nx + i) {
                    i += 1;
                    continue;
                }
                let i0 = i;
                while i < g.nx && inside(j * g.nx + i) {
                    i += 1;
                }
                let me = self.runs.len() as u32;
                self.runs.push((j as u32, i0 as u32, i as u32));
                self.parent.push(me);
                let mut shared = 0;
                while up < start && self.runs[up].2 <= i0 as u32 {
                    up += 1;
                }
                let mut k = up;
                while k < start && self.runs[k].1 < i as u32 {
                    shared += self.runs[k].2.min(i as u32) - self.runs[k].1.max(i0 as u32);
                    let (a, b) = (self.root(me), self.root(k as u32));
                    self.parent[a.max(b) as usize] = a.min(b);
                    k += 1;
                }
                self.area.push((i - i0) as f64);
                self.edge.push(2.0 + 2.0 * (i - i0) as f64 - 2.0 * shared as f64);
            }
            above = start;
            start = self.runs.len();
        }
        for i in 0..self.runs.len() {
            let r = self.root(i as u32) as usize;
            if r != i {
                self.area[r] += self.area[i];
                self.edge[r] += self.edge[i];
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Sections

/// Area, first and second moments of a section (u, v).
#[derive(Clone, Copy, Default)]
struct Section2 {
    a: f64,
    u: f64,
    v: f64,
    uu: f64,
    vv: f64,
    uv: f64,
}

impl Section2 {
    fn add(&mut self, o: &Section2) {
        self.a += o.a;
        self.u += o.u;
        self.v += o.v;
        self.uu += o.uu;
        self.vv += o.vv;
        self.uv += o.uv;
    }
    /// Second moment of area for the direction that bends most easily.
    fn bending(&self) -> f64 {
        if self.a < 1e-9 {
            return 0.0;
        }
        let (a, b) = (self.uu - self.u * self.u / self.a, self.vv - self.v * self.v / self.a);
        let c = self.uv - self.u * self.v / self.a;
        ((a + b) / 2.0 - (((a - b) / 2.0).powi(2) + c * c).sqrt()).max(0.0)
    }
}

/// A pair: the print, and a solid part with the same outline.
type Pair = [Section2; 2];

fn ratio(p: &Pair) -> Option<f64> {
    let solid = p[1].bending();
    (solid > 1e-9).then(|| (p[0].bending() / solid).clamp(1e-3, 1.0))
}

#[derive(Clone, Copy, Default)]
struct Interface {
    contact: Section2,
    solid: Section2,
}

/// What one part of the layers gives.
#[derive(Default)]
struct Sums {
    /// Sections across X, Y (one for each column and row of each object) and Z (one for each layer and object).
    x: Vec<Pair>,
    y: Vec<Pair>,
    z: Vec<Pair>,
    /// Between each layer and the one below it.
    between: Vec<Interface>,
    dense_cells: f64,
    /// Open sides of these cells, times thickness².
    round_sides: f64,
    dense_volume: f64,
    steps: f64,
    flat: f64,
}

struct Scene<'a> {
    g: Grid,
    beads: &'a [Bead],
    /// Beads of each layer, and the top of each layer.
    layers: Vec<Vec<u32>>,
    tops: Vec<f64>,
    /// Object of each cell, and the first column and row of each object in `Sums`.
    object: Vec<u16>,
    objects: usize,
}

impl Scene<'_> {
    fn thickness(&self, k: usize) -> f64 {
        self.tops[k] - if k == 0 { 0.0 } else { self.tops[k - 1] }
    }

    /// Draw a layer, and mark the empty cells that are inside the part.
    fn layer(&self, k: usize, map: &mut [u8], groups: &mut Groups) {
        let (g, nx) = (&self.g, self.g.nx);
        map.fill(0);
        for &b in &self.layers[k] {
            let b = &self.beads[b as usize];
            g.draw(b, map, b.class);
        }
        groups.find(g, |i| map[i] == 0);
        let n = groups.runs.len();
        let mut touch = vec![[0u32; 3]; n]; // outer walls, other beads, infill that does not fill
        let mut open = vec![false; n];
        for i in 0..n {
            let (j, i0, i1) = groups.runs[i];
            let (j, i0, i1) = (j as usize, i0 as usize, i1 as usize);
            let r = groups.root(i as u32) as usize;
            if j == 0 || j + 1 == g.ny || i0 == 0 || i1 == nx {
                open[r] = true;
                continue;
            }
            let mut see = |c: u8| {
                if c & (DENSE | SPARSE | BRIDGE) != 0 {
                    touch[r][1] += 1;
                    touch[r][2] += (c & (SPARSE | BRIDGE) != 0) as u32;
                } else if c & OUTER != 0 {
                    touch[r][0] += 1;
                }
            };
            see(map[j * nx + i0 - 1]);
            see(map[j * nx + i1]);
            for x in i0..i1 {
                see(map[(j - 1) * nx + x]);
                see(map[(j + 1) * nx + x]);
            }
        }
        // a hole of the model has outer walls around it
        for i in 0..n {
            let r = groups.root(i as u32) as usize;
            if !open[r] && 2 * touch[r][1] > touch[r][0] {
                let (j, i0, i1) = groups.runs[i];
                let width = 2.0 * groups.area[r] / groups.edge[r].max(1.0) * g.cell;
                let kind = if touch[r][2] == 0 && width < HOLLOW { GAP } else { VOID };
                map[j as usize * nx + i0 as usize..j as usize * nx + i1 as usize].fill(kind);
            }
        }
    }

    /// Surface that looks up (or down): steps of slopes, and flat areas.
    fn surface(&self, s: &mut Sums, groups: &mut Groups, inside: impl Fn(usize) -> bool) {
        groups.find(&self.g, inside);
        for i in 0..groups.runs.len() {
            if groups.parent[i] == i as u32 {
                let width = 2.0 * groups.area[i] / groups.edge[i].max(1.0) * self.g.cell;
                let area = groups.area[i] * self.g.cell * self.g.cell;
                *if width < STEP { &mut s.steps } else { &mut s.flat } += area;
            }
        }
    }

    fn part(&self, from: usize, to: usize) -> Sums {
        let (g, nx, no) = (&self.g, self.g.nx, self.objects);
        let n = nx * g.ny;
        let mut s = Sums { x: vec![Pair::default(); nx * no], y: vec![Pair::default(); g.ny * no], ..Default::default() };
        let mut groups = Groups::default();
        let (mut below, mut map) = (vec![0u8; n], vec![0u8; n]);
        if from > 0 {
            self.layer(from - 1, &mut below, &mut groups);
        }
        let mut columns = vec![[[0f64; 3]; 2]; nx * no];
        for k in from..to {
            self.layer(k, &mut map, &mut groups);
            let t = self.thickness(k);
            let z = self.tops[k] - t / 2.0;
            self.surface(&mut s, &mut groups, |i| map[i] != 0 && below[i] == 0);
            self.surface(&mut s, &mut groups, |i| map[i] == 0 && below[i] != 0);
            if k + 1 == self.tops.len() {
                self.surface(&mut s, &mut groups, |i| map[i] != 0);
            }
            // how full the sparse infill is
            let mut sparse = vec![[0f64; 2]; no];
            for (c, o) in map.iter().zip(&self.object) {
                if c & (SPARSE | VOID) != 0 && c & (OUTER | DENSE | BRIDGE) == 0 {
                    sparse[*o as usize][(*c == VOID) as usize] += 1.0;
                }
            }
            let weight: Vec<f64> = sparse.iter().map(|[a, b]| (a / (a + b).max(1.0)).sqrt()).collect();
            let mut layer = vec![Pair::default(); no];
            let mut between = vec![Interface::default(); no];
            let self2 = g.cell * g.cell / 12.0;
            for j in 0..g.ny {
                let y = g.x(j);
                let (row, low) = (&map[j * nx..(j + 1) * nx], &below[j * nx..(j + 1) * nx]);
                let mut i = 0;
                while i < nx {
                    let (c, d) = (row[i], low[i]);
                    if c == 0 {
                        i += 1;
                        continue;
                    }
                    let i0 = i;
                    while i < nx && row[i] == c && low[i] == d {
                        i += 1;
                    }
                    let o = self.object[j * nx + i0] as usize;
                    let w = if c & (VOID | GAP) != 0 {
                        0.0
                    } else if c == SPARSE {
                        weight[o]
                    } else {
                        1.0
                    };
                    if full(c) {
                        s.dense_cells += (i - i0) as f64 * t;
                        let side = |c: u8| !full(c) as u32;
                        let mut open = side(row[i0 - 1]) + if i < nx { side(row[i]) } else { 1 };
                        for x in i0..i {
                            open += side(map[(j - 1) * nx + x]) + side(map[(j + 1) * nx + x]);
                        }
                        s.round_sides += open as f64 * t * t;
                    }
                    let run = run(g, i0, i, y, self2);
                    layer[o][1].add(&run);
                    layer[o][0].add(&scaled(&run, w));
                    if d != 0 {
                        between[o].solid.add(&run);
                        if c & PLASTIC != 0 && d & PLASTIC != 0 {
                            between[o].contact.add(&run);
                        }
                    }
                    for col in &mut columns[o * nx + i0..o * nx + i] {
                        for (q, f) in [(0, w), (1, 1.0)] {
                            col[q][0] += f;
                            col[q][1] += f * y;
                            col[q][2] += f * (y * y + self2);
                        }
                    }
                    for (q, f) in [(0, w), (1, 1.0)] {
                        s.y[o * g.ny + j][q].add(&upright(run.a * f, run.u * f, run.uu * f, z, t));
                    }
                }
            }
            for (sum, col) in s.x.iter_mut().zip(&mut columns) {
                if col[1][0] > 0.0 {
                    for q in 0..2 {
                        sum[q].add(&upright(col[q][0], col[q][1], col[q][2], z, t));
                    }
                    *col = [[0.0; 3]; 2];
                }
            }
            s.z.extend(layer);
            s.between.extend(between);
            std::mem::swap(&mut map, &mut below);
        }
        s
    }
}

/// The section of cells i0 to i1 of a row. Area in cells.
fn run(g: &Grid, i0: usize, i1: usize, y: f64, self2: f64) -> Section2 {
    let n = (i1 - i0) as f64;
    let x = (i0 + i1) as f64 / 2.0 * g.cell;
    let spread = (n * n - 1.0) / 12.0 * g.cell * g.cell;
    Section2 { a: n, u: n * x, v: n * y, uu: n * (x * x + spread + self2), vv: n * (y * y + self2), uv: n * x * y }
}

fn scaled(s: &Section2, w: f64) -> Section2 {
    Section2 { a: s.a * w, u: s.u * w, v: s.v * w, uu: s.uu * w, vv: s.vv * w, uv: s.uv * w }
}

/// Cells of one layer as a part of an upright section.
fn upright(a: f64, u: f64, uu: f64, z: f64, t: f64) -> Section2 {
    Section2 { a: a * t, u: u * t, v: a * t * z, uu: uu * t, vv: a * t * (z * z + t * t / 12.0), uv: u * t * z }
}

/// Mean over sections that carry the same load: the soft ones count most.
fn stiffness<'a>(sections: impl Iterator<Item = (&'a Pair, f64)>) -> (f64, f64) {
    let (mut length, mut soft) = (0.0, 0.0);
    for (p, l) in sections {
        if let Some(r) = ratio(p) {
            length += l;
            soft += l / r;
        }
    }
    (if soft > 0.0 { length / soft } else { 1.0 }, length)
}

/// What the risks take off the scores (docs/SIMULATOR_SPEC.md, sections 6.3 and 9).
#[derive(Debug, Clone, Serialize)]
pub struct Losses {
    /// Part of the quality that strings take.
    pub strings: f64,
    /// Part of the quality that sag takes.
    pub sag: f64,
    /// Part of the plastic that moisture turns into holes.
    pub holes: f64,
    /// The strength is multiplied by this.
    pub strength: f64,
}

impl Default for Losses {
    fn default() -> Losses {
        Losses { strings: 0.0, sag: 0.0, holes: 0.0, strength: 1.0 }
    }
}

impl Scores {
    /// An effect that is `off` has no loss, so it changes nothing.
    pub fn apply(&mut self, l: &Losses) {
        self.quality.holes = clamp(self.quality.holes + l.holes);
        self.quality.score *= clamp(1.0 - l.holes) * clamp(1.0 - l.strings - l.sag);
        self.strength.score *= clamp(l.strength);
        self.losses = l.clone();
    }
}

/// How well a bead holds to the layer below it: less for a thick bead from a small nozzle.
pub fn bond(height: f64, nozzle: f64) -> f64 {
    1.0 - 0.3 * clamp((height / nozzle - 0.4) / 0.35)
}

/// `kept`: the part of the model's small shapes that remains, against the reference (1 without one).
/// `None` if the file has no beads of a model.
pub fn scores(prog: &Program, lim: &Limits, nozzle: f64, kept: f64) -> Option<Scores> {
    let beads: Vec<Bead> = prog
        .events
        .iter()
        .filter_map(|e| if let Event::Move(m) = e { bead(prog, lim, m) } else { None })
        .collect();
    let mut tops: Vec<f64> = beads.iter().map(|b| b.top).collect();
    tops.sort_by(f64::total_cmp);
    tops.dedup_by(|b, a| *b - *a < 0.005);
    if tops.is_empty() {
        return None;
    }
    let mut e = [f64::MAX, f64::MAX, f64::MIN, f64::MIN];
    for b in &beads {
        for p in [b.a, b.b] {
            e = [e[0].min(p[0] - b.r), e[1].min(p[1] - b.r), e[2].max(p[0] + b.r), e[3].max(p[1] + b.r)];
        }
    }
    let (w, d) = (e[2] - e[0], e[3] - e[1]);
    let cell = CELL.max((w * d * tops.len() as f64 / MAX_CELLS).sqrt());
    let g = Grid { x0: e[0] - 2.0 * cell, y0: e[1] - 2.0 * cell, nx: (w / cell).ceil() as usize + 4, ny: (d / cell).ceil() as usize + 4, cell };

    // objects are areas on the plate that do not touch
    let mut foot = vec![0u8; g.nx * g.ny];
    let mut layers = vec![Vec::new(); tops.len()];
    for (i, b) in beads.iter().enumerate() {
        g.draw(b, &mut foot, 1);
        let first = tops.partition_point(|t| *t <= b.top - b.h + 0.005);
        for (l, t) in layers[first..].iter_mut().zip(&tops[first..]) {
            if *t > b.top + 0.005 {
                break;
            }
            l.push(i as u32);
        }
    }
    let mut groups = Groups::default();
    // the empty middle of a part belongs to it, so ask which empty areas are open to the side
    groups.find(&g, |i| foot[i] == 0);
    let outside = if groups.runs.is_empty() { 0 } else { groups.root(0) };
    for i in 0..groups.runs.len() {
        if groups.root(i as u32) != outside {
            let (j, i0, i1) = groups.runs[i];
            foot[j as usize * g.nx + i0 as usize..j as usize * g.nx + i1 as usize].fill(1);
        }
    }
    groups.find(&g, |i| foot[i] != 0);
    let mut object = vec![0u16; g.nx * g.ny];
    let mut number = std::collections::HashMap::new();
    for i in 0..groups.runs.len() {
        let r = groups.root(i as u32);
        let next = number.len().min(255) as u16; // more than 255 objects: the last ones count as one
        let o = *number.entry(r).or_insert(next);
        let (j, i0, i1) = groups.runs[i];
        object[j as usize * g.nx + i0 as usize..j as usize * g.nx + i1 as usize].fill(o);
    }
    let objects = number.len().min(256);
    let scene = Scene { g, beads: &beads, layers, tops, object, objects };

    let nl = scene.tops.len();
    let cuts: Vec<usize> = (0..=PARTS).map(|p| p * nl / PARTS).collect();
    let parts: Vec<Sums> = std::thread::scope(|s| {
        let jobs: Vec<_> = cuts.windows(2).filter(|c| c[0] < c[1]).map(|c| (c[0], c[1])).map(|(a, b)| s.spawn({
            let scene = &scene;
            move || scene.part(a, b)
        })).collect();
        jobs.into_iter().map(|j| j.join().expect("a thread of the scores stopped")).collect()
    });
    let mut all = Sums { x: vec![Pair::default(); g.nx * objects], y: vec![Pair::default(); g.ny * objects], ..Default::default() };
    for p in parts {
        for (a, b) in all.x.iter_mut().zip(&p.x).chain(all.y.iter_mut().zip(&p.y)) {
            a[0].add(&b[0]);
            a[1].add(&b[1]);
        }
        all.z.extend(p.z);
        all.between.extend(p.between);
        all.dense_cells += p.dense_cells;
        all.round_sides += p.round_sides;
        all.steps += p.steps;
        all.flat += p.flat;
    }
    all.dense_volume = beads.iter().filter(|b| b.class & (OUTER | DENSE) != 0).map(|b| b.volume).sum();
    Some(Scores { quality: quality(&beads, &all, cell, nozzle, kept), strength: strength(&scene, &all, nozzle), cell, losses: Losses::default() })
}

fn quality(beads: &[Bead], s: &Sums, cell: f64, nozzle: f64, kept: f64) -> Quality {
    let (mut wall, mut height, mut seen, mut finish) = (0.0, 0.0, 0.0, 0.0);
    for b in beads {
        let l = b.length();
        let slow = |fast: f64, range: f64| clamp((fast / b.feed.max(1.0)).ln() / range.ln());
        if b.class == OUTER {
            wall += l * b.h;
            height += l * b.h * b.h;
            seen += l * b.h;
            finish += l * b.h * slow(300.0, 5.0);
        } else if b.top_surface {
            seen += l * 2.0 * b.r;
            finish += l * 2.0 * b.r * slow(300.0, 3.0);
        }
    }
    let lines = if wall > 0.0 { clamp(1.0 - (height / wall - 0.06) / 0.36) } else { 1.0 };
    let finish = if seen > 0.0 { finish / seen } else { 1.0 };
    let sloped = wall.min(2.0 * s.steps);
    let relief = clamp((0.5 * (wall - sloped) + sloped + s.steps) / (wall + s.steps + s.flat).max(1e-9));
    // 0.9: the sides of square cells are a little longer than the true outline
    let room = s.dense_cells * cell * cell - 0.9 * ROUND * s.round_sides * cell;
    let holes = clamp(1.0 - s.dense_volume / room.max(1e-9));
    let detail = clamp((kept - 0.5) / 0.5).powf(1.5) * (1.0 - 0.15 * (nozzle - 0.2) / 0.4);
    let w = 0.7 * relief;
    let score = (0.5 * detail + w * lines + 0.2 * finish) / (0.7 + w) * (1.0 - holes);
    Quality { score, detail, lines, finish, relief, holes }
}

fn strength(scene: &Scene, s: &Sums, nozzle: f64) -> Strength {
    let (g, no, nl) = (&scene.g, scene.objects, scene.tops.len());
    // how well each layer holds to the one below it
    let (mut held, mut volume) = (0.0, 0.0);
    let layer_bond: Vec<f64> = (0..nl)
        .map(|k| {
            let (mut a, mut v) = (0.0, 0.0);
            for b in scene.layers[k].iter().map(|b| &scene.beads[*b as usize]) {
                let part = b.volume * scene.thickness(k) / b.h;
                a += part * bond(b.h, nozzle);
                v += part;
            }
            if k > 0 {
                held += a;
                volume += v;
            }
            if v > 0.0 { a / v } else { 1.0 }
        })
        .collect();
    let mean_bond = if volume > 0.0 { held / volume } else { 1.0 };

    let (mut stiff, mut weak, mut sum) = (0.0, 0.0, 0.0);
    let (mut xyz, mut largest) = ([1.0; 3], 0.0);
    let (mut weakest, mut weakest_z) = (f64::MAX, 0.0);
    for o in 0..no {
        let x = stiffness(s.x[o * g.nx..(o + 1) * g.nx].iter().map(|p| (p, g.cell)));
        let y = stiffness(s.y[o * g.ny..(o + 1) * g.ny].iter().map(|p| (p, g.cell)));
        let z = stiffness((0..nl).map(|k| (&s.z[k * no + o], scene.thickness(k))));
        let length = x.1 + y.1 + z.1;
        let size: f64 = (0..nl).map(|k| s.z[k * no + o][1].a * scene.thickness(k)).sum();
        if length <= 0.0 || size <= 0.0 {
            continue;
        }
        let largest_section = (1..nl).map(|k| s.between[k * no + o].solid.a).fold(0.0, f64::max);
        let mut low = (1.0, 0.0);
        for k in 1..nl {
            let b = &s.between[k * no + o];
            if b.solid.a > 4.0 && b.solid.a >= TIP * largest_section && b.solid.bending() > 0.0 {
                let r = clamp(b.contact.bending() / b.solid.bending()) * layer_bond[k];
                if r < low.0 {
                    low = (r, scene.tops[k - 1]);
                }
            }
        }
        stiff += size * (x.0 * x.1 + y.0 * y.1 + z.0 * z.1) / length;
        weak += size * low.0;
        sum += size;
        if size > largest {
            (largest, xyz) = (size, [x.0, y.0, z.0]);
        }
        if low.0 < weakest {
            (weakest, weakest_z) = low;
        }
    }
    let (stiffness, weak) = if sum > 0.0 { (stiff / sum, weak / sum) } else { (1.0, 1.0) };
    Strength {
        score: 0.7 * mean_bond * stiffness + 0.3 * weak,
        stiffness,
        stiffness_xyz: xyz,
        bond: mean_bond,
        weakest: if weakest == f64::MAX { 1.0 } else { weakest },
        weakest_z,
        objects: no,
    }
}
