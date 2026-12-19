//! Hard checks C1 to C10 of docs/SIMULATOR_SPEC.md: a virtual print that looks for damage.
//!
//! The program goes through all moves in file order, with the plastic that is on the plate at that
//! time. A check never depends on an option, and no score can cancel a `fail`.
//!
//! A `baseline` is a limit that the reference (Bambu Studio's own file) breaks in the same way.
//! A collision (C1 to C4) is never a `baseline`.

use crate::config::{EmbeddedConfig, Limits};
use crate::machine::{Event, Move, MoveKind, Program, Section};
use crate::planner::{Thermal, Timing};
use crate::report::Report;
use crate::risks::{Facts, Ground, Touch, Watch};
use crate::shape::Moved;
use serde::Serialize;
use std::collections::{BTreeMap, HashMap, HashSet};

/// Cell size of the height map (mm).
const CELL: f64 = 0.1;
/// Cells in a small block, and small blocks in a large one, in each direction.
const SMALL: usize = 5;
const LARGE: usize = 16;
/// Map and path errors: added to the radius of the nozzle (spec 6.2).
const MARGIN: f64 = 0.2;
/// Plastic may be this much higher than the nozzle (mm).
const TOUCH: f64 = 0.02;
/// Tolerance in Z for a bead that lies on something (mm).
const LIE: f64 = 0.05;
/// The first findings of each check that the report shows.
const SHOWN: usize = 20;
/// C10, same slice: a 1 mm block may miss this part of its plastic.
const BLOCK_LOSS: f64 = 0.25;
/// C10, other slice: a group of this many missing 1 mm blocks of surface is a fault.
const SHAPE_GROUP: usize = 20;

const NAMES: [(&str, &str); 10] = [
    ("C1", "the nozzle touches plastic"),
    ("C2", "the toolhead touches plastic"),
    ("C3", "the rods touch plastic"),
    ("C4", "the print touches the lid"),
    ("C5", "a move goes out of the print volume"),
    ("C6", "plastic in the excluded corner of the plate"),
    ("C7", "the nozzle is too cold for the filament"),
    ("C8", "a value is out of Bambu's profile"),
    ("C9", "a bead touches neither the plate nor plastic"),
    ("C10", "plastic is missing or in the wrong position"),
];

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Ok,
    /// There is no reference, so the check cannot run.
    NotChecked,
    Baseline,
    Fail,
}

#[derive(Debug, Clone, Serialize)]
pub struct Finding {
    pub check: &'static str,
    pub result: Outcome,
    /// What is wrong, e.g. "flow_above_cap".
    pub kind: String,
    pub line: u32,
    pub layer: u32,
    pub time_s: f64,
    /// On the plate (mm), and from the smallest corner of the object.
    pub position: [f64; 3],
    pub model_position: Option<[f64; 3]>,
    /// Bambu Studio's object number (`; OBJECT_ID:`).
    pub object: Option<i32>,
    pub value: f64,
    pub limit: f64,
    pub unit: &'static str,
    /// The G-code line that put down the plastic (collisions).
    pub plastic_line: Option<u32>,
}

#[derive(Debug, Clone, Serialize)]
pub struct CheckResult {
    pub check: &'static str,
    pub name: &'static str,
    pub result: Outcome,
    pub fails: u64,
    pub baselines: u64,
    pub worst: Option<Finding>,
    /// The first findings. `fails` and `baselines` count all of them.
    pub findings: Vec<Finding>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Checks {
    pub result: Outcome,
    /// How C10 compared: "same_slice" (plastic volume), "shape" (surfaces) or "none".
    pub compared: &'static str,
    pub checks: Vec<CheckResult>,
}

impl Checks {
    pub fn failed(&self) -> Vec<&CheckResult> {
        self.checks.iter().filter(|c| c.result == Outcome::Fail).collect()
    }
}

/// What the checks have to know about the reference file.
pub struct RefFacts {
    config: EmbeddedConfig,
    /// Code that Bambu Studio itself sends out of the print volume: (section, text).
    outside: HashSet<(Section, String)>,
    /// Worst value of each kind of limit.
    worst: BTreeMap<String, (f64, f64)>,
    /// Coldest nozzle below the limit (°C under it), by section.
    cold: HashMap<Section, f64>,
    /// Where paths start that lie on nothing.
    floating: Vec<[f64; 3]>,
    volumes: Vec<(u64, f32, f32)>,
    surface: Vec<[i32; 3]>,
    surface_tool: Vec<i32>,
    extent: Option<[f64; 6]>,
    pub(crate) risks: Facts,
}

impl RefFacts {
    /// `text` is the reference G-code, `prog`, `timing` and `report` its analysis.
    pub fn new(text: &str, prog: &Program, timing: &Timing, report: &Report, lim: &Limits) -> RefFacts {
        let mut run = Run::new(text, prog, timing, lim, None);
        run.only_reference = true;
        run.all();
        let (surface, surface_tool) = surface_blocks(prog);
        RefFacts {
            config: EmbeddedConfig::parse(text),
            outside: run.outside,
            worst: report.worst_violations.iter().map(|(k, v)| (k.clone(), (v.value, v.limit))).collect(),
            cold: run.cold,
            floating: run.floating,
            volumes: block_volumes(prog, lim),
            surface,
            surface_tool,
            extent: extent(prog),
            risks: run.watch.finish(),
        }
    }
}

/// The front left corner of each object.
pub type Corners = HashMap<i32, [f64; 3]>;

/// Check one file, and collect the facts for the risks. Without a reference, C10 cannot run and nothing is a `baseline`.
pub fn check(text: &str, prog: &Program, timing: &Timing, report: &Report, lim: &Limits, tip: f64, reference: Option<&RefFacts>) -> (Checks, Facts, Corners) {
    let mut run = Run::new(text, prog, timing, lim, reference);
    run.tip = tip;
    run.all();
    run.profile(report);
    let compared = run.same_plastic();
    let facts = std::mem::replace(&mut run.watch, Watch::new("", prog, timing, lim)).finish();
    let corners = run.corners.clone();
    (run.finish(compared), facts, corners)
}

/// A place where C1 or C2 find plastic only because it moved up.
pub(crate) struct MovedHit {
    pub check: usize,
    pub event: usize,
    pub object: i32,
    pub position: [f64; 3],
    pub over: f64,
    pub limit: f64,
}

/// C1 and C2 again, with the plastic at its calculated height (spec 7.1). Moves that the normal checks find too are not in the list.
pub(crate) fn moved_hits(text: &str, prog: &Program, timing: &Timing, lim: &Limits, tip: f64, moved: &Moved) -> Vec<MovedHit> {
    let mut run = Run::new(text, prog, timing, lim, None);
    run.tip = tip;
    let mut map = Map::new(prog, lim.space.size);
    let mut path = Path { id: 0, on_something: true, start: 0 };
    let mut out = Vec::new();
    let still = |_: f64, _: f64, _: f64| 0.0;
    for (i, ev) in prog.events.iter().enumerate() {
        let Event::Move(m) = ev else { continue };
        let (z, most) = (Seg::of(m).min_z(), moved.most(i));
        if m.section != Section::Start && m.from != m.to && most > TOUCH && map.max + most > z + TOUCH {
            let lift = |x: f64, y: f64, h: f64| moved.lift(i, x, y, h);
            let mut add = |check: usize, limit: f64, hit: Option<Hit>, normal: &dyn Fn() -> Option<Hit>| {
                if let Some(h) = hit.filter(|_| normal().is_none()) {
                    out.push(MovedHit { check, event: i, object: m.object, position: [h.x, h.y, z], over: h.over, limit });
                }
            };
            add(1, TOUCH, run.nozzle(m, &map, most, lift), &|| run.nozzle(m, &map, 0.0, still));
            let (r, up) = (lim.head_radius, run.head());
            add(2, TOUCH, run.highest(m, &map, r, up, false, most, lift), &|| run.highest(m, &map, r, up, false, 0.0, still));
        }
        run.lay(i, m, &mut map, &mut path);
    }
    out
}

pub(crate) fn aux_role(role: &str) -> bool {
    let r = role.to_ascii_lowercase();
    ["support", "brim", "skirt", "prime tower", "raft"].iter().any(|s| r.starts_with(s))
}

fn support_role(role: &str) -> bool {
    role.to_ascii_lowercase().starts_with("support")
}

fn surface_role(role: &str) -> bool {
    ["Outer wall", "Overhang wall", "Top surface", "Bottom surface"].contains(&role)
}

/// The code of a line, without its comment.
fn code(l: &str) -> &str {
    l.split(';').next().unwrap_or("").trim()
}

/// The same, without the speed: the slicer leaves out an F word that does not change.
fn code_without_speed(l: &str) -> String {
    code(l).split_whitespace().filter(|w| !w.starts_with('F')).collect::<Vec<_>>().join(" ")
}

// ---------------------------------------------------------------------------------------------
// Height map

#[derive(Clone, Copy)]
struct Seg {
    a: [f64; 3],
    b: [f64; 3],
}

impl Seg {
    fn of(m: &Move) -> Seg {
        Seg { a: m.from, b: m.to }
    }
    fn min_z(&self) -> f64 {
        self.a[2].min(self.b[2])
    }
    /// Position along the segment (0 to 1) nearest to a point, and the distance.
    fn near(&self, x: f64, y: f64) -> (f64, f64) {
        let (dx, dy) = (self.b[0] - self.a[0], self.b[1] - self.a[1]);
        let l2 = dx * dx + dy * dy;
        let t = if l2 < 1e-12 { 0.0 } else { (((x - self.a[0]) * dx + (y - self.a[1]) * dy) / l2).clamp(0.0, 1.0) };
        (t, (self.a[0] + t * dx - x).hypot(self.a[1] + t * dy - y))
    }
    /// Lowest Z of the part of the segment that is within `r` of a point.
    fn z_near(&self, r: f64, t: f64, d: f64) -> f64 {
        let (z0, dz) = (self.a[2], self.b[2] - self.a[2]);
        let l = (self.b[0] - self.a[0]).hypot(self.b[1] - self.a[1]);
        if dz.abs() < 1e-9 {
            return z0;
        }
        if l < 1e-6 {
            return self.min_z();
        }
        let half = (r * r - d * d).max(0.0).sqrt() / l;
        (z0 + dz * (t - half).max(0.0)).min(z0 + dz * (t + half).min(1.0))
    }
}

#[derive(Clone, Copy, Default)]
struct Cell {
    height: f32,
    line: u32,
    path: u32,
    support: bool,
    /// An outer wall: a string is visible there.
    outer: bool,
    /// When the plastic was put down (s).
    time: f32,
}

struct Map {
    x0: f64,
    y0: f64,
    nx: usize,
    ny: usize,
    cells: Vec<Cell>,
    /// Highest plastic in each 0.5 mm block and each 8 mm block.
    small: Vec<f32>,
    sx: usize,
    large: Vec<f32>,
    lx: usize,
    max: f64,
}

struct Hit {
    over: f64,
    x: f64,
    y: f64,
    line: u32,
}

impl Map {
    fn new(prog: &Program, size: [f64; 3]) -> Map {
        let mut b = [f64::MAX, f64::MAX, f64::MIN, f64::MIN];
        for ev in &prog.events {
            if let Event::Move(m) = ev {
                if m.kind == MoveKind::Extrude {
                    for p in [m.from, m.to] {
                        b = [b[0].min(p[0]), b[1].min(p[1]), b[2].max(p[0]), b[3].max(p[1])];
                    }
                }
            }
        }
        // plastic that falls next to the plate is not in the way
        let (x0, y0) = (b[0].max(0.0) - 2.0, b[1].max(0.0) - 2.0);
        let (x1, y1) = (b[2].min(size[0]) + 2.0, b[3].min(size[1]) + 2.0);
        let block = SMALL * LARGE;
        let n = |lo: f64, hi: f64| ((((hi - lo).max(1.0) / CELL).ceil() as usize).div_ceil(block) * block).min(8000);
        let (nx, ny) = if b[0] > b[2] { (block, block) } else { (n(x0, x1), n(y0, y1)) };
        let (x0, y0) = if b[0] > b[2] { (0.0, 0.0) } else { (x0, y0) };
        Map {
            x0,
            y0,
            nx,
            ny,
            cells: vec![Cell::default(); nx * ny],
            small: vec![0.0; nx / SMALL * (ny / SMALL)],
            sx: nx / SMALL,
            large: vec![0.0; nx / block * (ny / block)],
            lx: nx / block,
            max: 0.0,
        }
    }

    /// Give `f` each cell higher than `above` within `r` of the segment: cell index, t, distance.
    fn higher(&self, s: &Seg, r: f64, above: f64, mut f: impl FnMut(usize, f64, f64)) {
        if self.max <= above {
            return;
        }
        let range = |a: f64, b: f64, o: f64, n: usize, size: f64| -> (usize, usize) {
            let lo = ((a.min(b) - r - o) / size).floor().max(0.0) as usize;
            let hi = ((a.max(b) + r - o) / size).floor();
            (lo, if hi < 0.0 { 0 } else { (hi as usize + 1).min(n) })
        };
        let block = SMALL * LARGE;
        let big = CELL * block as f64;
        let mid = CELL * SMALL as f64;
        let half_diag = |size: f64| size * std::f64::consts::FRAC_1_SQRT_2;
        let (lx0, lx1) = range(s.a[0], s.b[0], self.x0, self.lx, big);
        let (ly0, ly1) = range(s.a[1], s.b[1], self.y0, self.ny / block, big);
        let above32 = above as f32;
        for ly in ly0..ly1 {
            for lx in lx0..lx1 {
                if self.large[ly * self.lx + lx] <= above32 {
                    continue;
                }
                let c = (self.x0 + (lx as f64 + 0.5) * big, self.y0 + (ly as f64 + 0.5) * big);
                if s.near(c.0, c.1).1 > r + half_diag(big) {
                    continue;
                }
                for sy in ly * LARGE..(ly + 1) * LARGE {
                    for sx in lx * LARGE..(lx + 1) * LARGE {
                        if self.small[sy * self.sx + sx] <= above32 {
                            continue;
                        }
                        let c = (self.x0 + (sx as f64 + 0.5) * mid, self.y0 + (sy as f64 + 0.5) * mid);
                        if s.near(c.0, c.1).1 > r + half_diag(mid) {
                            continue;
                        }
                        for iy in sy * SMALL..(sy + 1) * SMALL {
                            for ix in sx * SMALL..(sx + 1) * SMALL {
                                let i = iy * self.nx + ix;
                                if self.cells[i].height <= above32 {
                                    continue;
                                }
                                let (x, y) = self.centre(i);
                                let (t, d) = s.near(x, y);
                                if d <= r {
                                    f(i, t, d);
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    /// The plastic at a position, for the risks.
    fn ground(&self, x: f64, y: f64) -> Ground {
        let (ix, iy) = (((x - self.x0) / CELL).floor(), ((y - self.y0) / CELL).floor());
        if ix < 0.0 || iy < 0.0 || ix >= self.nx as f64 || iy >= self.ny as f64 {
            return None;
        }
        let c = &self.cells[iy as usize * self.nx + ix as usize];
        (c.line != 0).then_some((c.height as f64, c.outer))
    }

    fn centre(&self, i: usize) -> (f64, f64) {
        (self.x0 + ((i % self.nx) as f64 + 0.5) * CELL, self.y0 + ((i / self.nx) as f64 + 0.5) * CELL)
    }

    /// Give `f` each cell within `r` of the segment: cell index and t.
    fn under(&self, s: &Seg, r: f64, mut f: impl FnMut(usize, f64)) {
        let (dx, dy) = (s.b[0] - s.a[0], s.b[1] - s.a[1]);
        let len = dx.hypot(dy);
        let row = |y: f64| ((y - self.y0) / CELL - 0.5).ceil();
        let lo = row(s.a[1].min(s.b[1]) - r).max(0.0) as usize;
        let hi = row(s.a[1].max(s.b[1]) + r).clamp(0.0, self.ny as f64) as usize;
        for iy in lo..hi {
            let y = self.y0 + (iy as f64 + 0.5) * CELL;
            let (mut x0, mut x1) = (f64::MAX, f64::MIN);
            for p in [s.a, s.b] {
                let h = r * r - (y - p[1]).powi(2);
                if h >= 0.0 {
                    x0 = x0.min(p[0] - h.sqrt());
                    x1 = x1.max(p[0] + h.sqrt());
                }
            }
            if len > 1e-9 {
                // the four corners of the straight part, and where its edges cross this row
                let (ox, oy) = (-dy / len * r, dx / len * r);
                let c = [
                    (s.a[0] + ox, s.a[1] + oy),
                    (s.b[0] + ox, s.b[1] + oy),
                    (s.b[0] - ox, s.b[1] - oy),
                    (s.a[0] - ox, s.a[1] - oy),
                ];
                for k in 0..4 {
                    let (p, q) = (c[k], c[(k + 1) % 4]);
                    if (p.1 <= y) != (q.1 <= y) {
                        let x = p.0 + (y - p.1) / (q.1 - p.1) * (q.0 - p.0);
                        x0 = x0.min(x);
                        x1 = x1.max(x);
                    }
                }
            }
            let i0 = ((x0 - self.x0) / CELL - 0.5).ceil().max(0.0) as usize;
            let i1 = ((x1 - self.x0) / CELL - 0.5).floor().min(self.nx as f64 - 1.0);
            if i1 < 0.0 || x0 > x1 {
                continue;
            }
            for ix in i0..=i1 as usize {
                let x = self.x0 + (ix as f64 + 0.5) * CELL;
                f(iy * self.nx + ix, s.near(x, y).0);
            }
        }
    }

    /// Put down a bead. `touch` sees each cell as it was before.
    fn put(&mut self, s: &Seg, r: f64, height: Option<f64>, new: Cell, mut touch: Option<&mut Touch>) {
        let mut touched = Vec::with_capacity(256);
        self.under(s, r, |i, t| touched.push((i, t)));
        for (i, t) in touched {
            let z = height.unwrap_or(s.a[2] + t * (s.b[2] - s.a[2])) as f32;
            let c = &mut self.cells[i];
            if let Some(touch) = &mut touch {
                touch.cell(t, c.height, c.time, c.line == 0, c.support != new.support);
            }
            if z < c.height {
                continue;
            }
            *c = Cell { height: z, ..new };
            let (ix, iy) = (i % self.nx, i / self.nx);
            let k = iy / SMALL * self.sx + ix / SMALL;
            if self.small[k] < z {
                self.small[k] = z;
                let l = iy / (SMALL * LARGE) * self.lx + ix / (SMALL * LARGE);
                self.large[l] = self.large[l].max(z);
                self.max = self.max.max(z as f64);
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------
// The virtual print

struct Run<'a> {
    prog: &'a Program,
    timing: &'a Timing,
    lim: &'a Limits,
    /// Radius of the flat end of the nozzle (mm).
    tip: f64,
    reference: Option<&'a RefFacts>,
    text: &'a str,
    lines: Vec<&'a str>,
    /// Code of Bambu's own start, end, filament change, layer change and time-lapse.
    own: HashSet<(Section, String)>,
    /// The last line of the start code.
    start_end: u32,
    only_reference: bool,
    corners: HashMap<i32, [f64; 3]>,
    res: BTreeMap<usize, CheckResult>,
    outside: HashSet<(Section, String)>,
    cold: HashMap<Section, f64>,
    floating: Vec<[f64; 3]>,
    /// Collects the facts for the risk checks.
    watch: Watch<'a>,
}

/// A path: beads that follow each other without a travel between them.
struct Path {
    id: u32,
    on_something: bool,
    start: usize,
}

impl<'a> Run<'a> {
    fn new(text: &'a str, prog: &'a Program, timing: &'a Timing, lim: &'a Limits, reference: Option<&'a RefFacts>) -> Run<'a> {
        let own_config;
        let c = match reference {
            Some(r) => &r.config,
            None => {
                own_config = EmbeddedConfig::parse(text);
                &own_config
            }
        };
        let mut own = HashSet::new();
        let templates: [(&str, &[Section]); 5] = [
            ("machine_start_gcode", &[Section::Start]),
            ("machine_end_gcode", &[Section::End]),
            ("change_filament_gcode", &[Section::ToolChange, Section::Flush]),
            ("time_lapse_gcode", &[Section::Print]),
            ("layer_change_gcode", &[Section::Print]),
        ];
        for (key, sections) in templates {
            for l in c.get(key).unwrap_or("").split("\\n") {
                let l = code_without_speed(l);
                if !l.is_empty() {
                    own.extend(sections.iter().map(|s| (*s, l.clone())));
                }
            }
        }
        let mut corners: HashMap<i32, [f64; 3]> = HashMap::new();
        for ev in &prog.events {
            if let Event::Move(m) = ev {
                if m.kind == MoveKind::Extrude && m.section == Section::Print && m.object >= 0 && !aux_role(&prog.roles[m.role as usize]) {
                    let c = corners.entry(m.object).or_insert([f64::MAX, f64::MAX, 0.0]);
                    for p in [m.from, m.to] {
                        c[0] = c[0].min(p[0]);
                        c[1] = c[1].min(p[1]);
                    }
                }
            }
        }
        Run {
            prog,
            timing,
            lim,
            tip: 0.4,
            reference,
            text,
            lines: text.lines().collect(),
            own,
            start_end: prog.events.iter().filter_map(|e| if let Event::Move(m) = e { (m.section == Section::Start).then_some(m.line) } else { None }).max().unwrap_or(0),
            only_reference: false,
            corners,
            res: BTreeMap::new(),
            outside: HashSet::new(),
            cold: HashMap::new(),
            floating: Vec::new(),
            watch: Watch::new(text, prog, timing, lim),
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn find(
        &mut self,
        n: usize,
        result: Outcome,
        kind: &str,
        event: usize,
        position: [f64; 3],
        (value, limit, unit): (f64, f64, &'static str),
        plastic_line: Option<u32>,
    ) {
        let (line, layer, object) = match self.prog.events.get(event) {
            Some(Event::Move(m)) => (m.line, m.layer, (m.object >= 0).then_some(m.object)),
            Some(Event::Temp { line, .. }) => (*line, 0, None),
            _ => (0, 0, None),
        };
        let c = object.and_then(|o| self.corners.get(&o));
        let f = Finding {
            check: NAMES[n - 1].0,
            result,
            kind: kind.to_string(),
            line,
            layer,
            time_s: self.timing.start.get(event).copied().unwrap_or(0.0),
            position,
            model_position: c.map(|c| [position[0] - c[0], position[1] - c[1], position[2] - c[2]]),
            object,
            value,
            limit,
            unit,
            plastic_line,
        };
        let r = self.res.entry(n).or_insert_with(|| empty(n));
        match result {
            Outcome::Fail => r.fails += 1,
            _ => r.baselines += 1,
        }
        r.result = r.result.max(result);
        let badness = |f: &Finding| (f.result, (f.value - f.limit).abs());
        if r.worst.as_ref().is_none_or(|w| badness(&f) > badness(w)) {
            r.worst = Some(f.clone());
        }
        if r.findings.len() < SHOWN {
            r.findings.push(f);
        }
    }

    fn all(&mut self) {
        let prog = self.prog;
        let mut map = Map::new(prog, self.lim.space.size);
        let mut path = Path { id: 0, on_something: true, start: 0 };
        let (mut now, mut target) = (25.0f64, 0.0f64);
        let rates = Thermal::default();
        for (i, ev) in prog.events.iter().enumerate() {
            match ev {
                Event::Temp { target: t, wait, bed: false, .. } => {
                    target = *t;
                    if *wait {
                        now = *t;
                    }
                }
                Event::Move(m) => {
                    self.volume(i, m);
                    self.cold(i, m, now, target);
                    if !self.only_reference {
                        self.collisions(i, m, &map);
                    }
                    if m.kind != MoveKind::Extrude {
                        self.watch.travel(i, m, now, |x, y| map.ground(x, y));
                    }
                    self.lay(i, m, &mut map, &mut path);
                }
                Event::Fan { fan, speed, .. } => self.watch.fan(*fan as i32, *speed),
                _ => {}
            }
            let d = self.timing.dur[i];
            now = if now < target { (now + rates.nozzle_heat * d).min(target) } else { (now - rates.nozzle_cool * d).max(target) };
        }
        self.end_path(&path);
    }

    /// Bambu's own code may do this: the reference does it, or its templates have the line.
    fn is_own_code(&self, m: &Move) -> bool {
        let key = (m.section, code_without_speed(self.line(m.line)));
        self.own.contains(&key) || self.reference.is_some_and(|r| r.outside.contains(&key))
    }

    fn line(&self, n: u32) -> &'a str {
        self.lines.get((n as usize).wrapping_sub(1)).copied().unwrap_or("")
    }

    /// C5 and C6. The move that goes there counts, not the plastic pushed while the nozzle stays there.
    fn volume(&mut self, i: usize, m: &Move) {
        if m.from == m.to {
            return;
        }
        let s = &self.lim.space;
        // an axis that does not move was examined before
        let over = (0..3).filter(|&k| m.from[k] != m.to[k]).map(|k| (-m.to[k]).max(m.to[k] - s.size[k])).fold(f64::MIN, f64::max);
        let e = s.excluded;
        let inside = |p: [f64; 3]| (p[0] - e[0]).min(e[2] - p[0]).min(p[1] - e[1]).min(e[3] - p[1]);
        let depth = if m.kind == MoveKind::Extrude { inside(m.from).max(inside(m.to)).max(crossing(m, e)) } else { 0.0 };
        if over <= 1e-3 && depth <= 1e-3 {
            return;
        }
        if self.only_reference {
            self.outside.insert((m.section, code_without_speed(self.line(m.line))));
            return;
        }
        if self.is_own_code(m) {
            return;
        }
        if over > 1e-3 {
            self.find(5, Outcome::Fail, "outside_volume", i, m.to, (over, 0.0, "mm"), None);
        }
        if depth > 1e-3 {
            self.find(6, Outcome::Fail, "excluded_corner", i, m.to, (depth, 0.0, "mm"), None);
        }
    }

    /// C7.
    fn cold(&mut self, i: usize, m: &Move, now: f64, target: f64) {
        if !matches!(m.kind, MoveKind::Extrude | MoveKind::Unretract) || m.melt <= 0.0 {
            return;
        }
        let lo = self.lim.temp_range(m.tool).0;
        let t = now.min(target);
        if t >= lo - 0.5 {
            return;
        }
        let under = lo - t;
        let worst = self.cold.entry(m.section).or_insert(0.0);
        *worst = worst.max(under);
        let known = self.reference.and_then(|r| r.cold.get(&m.section)).copied().unwrap_or(0.0);
        let result = if under <= known + 0.5 { Outcome::Baseline } else { Outcome::Fail };
        if !self.only_reference {
            self.find(7, result, "nozzle_too_cold", i, m.to, (t, lo, "°C"), None);
        }
    }

    /// C1 to C4: with the plastic that is there before this move.
    fn collisions(&mut self, i: usize, m: &Move, map: &Map) {
        let z = Seg::of(m).min_z();
        if map.max <= z + TOUCH || m.from == m.to {
            return;
        }
        // Bambu's start code cleans the nozzle on the plate, on the end of its own purge line
        let wipe = |h: &Hit| m.section == Section::Start && h.line <= self.start_end && self.is_own_code(m);
        if let Some(h) = self.nozzle(m, map, 0.0, |_, _, _| 0.0).filter(|h| !wipe(h)) {
            self.find(1, Outcome::Fail, "nozzle", i, [h.x, h.y, z], (h.over, TOUCH, "mm"), Some(h.line));
        }
        let space = self.lim.space.clone();
        let found = [
            (2, "toolhead", self.highest(m, map, self.lim.head_radius, self.head(), false, 0.0, |_, _, _| 0.0)),
            (3, "rods", self.highest(m, map, space.rod_distance, space.rod_height, true, 0.0, |_, _, _| 0.0)),
            (4, "lid", self.highest(m, map, 1000.0, space.lid_height, false, 0.0, |_, _, _| 0.0)),
        ];
        for (n, kind, hit) in found {
            if let Some(h) = hit {
                self.find(n, Outcome::Fail, kind, i, [h.x, h.y, z], (h.over, 0.0, "mm"), Some(h.line));
            }
        }
    }

    /// Height of the toolhead above the tip of the nozzle.
    fn head(&self) -> f64 {
        self.lim.nozzle_height - 1.0
    }

    /// The plastic that is most in the way of the nozzle: a flat tip, then a 45° cone up to the toolhead.
    /// `lift`: how much the plastic moved up, by place and height, at most `most`.
    fn nozzle(&self, m: &Move, map: &Map, most: f64, lift: impl Fn(f64, f64, f64) -> f64) -> Option<Hit> {
        let s = Seg::of(m);
        let z = s.min_z();
        let tip = self.tip.max(self.lim.nozzle_diameter) + MARGIN;
        let mut hit: Option<Hit> = None;
        map.higher(&s, tip + self.head(), z + TOUCH - most, |c, t, d| {
            let z = s.z_near(tip, t, d.min(tip));
            let h = map.cells[c].height as f64;
            let (x, y) = map.centre(c);
            let over = h + lift(x, y, h) - z - (d - tip).max(0.0);
            if over > TOUCH && hit.as_ref().is_none_or(|w| over > w.over) {
                hit = Some(Hit { over, x, y, line: map.cells[c].line });
            }
        });
        hit
    }

    /// The highest plastic within `r` of the move that is more than `up` above the nozzle tip.
    #[allow(clippy::too_many_arguments)]
    fn highest(&self, m: &Move, map: &Map, r: f64, up: f64, rod: bool, most: f64, lift: impl Fn(f64, f64, f64) -> f64) -> Option<Hit> {
        let s = Seg::of(m);
        let z = s.min_z();
        let mut hit: Option<Hit> = None;
        let area = if rod {
            // the rods are as wide as the printer: a band along X
            Seg { a: [map.x0, s.a[1].min(s.b[1]), z], b: [map.x0 + map.nx as f64 * CELL, s.a[1].min(s.b[1]), z] }
        } else {
            s
        };
        let more = if rod { (s.a[1] - s.b[1]).abs() } else { 0.0 };
        map.higher(&area, r + more, z + up - most, |c, t, d| {
            let (x, y) = map.centre(c);
            if rod && (y < s.a[1].min(s.b[1]) - r || y > s.a[1].max(s.b[1]) + r) {
                return;
            }
            let z = if rod { z } else { s.z_near(r, t, d) };
            let h = map.cells[c].height as f64;
            let over = h + lift(x, y, h) - z - up;
            if over > TOUCH && hit.as_ref().is_none_or(|w| over > w.over) {
                hit = Some(Hit { over, x, y, line: map.cells[c].line });
            }
        });
        hit
    }

    /// Put the bead down, and C9.
    fn lay(&mut self, i: usize, m: &Move, map: &mut Map, path: &mut Path) {
        if m.kind != MoveKind::Extrude {
            if m.xy_len() > 1e-6 || (m.to[2] - m.from[2]).abs() > 1e-6 {
                self.end_path(path);
                *path = Path { id: path.id + 1, on_something: true, start: i + 1 };
            }
            return;
        }
        let s = Seg::of(m);
        let support = support_role(&self.prog.roles[m.role as usize]);
        if m.section != Section::Print {
            // a purge line: round, or flat if it is wider than the nozzle is high
            let round = (4.0 * m.de * self.lim.filament_area(m.tool) / m.xy_len().max(1e-6) / std::f64::consts::PI).sqrt();
            map.put(&s, (round / 2.0).clamp(0.05, 1.0), Some(s.min_z().min(round).max(0.0)), Cell { line: m.line, path: path.id, time: self.timing.start[i] as f32, ..Cell::default() }, None);
            return;
        }
        if path.start == i {
            path.on_something = false;
        } else if path.id == 0 && path.start == 0 {
            *path = Path { id: 1, on_something: false, start: i };
        }
        let r = m.width.max(0.1) / 2.0;
        if !path.on_something {
            let low = s.min_z() - m.layer_height - LIE;
            if low <= 0.0 {
                path.on_something = true;
            } else {
                let gap = self.lim.space.support_gap;
                let id = path.id;
                let mut touch = false;
                map.under(&s, r + 0.1, |c, _| {
                    let c = &map.cells[c];
                    let gap = if c.support != support { gap } else { 0.0 };
                    touch |= c.line != 0 && c.path != id && c.height as f64 >= low - gap;
                });
                path.on_something = touch;
            }
        }
        let outer = self.watch.is_outer(m);
        let time = self.timing.start[i] as f32;
        let mut touch = Touch {
            z: m.to[2],
            height: m.layer_height,
            low: s.min_z() - m.layer_height - LIE,
            gap: self.lim.space.support_gap,
            time,
            bins: vec![[0, 0]; (m.xy_len().ceil() as usize).max(1)],
            ..Touch::default()
        };
        map.put(&s, r, None, Cell { height: 0.0, line: m.line, path: path.id, support, outer, time }, Some(&mut touch));
        self.watch.bead(i, m, &touch, CELL * CELL);
    }

    fn end_path(&mut self, p: &Path) {
        if p.on_something {
            return;
        }
        let Some(Event::Move(m)) = self.prog.events.get(p.start) else { return };
        if m.kind != MoveKind::Extrude {
            return;
        }
        if self.only_reference {
            self.floating.push(m.from);
            return;
        }
        let same = |q: &[f64; 3]| (q[2] - m.from[2]).abs() < 0.02 && (q[0] - m.from[0]).hypot(q[1] - m.from[1]) < 1.0;
        let known = self.reference.is_some_and(|r| r.floating.iter().any(same));
        let result = if known { Outcome::Baseline } else { Outcome::Fail };
        self.find(9, result, "bead_in_the_air", p.start, m.from, (0.0, 0.0, ""), None);
    }

    /// C8: the limits that the report already found.
    fn profile(&mut self, report: &Report) {
        for (kind, v) in &report.worst_violations {
            if kind.ends_with("clamped_by_firmware") {
                continue; // the printer itself keeps these
            }
            // the same side of the limit, and not further from it
            let known = self.reference.and_then(|r| r.worst.get(kind)).is_some_and(|(value, limit)| {
                let side = (v.value - v.limit).signum();
                (value - limit).signum() == side && (v.value - v.limit).abs() <= (value - limit).abs() * 1.001 + 1e-4
            });
            let result = if known { Outcome::Baseline } else { Outcome::Fail };
            let i = self.prog.events.partition_point(|e| line_of(e) < v.line);
            let at = match self.prog.events.get(i) {
                Some(Event::Move(m)) => m.to,
                _ => [0.0; 3],
            };
            let unit = match kind.as_str() {
                "flow_above_cap" => "mm³/s",
                "nozzle_temp_out_of_range" => "°C",
                _ => "mm",
            };
            self.find(8, result, kind, i, at, (v.value, v.limit, unit), None);
            let r = self.res.get_mut(&8).unwrap();
            let more = report.violation_counts.get(kind).copied().unwrap_or(1) - 1;
            if known { r.baselines += more } else { r.fails += more }
        }
    }

    /// C10. Returns how it compared.
    fn same_plastic(&mut self) -> &'static str {
        let Some(r) = self.reference else {
            let mut e = empty(10);
            e.result = Outcome::NotChecked;
            self.res.insert(10, e);
            return "none";
        };
        let config = EmbeddedConfig::parse(self.text);
        if config.same_as(&r.config) {
            let here = block_volumes(self.prog, self.lim);
            let (mut k, mut l) = (0, 0);
            while k < here.len() || l < r.volumes.len() {
                let a = here.get(k).map_or(u64::MAX, |x| x.0);
                let b = r.volumes.get(l).map_or(u64::MAX, |x| x.0);
                let key = a.min(b);
                let (mut have, mut want, mut height) = (0.0, 0.0, 0.0);
                if a == key {
                    have = here[k].1 as f64;
                    height = here[k].2 as f64;
                    k += 1;
                }
                if b == key {
                    want = r.volumes[l].1 as f64;
                    height = r.volumes[l].2 as f64;
                    l += 1;
                }
                if (want - have).abs() > BLOCK_LOSS * height.max(0.05) {
                    let kind = if want > have { "plastic_missing" } else { "plastic_extra" };
                    self.lost(kind, key_position(key), (have, want, "mm³"));
                }
            }
            return "same_slice";
        }
        // other settings: each piece of surface needs plastic near it
        let same_colours = config.strs("filament_colour") == r.config.strs("filament_colour");
        let shift = match (extent(self.prog), r.extent) {
            (Some(a), Some(b)) if (0..2).all(|k| ((a[k + 3] - a[k]) - (b[k + 3] - b[k])).abs() < 1.0) => {
                [(a[0] + a[3] - b[0] - b[3]) / 2.0, (a[1] + a[4] - b[1] - b[4]) / 2.0]
            }
            _ => [0.0; 2],
        };
        let mut have: HashSet<([i32; 3], i32)> = HashSet::new();
        for ev in &self.prog.events {
            if let Event::Move(m) = ev {
                if is_model(self.prog, m) {
                    let tool = if same_colours { m.tool } else { 0 };
                    walk(m, |p| {
                        have.insert((block([p[0] - shift[0], p[1] - shift[1], p[2]]), tool));
                    });
                }
            }
        }
        let near = |b: &[i32; 3], tool: i32| {
            (-1..=1).any(|z| (-1..=1).any(|y| (-1..=1).any(|x| have.contains(&([b[0] + x, b[1] + y, b[2] + z], tool)))))
        };
        let mut missing: HashSet<[i32; 3]> = r
            .surface
            .iter()
            .zip(&r.surface_tool)
            .filter(|(b, t)| !near(b, if same_colours { **t } else { 0 }))
            .map(|(b, _)| *b)
            .collect();
        let mut order: Vec<[i32; 3]> = missing.iter().copied().collect();
        order.sort_unstable_by_key(|b| [b[2], b[1], b[0]]);
        for first in order {
            if !missing.remove(&first) {
                continue;
            }
            let (mut todo, mut size) = (vec![first], 0);
            while let Some(b) = todo.pop() {
                size += 1;
                for z in -1..=1 {
                    for y in -1..=1 {
                        for x in -1..=1 {
                            let n = [b[0] + x, b[1] + y, b[2] + z];
                            if missing.remove(&n) {
                                todo.push(n);
                            }
                        }
                    }
                }
            }
            if size >= SHAPE_GROUP {
                let at = [first[0] as f64 + 0.5 + shift[0], first[1] as f64 + 0.5 + shift[1], first[2] as f64 + 0.5];
                self.lost("surface_missing", at, (size as f64, SHAPE_GROUP as f64, "mm³"));
            }
        }
        "shape"
    }

    /// A C10 finding has no line in this file. Show the next bead at that height.
    fn lost(&mut self, kind: &str, at: [f64; 3], value: (f64, f64, &'static str)) {
        let shown = self.res.get(&10).map_or(0, |r| r.findings.len());
        let i = if shown < SHOWN {
            let near = |m: &Move| m.kind == MoveKind::Extrude && m.section == Section::Print && m.to[2] >= at[2] - 0.005;
            self.prog.events.iter().position(|e| matches!(e, Event::Move(m) if near(m))).unwrap_or(self.prog.events.len().saturating_sub(1))
        } else {
            0
        };
        self.find(10, Outcome::Fail, kind, i, at, value, None);
    }

    fn finish(mut self, compared: &'static str) -> Checks {
        let checks: Vec<CheckResult> = (1..=NAMES.len()).map(|n| self.res.remove(&n).unwrap_or_else(|| empty(n))).collect();
        let result = checks.iter().map(|c| c.result).filter(|r| *r != Outcome::NotChecked).max().unwrap_or(Outcome::Ok);
        Checks { result, compared, checks }
    }
}

fn empty(n: usize) -> CheckResult {
    let (check, name) = NAMES[n - 1];
    CheckResult { check, name, result: Outcome::Ok, fails: 0, baselines: 0, worst: None, findings: Vec::new() }
}

fn line_of(e: &Event) -> u32 {
    match e {
        Event::Move(m) => m.line,
        Event::Dwell { line, .. }
        | Event::Sync { line }
        | Event::ToolChange { line, .. }
        | Event::Temp { line, .. }
        | Event::Fan { line, .. }
        | Event::ChamberAuto { line, .. } => *line,
    }
}

/// How deep a straight bead goes into a box when both its ends are outside (mm), about.
fn crossing(m: &Move, e: [f64; 4]) -> f64 {
    let n = (m.xy_len() / 0.5).ceil().min(2000.0) as usize;
    if m.from[0].min(m.to[0]) >= e[2] || m.from[1].min(m.to[1]) >= e[3] {
        return 0.0;
    }
    (1..n)
        .map(|k| {
            let t = k as f64 / n as f64;
            let p = [m.from[0] + t * (m.to[0] - m.from[0]), m.from[1] + t * (m.to[1] - m.from[1])];
            (p[0] - e[0]).min(e[2] - p[0]).min(p[1] - e[1]).min(e[3] - p[1])
        })
        .fold(0.0, f64::max)
}

// ---------------------------------------------------------------------------------------------
// C10

fn is_model(prog: &Program, m: &Move) -> bool {
    m.kind == MoveKind::Extrude && m.section == Section::Print && !aux_role(&prog.roles[m.role as usize])
}

/// Smallest and largest X, Y, Z of the model's beads.
fn extent(prog: &Program) -> Option<[f64; 6]> {
    let mut e = [f64::MAX, f64::MAX, f64::MAX, f64::MIN, f64::MIN, f64::MIN];
    for ev in &prog.events {
        if let Event::Move(m) = ev {
            if is_model(prog, m) {
                for p in [m.from, m.to] {
                    for k in 0..3 {
                        e[k] = e[k].min(p[k]);
                        e[k + 3] = e[k + 3].max(p[k]);
                    }
                }
            }
        }
    }
    (e[0] <= e[3]).then_some(e)
}

fn block(p: [f64; 3]) -> [i32; 3] {
    [p[0].floor() as i32, p[1].floor() as i32, p[2].floor() as i32]
}

/// Points along a bead, in the middle of its height, at most 0.5 mm from each other.
fn walk(m: &Move, mut f: impl FnMut([f64; 3])) {
    let n = (m.xy_len() / 0.5).ceil().max(1.0) as usize;
    let down = m.layer_height / 2.0;
    for k in 0..=n {
        let t = k as f64 / n as f64;
        let at = |a: usize| m.from[a] + t * (m.to[a] - m.from[a]);
        f([at(0), at(1), at(2) - down]);
    }
}

/// 1 mm blocks with a visible surface, and the filament of each.
fn surface_blocks(prog: &Program) -> (Vec<[i32; 3]>, Vec<i32>) {
    let mut s: HashSet<([i32; 3], i32)> = HashSet::new();
    for ev in &prog.events {
        if let Event::Move(m) = ev {
            if is_model(prog, m) && surface_role(&prog.roles[m.role as usize]) {
                walk(m, |p| {
                    s.insert((block(p), m.tool));
                });
            }
        }
    }
    s.into_iter().unzip()
}

// A block: Z and layer height in 0.01 mm, filament, X and Y in mm. Sorted from the plate up.
fn key(z: f64, tool: i32, x: i64, y: i64) -> u64 {
    let (x, y) = ((x + 512).clamp(0, 2047) as u64, (y + 512).clamp(0, 2047) as u64);
    ((z * 100.0).round().max(0.0) as u64) << 38 | ((tool.max(0) as u64) & 255) << 22 | y << 11 | x
}

fn key_position(k: u64) -> [f64; 3] {
    [(k & 2047) as f64 - 511.5, (k >> 11 & 2047) as f64 - 511.5, (k >> 38) as f64 / 100.0]
}

/// Model plastic (mm³) in each 1 mm block of each layer and filament, with the layer height, sorted.
fn block_volumes(prog: &Program, lim: &Limits) -> Vec<(u64, f32, f32)> {
    let mut all: Vec<(u64, f32, f32)> = Vec::with_capacity(prog.events.len() * 2);
    for ev in &prog.events {
        let Event::Move(m) = ev else { continue };
        if !is_model(prog, m) {
            continue;
        }
        let volume = m.de.max(0.0) * lim.filament_area(m.tool);
        // cut the bead where it crosses a whole millimetre
        let d = m.delta();
        let mut cuts = vec![0.0, 1.0];
        for a in 0..2 {
            if d[a].abs() > 1e-9 {
                let (lo, hi) = (m.from[a].min(m.to[a]), m.from[a].max(m.to[a]));
                let mut g = lo.floor() + 1.0;
                while g < hi {
                    cuts.push((g - m.from[a]) / d[a]);
                    g += 1.0;
                }
            }
        }
        cuts.sort_by(f64::total_cmp);
        for w in cuts.windows(2) {
            if w[1] - w[0] > 1e-9 {
                let t = (w[0] + w[1]) / 2.0;
                let (x, y) = (m.from[0] + t * d[0], m.from[1] + t * d[1]);
                let k = key(m.from[2].max(m.to[2]), m.tool, x.floor() as i64, y.floor() as i64);
                all.push((k, (volume * (w[1] - w[0])) as f32, m.layer_height as f32));
            }
        }
    }
    all.sort_unstable_by_key(|e| e.0);
    all.dedup_by(|b, a| {
        let same = a.0 == b.0;
        if same {
            a.1 += b.1;
        }
        same
    });
    all
}
