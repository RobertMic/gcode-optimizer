//! Risks R1, R3 to R7 and R9 (R2 is in `pressure.rs`, R8 in `shape.rs`): things that can go wrong, but that no hard limit forbids (docs/SIMULATOR_SPEC.md, 6.3).
//!
//! A risk never becomes a `fail`. Each one has a confidence. The limits here that have no source are estimates; a test
//! print must set them. `Watch` looks at the virtual print in `checks.rs`; `risks` turns what it saw into the report.

use crate::checks::{aux_role, RefFacts};
use crate::materials::Material;
use crate::scores::{Losses, Scores};
use crate::{EmbeddedConfig, Limits, Move, Program, Section, Timing};
use serde::Serialize;
use std::collections::{btree_map::Entry, BTreeMap, HashMap};

/// Distance between two looks at the ground below a travel (mm).
const STEP: f64 = 0.2;
/// Shortest run through open air that should have a retraction (mm): Bambu's `retraction_minimum_travel`.
const AIR_LENGTH: f64 = 1.0;
/// Estimate: time in open air that can make a string in spite of the retraction (s).
const AIR_TIME: f64 = 1.0;
/// Estimate: part of the print time in open air, without retraction, that gives the full loss of quality.
const AIR_SHARE: f64 = 0.02;
const AIR_LOSS: f64 = 0.05;
/// Estimate: length of a bead with nothing below it that sags (mm), with the fan speed of the profile.
const HANG_LENGTH: f64 = 10.0;
/// A bead hangs where less than this part of its width has plastic below it.
const HANG_HELD: f64 = 0.25;
/// A bridge that turns more than 45 degrees starts a new span (cosine).
const TURN: f64 = 0.7;
const HANG_LOSS: f64 = 0.1;
/// Estimate: the weakest layer against solid plastic.
const WEAK: f64 = 0.5;
/// Estimate: height of an object against the diameter of a round foot with the same area.
const SLIM: f64 = 5.0;
/// Fan speeds that differ by less are equal (0 to 1).
const FAN: f64 = 0.1;
/// Less plastic than this in one layer does not give a risk (mm³).
const LITTLE: f64 = 0.05;
/// The layer time may be this much below the limit: our time model is not exact.
const SOON: f64 = 0.9;
const SHOWN: usize = 20;

const NAMES: [(&str, &str); 7] = [
    ("R1", "stringing"),
    ("R3", "small areas that stay too hot"),
    ("R4", "weak bond between layers"),
    ("R5", "overhangs and bridges that sag"),
    ("R6", "incorrect fan speed"),
    ("R7", "object that can become loose"),
    ("R9", "wet filament"),
];

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Confidence {
    Low,
    Medium,
    High,
}

impl Confidence {
    pub fn word(self) -> &'static str {
        match self {
            Confidence::Low => "low",
            Confidence::Medium => "medium",
            Confidence::High => "high",
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Risk {
    pub kind: &'static str,
    pub confidence: Confidence,
    pub line: u32,
    pub layer: i32,
    /// The last layer, if the same thing occurs in layers that follow each other.
    pub to_layer: i32,
    pub time_s: f64,
    pub position: [f64; 3],
    pub model_position: Option<[f64; 3]>,
    pub object: Option<i32>,
    /// Filament number, from 1.
    pub filament: i32,
    pub value: f64,
    pub limit: f64,
    pub unit: &'static str,
    /// The reference has the same risk at the same position. None: there is no reference, or this risk is not compared.
    pub in_reference: Option<bool>,
}

#[derive(Debug, Clone, Serialize)]
pub struct RiskResult {
    pub risk: &'static str,
    pub name: &'static str,
    pub count: usize,
    /// How many of them the reference does not have.
    pub new: usize,
    /// At most 20; those that the reference does not have come first.
    pub findings: Vec<Risk>,
}

// ---------------------------------------------------------------------------------------------
// What the virtual print shows

/// What lies below one bead. `low`: plastic that reaches this height holds the bead.
#[derive(Default)]
pub(crate) struct Touch {
    pub z: f64,
    pub height: f64,
    pub low: f64,
    pub gap: f64,
    pub time: f32,
    /// For each millimetre of the bead: cells, and cells with plastic below.
    pub bins: Vec<[u32; 2]>,
    /// Cells that this bead is the first to cover on the plate.
    pub plate: u32,
    pub age: f64,
    pub aged: u32,
}

impl Touch {
    pub fn cell(&mut self, t: f64, height: f32, time: f32, empty: bool, other: bool) {
        let height = height as f64;
        if !empty && height > self.z - 0.5 * self.height {
            return; // the same layer
        }
        let held = if self.low <= 0.0 {
            self.plate += empty as u32;
            true
        } else {
            !empty && height >= self.low - if other { self.gap } else { 0.0 }
        };
        if held && !empty {
            self.age += (self.time - time) as f64;
            self.aged += 1;
        }
        let n = self.bins.len();
        let b = &mut self.bins[((t * n as f64) as usize).min(n - 1)];
        b[0] += 1;
        b[1] += held as u32;
    }
}

/// Plastic below a point: height, and if it is part of a visible wall. `None`: the plate.
pub(crate) type Ground = Option<(f64, bool)>;

#[derive(Clone)]
struct Raw {
    kind: &'static str,
    event: usize,
    line: u32,
    layer: i32,
    to_layer: i32,
    time_s: f64,
    position: [f64; 3],
    object: i32,
    tool: i32,
    value: f64,
    limit: f64,
    unit: &'static str,
}

impl Raw {
    fn new(kind: &'static str, event: usize, m: &Move, time_s: f64, (value, limit, unit): (f64, f64, &'static str)) -> Raw {
        let (line, layer, position, object, tool) = (m.line, m.layer as i32, m.from, m.object, m.tool as i32);
        Raw { kind, event, line, layer, to_layer: layer, time_s, position, object, tool, value, limit, unit }
    }
}

/// One object in one layer, or one role in one layer.
#[derive(Clone)]
struct Part {
    first: Raw,
    sum: f64,
    weight: f64,
}

fn add(parts: &mut BTreeMap<(i32, i32, i32), Part>, key: (i32, i32, i32), sum: f64, weight: f64, raw: impl FnOnce() -> Raw) {
    let p = parts.entry(key).or_insert_with(|| Part { first: raw(), sum: 0.0, weight: 0.0 });
    p.sum += sum;
    p.weight += weight;
}

/// A travel through open air between two visible walls.
#[derive(Clone, Copy)]
pub(crate) struct AirRun {
    pub event: usize,
    pub start: [f64; 3],
    pub length: f64,
    pub from_s: f64,
    pub to_s: f64,
    /// The `fast` mode gives R1 for it.
    pub in_fast: bool,
}

/// What the virtual print of one file shows.
#[derive(Default)]
pub struct Facts {
    strings: Vec<Raw>,
    runs: Vec<AirRun>,
    hangs: Vec<Raw>,
    /// Time in open air by filament: each second counts less with more retraction and a lower temperature.
    air: BTreeMap<i32, f64>,
    /// Visible wall area that hangs, by filament, and all visible wall area.
    hang_area: BTreeMap<i32, f64>,
    wall_area: f64,
    /// (object, tool, z): time since the plastic below (s).
    ages: BTreeMap<(i32, i32, i32), Part>,
    /// (tool, role, z): speed of the part cooling fan.
    fans: BTreeMap<(i32, i32, i32), Part>,
    /// By object: the first bead, area on the plate (mm²), and height.
    feet: BTreeMap<i32, (Option<Raw>, f64, f64)>,
    /// Area on the plate of a brim or raft that names no object (mm²).
    loose_foot: f64,
    /// Plastic by filament (mm³).
    plastic: BTreeMap<i32, f64>,
    print_time: f64,
    config: EmbeddedConfig,
}

impl Facts {
    /// The filaments that put down plastic, from 0.
    pub fn tools(&self) -> Vec<i32> {
        self.plastic.keys().copied().collect()
    }

    pub(crate) fn air_runs(&self) -> &[AirRun] {
        &self.runs
    }

    /// The longest bridges. An overhang is not here: the bead at its side holds it. First event and length (mm).
    pub(crate) fn hangs(&self) -> impl Iterator<Item = (usize, f64)> {
        self.hangs.iter().filter(|h| h.kind == "long_bridge").map(|h| (h.event, h.value))
    }
}

/// A run through open air.
struct Air {
    event: usize,
    start: [f64; 3],
    /// Start and end (s since the start of the print).
    from_s: f64,
    to_s: f64,
    length: f64,
    time: f64,
    weighted: f64,
    retracted: f64,
}

/// A bead with nothing below it.
struct Hang {
    raw: Raw,
    length: f64,
    /// Direction of the last bead.
    to: [f64; 2],
}

pub(crate) struct Watch<'a> {
    prog: &'a Program,
    timing: &'a Timing,
    lim: &'a Limits,
    facts: Facts,
    fan: f64,
    retracted: f64,
    /// The last bead: (z, layer height). `None` after another section.
    bead: Option<(f64, f64)>,
    /// The last plastic below the nozzle is part of a visible wall.
    from_wall: bool,
    air: Option<Air>,
    hang: Option<Hang>,
}

/// The value for one filament. Bambu writes one value, or one for each filament; `nil` means no value.
fn value(c: &EmbeddedConfig, key: &str, tool: i32) -> Option<f64> {
    let all: Vec<&str> = c.get(key)?.split([',', ';']).collect();
    all.get(tool.max(0) as usize).or(all.first())?.trim().trim_end_matches('%').parse().ok()
}

pub(crate) fn visible_wall(role: &str) -> bool {
    role == "Outer wall" || role == "Overhang wall"
}

fn height_key(z: f64) -> i32 {
    (z * 100.0).round() as i32
}

impl<'a> Watch<'a> {
    pub fn new(text: &str, prog: &'a Program, timing: &'a Timing, lim: &'a Limits) -> Watch<'a> {
        let facts = Facts { config: EmbeddedConfig::parse(text), ..Default::default() };
        Watch { prog, timing, lim, facts, fan: 0.0, retracted: 0.0, bead: None, from_wall: false, air: None, hang: None }
    }

    /// Part cooling fan: `M106 S` and `M106 P1 S`.
    pub fn fan(&mut self, fan: i32, speed: f64) {
        if fan == 0 || fan == 1 {
            self.fan = speed;
        }
    }

    pub fn is_outer(&self, m: &Move) -> bool {
        visible_wall(&self.prog.roles[m.role as usize])
    }

    /// Each move that puts down no plastic.
    pub fn travel(&mut self, i: usize, m: &Move, temperature: f64, ground: impl Fn(f64, f64) -> Ground) {
        self.retracted = (self.retracted - m.de).max(0.0);
        if m.section != Section::Print {
            self.bead = None;
            self.air = None;
        }
        let length = m.xy_len();
        if length > 1e-6 || (m.to[2] - m.from[2]).abs() > 1e-6 {
            self.end_hang();
        }
        let Some((z, height)) = self.bead else { return };
        let full = value(&self.facts.config, "filament_retraction_length", m.tool as i32)
            .or(value(&self.facts.config, "retraction_length", 0))
            .unwrap_or(0.8);
        let n = (length / STEP).ceil() as usize;
        let (step, time) = (length / n.max(1) as f64, self.timing.dur[i] / n.max(1) as f64);
        let (low, high) = self.lim.temp_range(m.tool);
        let heat = (1.0 + (temperature - (low + high) / 2.0) / (high - low).max(1.0)).clamp(0.5, 1.5);
        for k in 0..n {
            let t = (k as f64 + 0.5) / n as f64;
            let (x, y) = (m.from[0] + t * (m.to[0] - m.from[0]), m.from[1] + t * (m.to[1] - m.from[1]));
            match ground(x, y).filter(|g| g.0 >= z - 2.0 * height - 0.01) {
                Some((_, wall)) => {
                    self.end_air(wall, full);
                    self.from_wall = wall;
                }
                None if self.from_wall => {
                    let now = self.timing.start[i] + k as f64 * time;
                    let a = self.air.get_or_insert(Air { event: i, start: [x, y, z], from_s: now, to_s: now, length: 0.0, time: 0.0, weighted: 0.0, retracted: 0.0 });
                    a.length += step;
                    a.time += time;
                    a.to_s = now + time;
                    a.weighted += time * heat * (1.0 - 0.9 * (self.retracted / full.max(0.01)).min(1.0));
                    a.retracted = a.retracted.max(self.retracted);
                }
                None => {}
            }
        }
    }

    /// A string shows only between two visible walls.
    fn end_air(&mut self, wall: bool, full: f64) {
        let Some(a) = self.air.take().filter(|_| wall) else { return };
        let Some(crate::Event::Move(m)) = self.prog.events.get(a.event) else { return };
        *self.facts.air.entry(m.tool as i32).or_default() += a.weighted;
        let bad = a.length >= AIR_LENGTH && a.retracted < 0.5 * full || a.time > AIR_TIME;
        self.facts.runs.push(AirRun { event: a.event, start: a.start, length: a.length, from_s: a.from_s, to_s: a.to_s, in_fast: bad });
        let (kind, what) = if a.length >= AIR_LENGTH && a.retracted < 0.5 * full {
            ("open_air_without_retraction", (a.length, AIR_LENGTH, "mm"))
        } else if a.time > AIR_TIME {
            ("long_time_in_open_air", (a.time, AIR_TIME, "s"))
        } else {
            return;
        };
        let mut raw = Raw::new(kind, a.event, m, self.timing.start[a.event], what);
        raw.position = a.start;
        self.facts.strings.push(raw);
    }

    /// Each bead of the print. `cell` is the area of one cell (mm²).
    pub fn bead(&mut self, i: usize, m: &Move, t: &Touch, cell: f64) {
        let role: &str = &self.prog.roles[m.role as usize];
        let aux = aux_role(role);
        let wall = visible_wall(role);
        let start = self.timing.start[i];
        let tool = m.tool as i32;
        if self.air.is_some() {
            let full = value(&self.facts.config, "retraction_length", 0).unwrap_or(0.8);
            self.end_air(wall, full);
        }
        self.retracted = 0.0;
        self.bead = Some((m.to[2], m.layer_height));
        self.from_wall = wall;

        let f = &mut self.facts;
        let volume = m.de * self.lim.filament_area(m.tool);
        *f.plastic.entry(tool).or_default() += volume;
        let z = height_key(m.to[2]);
        add(&mut f.fans, (tool, m.role as i32, z), volume * self.fan, volume, || Raw::new("", i, m, start, (0.0, 0.0, "")));
        if aux {
            f.loose_foot += if m.object < 0 { t.plate as f64 * cell } else { 0.0 };
        }
        if m.object >= 0 {
            let foot = f.feet.entry(m.object).or_default();
            foot.1 += t.plate as f64 * cell;
            if !aux {
                foot.2 = foot.2.max(m.to[2]);
                foot.0.get_or_insert_with(|| Raw::new("", i, m, start, (0.0, 0.0, "")));
            }
        }
        if aux {
            return self.end_hang();
        }
        if t.aged > 0 {
            add(&mut f.ages, (m.object, tool, z), t.age, t.aged as f64, || Raw::new("", i, m, start, (0.0, 0.0, "")));
        }

        let length = m.xy_len();
        if wall {
            let (all, held) = t.bins.iter().fold((0, 0), |a, b| (a.0 + b[0], a.1 + b[1]));
            let area = length * m.layer_height;
            f.wall_area += area;
            if all > 0 {
                let free = 1.0 - held as f64 / all as f64;
                *f.hang_area.entry(tool).or_default() += area * ((free - 0.5) / 0.5).clamp(0.0, 1.0);
            }
        }
        // Infill and inner walls always cross the gaps of the infill below them. Nobody sees that.
        let bridge = role.to_ascii_lowercase().contains("bridge");
        if !wall && !bridge {
            return self.end_hang();
        }
        let to = [m.to[0] - m.from[0], m.to[1] - m.from[1]];
        if let Some(h) = self.hang.as_ref().filter(|_| bridge) {
            // The lines of a bridge go back and forth: each line is one span.
            let turn = (h.to[0] * to[0] + h.to[1] * to[1]) / (h.to[0].hypot(h.to[1]) * to[0].hypot(to[1])).max(1e-9);
            if turn < TURN {
                self.end_hang();
            }
        }
        let kind = if bridge { "long_bridge" } else { "free_overhang" };
        let step = length / t.bins.len().max(1) as f64;
        for (k, b) in t.bins.iter().enumerate() {
            if b[0] > 0 && b[1] as f64 >= HANG_HELD * b[0] as f64 {
                self.end_hang();
            } else if b[0] > 0 {
                let (fan, config) = (self.fan, &self.facts.config);
                let h = self.hang.get_or_insert_with(|| {
                    let want = value(config, "overhang_fan_speed", tool).unwrap_or(0.0) / 100.0;
                    let cooled = if want > 0.0 { (fan / want).min(1.0) } else { 1.0 };
                    let mut raw = Raw::new(kind, i, m, start, (0.0, HANG_LENGTH * (0.5 + 0.5 * cooled), "mm"));
                    let t = k as f64 * step / length.max(1e-9);
                    raw.position = [0, 1, 2].map(|a| m.from[a] + t * (m.to[a] - m.from[a]));
                    Hang { raw, length: 0.0, to }
                });
                h.length += step;
                h.to = to;
            }
        }
    }

    fn end_hang(&mut self) {
        if let Some(mut h) = self.hang.take() {
            if h.length > h.raw.limit {
                h.raw.value = h.length;
                self.facts.hangs.push(h.raw);
            }
        }
    }

    pub fn finish(mut self) -> Facts {
        self.end_hang();
        // A bridge has many lines: for each object and layer, keep the longest.
        let mut longest: BTreeMap<(i32, i32, &str), Raw> = BTreeMap::new();
        for r in std::mem::take(&mut self.facts.hangs) {
            match longest.entry((r.layer, r.object, r.kind)) {
                Entry::Occupied(mut o) if r.value > o.get().value => _ = o.insert(r),
                Entry::Occupied(_) => {}
                Entry::Vacant(v) => _ = v.insert(r),
            }
        }
        self.facts.hangs = longest.into_values().collect();
        self.facts.print_time = self.timing.dur.iter().sum();
        self.facts
    }
}

// ---------------------------------------------------------------------------------------------
// The report

/// Put layers that follow each other into one finding with the worst value. `parts` are in order of key, then Z.
fn join(parts: Vec<((i32, i32), Raw)>, worse: impl Fn(&Raw, &Raw) -> bool) -> Vec<Raw> {
    let mut out: Vec<((i32, i32), Raw)> = Vec::new();
    for (key, r) in parts {
        match out.last_mut() {
            Some((k, o)) if *k == key && r.layer <= o.to_layer + 1 && r.layer >= o.to_layer => {
                o.to_layer = r.layer;
                if worse(&r, o) {
                    (o.value, o.limit) = (r.value, r.limit);
                }
            }
            _ => out.push((key, r)),
        }
    }
    out.into_iter().map(|o| o.1).collect()
}

fn too_soon(f: &Facts, lim: &Limits) -> Vec<Raw> {
    let parts = f.ages.iter().filter_map(|(&(object, tool, _), p)| {
        let (value, limit) = (p.sum / p.weight, lim.min_layer_time(p.first.tool as _));
        (value < SOON * limit).then(|| ((object, tool), Raw { kind: "short_layer_time", value, limit, unit: "s", ..p.first.clone() }))
    });
    join(parts.collect(), |a, b| a.value < b.value)
}

/// Object, first layer and last layer of each finding "short_layer_time".
pub fn short_layers(f: &Facts, lim: &Limits) -> Vec<(i32, i32, i32)> {
    too_soon(f, lim).iter().map(|r| (r.object, r.layer, r.to_layer)).collect()
}

/// With the same slice: against the fan of the reference. Otherwise: against the lowest speed in the profile.
fn wrong_fan(f: &Facts, reference: Option<&Facts>) -> (Vec<Raw>, Confidence) {
    let same = reference.filter(|r| f.config.same_as(&r.config));
    let c = &reference.unwrap_or(f).config;
    let parts = f.fans.iter().filter(|(_, p)| p.weight > LITTLE).filter_map(|(k, p)| {
        let tool = k.0;
        let value = p.sum / p.weight;
        let (kind, limit) = match same {
            Some(r) => {
                let q = r.fans.get(k)?;
                ("fan_differs", q.sum / q.weight)
            }
            None => {
                let on = |key: &str| self::value(c, key, tool).unwrap_or(0.0);
                // without `reduce_fan_stop_start_freq` the fan may stop in slow layers
                let always = on("reduce_fan_stop_start_freq") > 0.0;
                let ramp = on("close_fan_the_first_x_layers").max(on("full_fan_speed_layer"));
                if !always || p.first.layer as f64 <= ramp + 1.0 {
                    return None;
                }
                ("fan_too_slow", on("fan_min_speed") / 100.0)
            }
        };
        let wrong = if same.is_some() { (value - limit).abs() > FAN } else { value < limit - FAN };
        wrong.then(|| ((tool, k.1), Raw { kind, value: value * 100.0, limit: limit * 100.0, unit: "%", ..p.first.clone() }))
    });
    let confidence = if same.is_some() { Confidence::High } else { Confidence::Medium };
    (join(parts.collect(), |a, b| (a.value - a.limit).abs() > (b.value - b.limit).abs()), confidence)
}

fn slim(f: &Facts) -> Vec<Raw> {
    let shared = f.loose_foot / f.feet.len().max(1) as f64;
    let slim = f.feet.values().filter_map(|(first, area, height)| {
        let first = first.as_ref()?;
        if *area <= 0.0 {
            return None; // it stands on a raft or on supports
        }
        let value = height / (2.0 * ((area + shared) / std::f64::consts::PI).sqrt());
        (value > SLIM).then(|| Raw { kind: "tall_on_small_foot", value, limit: SLIM, unit: "", ..first.clone() })
    });
    slim.collect()
}

/// The weakest layer of `scores`. Its value has the contact area; the report adds nothing to the score.
fn weak(f: &Facts, s: &Scores) -> Option<Raw> {
    let w = &s.strength;
    let z = height_key(w.weakest_z);
    let next = f.ages.iter().filter(|(k, _)| k.2 > z).min_by_key(|(k, _)| k.2)?.1;
    (w.weakest < WEAK).then(|| Raw { kind: "small_contact_area", value: w.weakest, limit: WEAK, unit: "", ..next.first.clone() })
}

/// The risks of a file, and what they take from its scores.
pub fn risks(f: &Facts, reference: Option<&RefFacts>, materials: &[Material], s: Option<&Scores>, lim: &Limits, corners: &HashMap<i32, [f64; 3]>) -> (Vec<RiskResult>, Losses) {
    let reference = reference.map(|r| &r.risks);
    let material = |tool: i32| materials.iter().find(|m| m.filament == tool + 1);
    let on = |tool: i32, effect: &str| material(tool).is_some_and(|m| m.is_on(effect));
    let mut out = Vec::new();
    let mut report = |name: &'static str, confidence: &dyn Fn(i32) -> Confidence, found: Vec<Raw>, known: Option<Vec<Raw>>| {
        let same = |a: &Raw, b: &Raw| {
            a.kind == b.kind && a.object == b.object && (a.position[2] - b.position[2]).abs() < 0.02
                && (a.position[0] - b.position[0]).hypot(a.position[1] - b.position[1]) < 1.0
        };
        // in order of height, so that each finding looks only at its own layer of the reference
        let mut by_z: BTreeMap<i32, Vec<&Raw>> = BTreeMap::new();
        known.iter().flatten().for_each(|k| by_z.entry(height_key(k.position[2])).or_default().push(k));
        let mut all: Vec<Risk> = found
            .iter()
            .map(|r| {
                let z = height_key(r.position[2]);
                let p = r.position;
                Risk {
                    kind: r.kind,
                    confidence: confidence(r.tool),
                    line: r.line,
                    layer: r.layer,
                    to_layer: r.to_layer,
                    time_s: r.time_s,
                    position: p,
                    model_position: corners.get(&r.object).map(|c| [p[0] - c[0], p[1] - c[1], p[2] - c[2]]),
                    object: (r.object >= 0).then_some(r.object),
                    filament: r.tool + 1,
                    value: r.value,
                    limit: r.limit,
                    unit: r.unit,
                    in_reference: known.is_some().then(|| by_z.range(z - 2..=z + 2).any(|(_, l)| l.iter().any(|k| same(r, k)))),
                }
            })
            .collect();
        all.sort_by_key(|r| (r.in_reference, r.line));
        let (count, new) = (all.len(), all.iter().filter(|r| r.in_reference == Some(false)).count());
        all.truncate(SHOWN);
        let name = NAMES.iter().find(|n| n.0 == name).expect("a risk in the list");
        out.push(RiskResult { risk: name.0, name: name.1, count, new, findings: all });
    };
    let of = |l: &[Raw], effect: &str| l.iter().filter(|r| on(r.tool, effect)).cloned().collect::<Vec<_>>();
    let (low, medium) = (|_: i32| Confidence::Low, |_: i32| Confidence::Medium);

    let likely = |tool: i32| if material(tool).is_some_and(|m| m.is_like("stringing")) { Confidence::Low } else { Confidence::Medium };
    report("R1", &likely, of(&f.strings, "stringing"), reference.map(|r| r.strings.clone()));
    report("R3", &medium, too_soon(f, lim), reference.map(|r| too_soon(r, lim)));
    let bonds: Vec<Raw> = s.and_then(|s| weak(f, s)).into_iter().collect();
    report("R4", &low, of(&bonds, "layer_bond"), None);
    report("R5", &low, of(&f.hangs, "sag"), reference.map(|r| r.hangs.clone()));
    let (fans, sure) = wrong_fan(f, reference);
    report("R6", &|_| sure, fans, (sure == Confidence::High).then(Vec::new));
    report("R7", &low, slim(f), reference.map(slim));

    let plastic: f64 = f.plastic.values().sum::<f64>().max(1e-9);
    let mut losses = Losses { strength: 1.0, ..Default::default() };
    let mut air = 0.0;
    for m in materials {
        let tool = m.filament - 1;
        let part = f.plastic.get(&tool).copied().unwrap_or(0.0) / plastic;
        losses.strength -= part * (1.0 - m.wet_strength());
        losses.holes += part * m.wet_holes();
        if m.is_on("stringing") {
            air += f.air.get(&tool).copied().unwrap_or(0.0) * m.wet_flow();
        }
        if m.is_on("sag") {
            losses.sag += HANG_LOSS * f.hang_area.get(&tool).copied().unwrap_or(0.0) / f.wall_area.max(1e-9);
        }
    }
    losses.strings = AIR_LOSS * (air / f.print_time.max(1e-9) / AIR_SHARE).min(1.0);

    let wet = materials.iter().filter(|m| m.is_on("moisture") && m.humidity.value > 50.0).filter_map(|m| {
        let first = f.fans.values().map(|p| &p.first).filter(|r| r.tool == m.filament - 1).min_by_key(|r| r.event)?;
        Some(Raw { kind: "wet_filament", value: m.humidity.value, limit: 50.0, unit: "% RH", ..first.clone() })
    });
    let sure = |tool: i32| if material(tool).is_some_and(|m| m.is_like("moisture")) { Confidence::Low } else { Confidence::Medium };
    report("R9", &sure, wet.collect(), None);
    (out, losses)
}
