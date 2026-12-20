//! Pressure in the nozzle, for the `accurate` mode (docs/SIMULATOR_SPEC.md, 6.3: R1 and R2).
//!
//! Pressure compresses the filament and the liquid plastic. The nozzle then holds K · v more filament than without
//! pressure (mm), where v is the speed of the filament (mm/s) and K is the pressure factor (s). The plastic comes out
//! at the speed `held / K`, so a change of the extruder speed has its effect with a delay of about K.
//!
//! The printer knows this: it adds its own K · v. Then only the error of its K is left. After a decrease of the speed, too
//! much plastic comes out and the line becomes wide; after an increase it becomes thin. Nobody knows the sign or the size
//! of the error for one print. We use one size for it, so the results say where a line can be uneven, not that it is.
//!
//! Not here: leaks from gravity, steam or heat, the form of the compensation in the firmware (not published), and the
//! limits of the extruder motor.

use crate::heat::HeatRisk;
use crate::materials::Material;
use crate::planner::Timing;
use crate::risks::{visible_wall, Confidence, Facts};
use crate::{Event, Limits, Move, MoveKind, Program, Section};
use serde::Serialize;
use std::collections::BTreeMap;

pub const STEP: &str = "pressure";
/// Bambu's start G-code for the X1C uses these factors (s) if the calibration fails. Nozzle diameter (mm) and factor.
const FACTORS: [(f64, f64); 4] = [(0.2, 0.08), (0.4, 0.02), (0.6, 0.015), (0.8, 0.01)];
/// Estimate: error of the factor. Calibration of one filament again and again gave 0.011 to 0.022, which is 33% from the
/// mean. In a study with ABS, compensation left 32% to 45% of the error (Kazmer and Peterson, UMass Lowell).
const ERROR: f64 = 0.33;
/// Estimate: a visible wall that moves by this much (mm) shows.
pub(crate) const UNEVEN: f64 = 0.05;
/// Estimate: a thinner string does not show (mm), and neither does a shorter one.
const STRING: f64 = 0.05;
const STRING_LENGTH: f64 = 1.0;
/// After this many time constants, the flow is constant again.
const SETTLED: f64 = 8.0;
/// Estimate: after a wait this long (s), no pressure is left, also if the filament is pulled back. Bambu's G-code for a
/// filament change waits 3 s and adds 2 mm for the plastic that comes out.
const REST: f64 = 1.0;
const SHOWN: usize = 20;

#[derive(Debug, Clone, Serialize)]
pub struct Pressure {
    /// Pressure factor (s): its first value in the print, and where it comes from: `gcode` or `nozzle`.
    pub factor_s: f64,
    pub factor_source: &'static str,
    /// Error of the factor that we assume (0 to 1).
    pub error: f64,
    /// Length of the visible walls (mm), and the part of it that is uneven by more than the limit (0 to 1).
    pub wall_mm: f64,
    pub uneven: f64,
    /// The most that the surface of a visible wall moves out and in (mm).
    pub most_out_mm: f64,
    pub most_in_mm: f64,
    /// Plastic that comes out while the nozzle moves through open air between visible walls (mm³).
    pub leak_mm3: f64,
    /// How many risks there are. `risks` has at most 20 for each kind, the worst first.
    pub count: usize,
    pub risks: Vec<HeatRisk>,
    /// For each event: the most that the surface of a visible wall moves out (mm); less than 0: in. NaN: no visible wall.
    #[serde(skip)]
    pub shifts: Vec<f32>,
}

/// The filament that the pressure holds in the nozzle.
struct Nozzle {
    /// The real factor and the factor of the printer (s).
    real: f64,
    printer: f64,
    /// Extra filament in the nozzle (mm). Less than 0: the end of the nozzle is empty.
    held: f64,
    /// Speed for which the printer compensates now (mm/s).
    advance: f64,
}

impl Nozzle {
    /// The printer changes its compensation to this speed at once.
    fn jump(&mut self, speed: f64) {
        self.held += self.printer * (speed - self.advance);
        self.advance = speed;
    }

    /// The extruder moves `feed` mm in `time` s. Gives the filament that comes out (mm).
    fn run(&mut self, feed: f64, time: f64) -> f64 {
        let (mut feed, mut time) = (feed, time);
        if time <= 0.0 {
            self.held += feed;
            return 0.0;
        }
        if self.held < 0.0 {
            if self.held + feed <= 0.0 {
                self.held += feed;
                return 0.0;
            }
            time *= 1.0 + self.held / feed;
            feed += self.held;
            self.held = 0.0;
        }
        let end = feed / time.max(1e-12) * self.real;
        let after = end + (self.held - end) * (-time / self.real).exp();
        if after < 0.0 {
            // The extruder pulls until the nozzle is empty. After that nothing goes back in.
            let rate = feed / time;
            let empty = self.real * (1.0 - self.held / end).ln();
            let out = (self.held + rate * empty).max(0.0);
            self.held = rate * (time - empty);
            return out;
        }
        let out = self.held + feed - after;
        self.held = after;
        out
    }
}

/// A short length of a visible wall.
#[derive(Clone, Copy, Default)]
struct Piece {
    length: f64,
    planned: f64,
    out: f64,
}

#[derive(Clone, Copy)]
struct Spot {
    event: usize,
    layer: i32,
    position: [f64; 3],
    value: f64,
}

struct Wall<'a> {
    prog: &'a Program,
    lim: &'a Limits,
    now: Piece,
    /// The event where `now` starts, and the one where `last` starts.
    from: usize,
    last_from: usize,
    shifts: Vec<f32>,
    last: Option<Piece>,
    /// (object, wide, layer): the worst place.
    worst: BTreeMap<(i32, bool, i32), Spot>,
    length: f64,
    uneven: f64,
    out: f64,
    inward: f64,
}

impl Wall<'_> {
    fn add(&mut self, i: usize, m: &Move, t: f64, p: Piece) {
        if self.now.length == 0.0 {
            self.from = i;
        }
        self.now.length += p.length;
        self.now.planned += p.planned;
        self.now.out += p.out;
        self.length += p.length;
        if self.now.length >= m.width.max(0.1) {
            self.look(i, m, t, self.now, self.from);
            self.last_from = self.from;
            self.last = Some(std::mem::take(&mut self.now));
        }
    }

    fn look(&mut self, i: usize, m: &Move, t: f64, p: Piece, from: usize) {
        let area = self.lim.filament_area(m.tool);
        let shift = (p.out - p.planned) * area / (p.length * m.layer_height).max(1e-9) / 2.0;
        self.out = self.out.max(shift);
        for s in &mut self.shifts[from..=i] {
            if s.is_nan() || shift.abs() > s.abs() as f64 {
                *s = shift as f32;
            }
        }
        self.inward = self.inward.max(-shift);
        if shift.abs() <= UNEVEN {
            return;
        }
        self.uneven += p.length;
        let layer = m.layer as i32;
        let spot = Spot { event: i, layer, position: [0, 1, 2].map(|a| m.from[a] + t * (m.to[a] - m.from[a])), value: shift.abs() };
        let old = self.worst.entry((m.object, shift > 0.0, layer));
        old.and_modify(|s| if spot.value > s.value { *s = spot }).or_insert(spot);
    }

    /// The wall ends. A short rest counts together with the piece before it.
    fn end(&mut self, i: usize) {
        let mut p = std::mem::take(&mut self.now);
        let last = self.last.take();
        let mut from = self.from;
        let Some(Event::Move(m)) = self.prog.events.get(i).filter(|_| p.length > 1e-6) else { return };
        if p.length < 0.5 * m.width {
            if let Some(l) = last {
                p = Piece { length: p.length + l.length, planned: p.planned + l.planned, out: p.out + l.out };
                from = self.last_from;
            }
        }
        self.look(i, m, 1.0, p, from);
    }
}

/// The factors of the G-code: line and value. The start G-code sets 0 and more during its own test.
fn factors(text: &str) -> Vec<(u32, f64)> {
    let of = |l: &str| l.trim().strip_prefix("M900 ")?.split(';').next()?.split_whitespace().find_map(|w| w.strip_prefix('K')?.parse::<f64>().ok());
    text.lines().enumerate().filter_map(|(i, l)| Some((i as u32 + 1, of(l)?))).filter(|f| f.1 > 0.0).collect()
}

/// Cumulated leak: time (s) and filament (mm).
fn leak_at(leaks: &[(f64, f64)], time: f64) -> f64 {
    let k = leaks.partition_point(|l| l.0 < time);
    match (k.checked_sub(1).map(|k| leaks[k]), leaks.get(k)) {
        (Some(a), Some(b)) => a.1 + (b.1 - a.1) * (time - a.0) / (b.0 - a.0).max(1e-12),
        (Some(a), None) => a.1,
        _ => 0.0,
    }
}

pub fn pressure(text: &str, prog: &Program, timing: &Timing, lim: &Limits, materials: &[Material], facts: &Facts) -> Pressure {
    pressure_with(text, prog, timing, lim, materials, facts, ERROR)
}

fn pressure_with(text: &str, prog: &Program, timing: &Timing, lim: &Limits, materials: &[Material], facts: &Facts, error: f64) -> Pressure {
    let usual = FACTORS.iter().min_by(|a, b| (a.0 - lim.nozzle_diameter).abs().total_cmp(&(b.0 - lim.nozzle_diameter).abs())).expect("a nozzle").1;
    let list = factors(text);
    let mut next = 0;
    let mut first = None;
    let mut n = Nozzle { real: usual * (1.0 + error), printer: usual, held: 0.0, advance: 0.0 };
    let mut wall = Wall { prog, lim, now: Piece::default(), from: 0, last_from: 0, shifts: vec![f32::NAN; prog.events.len()], last: None, worst: BTreeMap::new(), length: 0.0, uneven: 0.0, out: 0.0, inward: 0.0 };
    let mut on_wall = None::<usize>;
    let mut leaks: Vec<(f64, f64)> = vec![(0.0, 0.0)];
    let mut leaked = 0.0;
    // Filament that is pulled back now (mm)
    let mut pulled = 0.0f64;
    for (i, e) in prog.events.iter().enumerate() {
        let start = timing.start[i];
        let Event::Move(m) = e else {
            // A wait: what the pressure holds comes out.
            n.jump(0.0);
            leaked += n.run(0.0, timing.dur[i]);
            leaks.push((start + timing.dur[i], leaked));
            if timing.dur[i] >= REST || matches!(e, Event::ToolChange { .. }) {
                n.held = n.held.min(-pulled);
            }
            continue;
        };
        while next < list.len() && list[next].0 <= m.line {
            (n.printer, n.real) = (list[next].1, list[next].1 * (1.0 + error));
            next += 1;
        }
        if m.section == Section::Print {
            first.get_or_insert(n.printer);
        }
        let length = m.xyz_len();
        let bead = m.de > 0.0 && m.xy_len() > 1e-9;
        let seen = bead && m.section == Section::Print && m.kind == MoveKind::Extrude && visible_wall(&prog.roles[m.role as usize]);
        if !seen {
            if let Some(k) = on_wall.take() {
                wall.end(k);
            }
        }
        if !bead {
            n.jump(0.0);
        }
        pulled = if bead { 0.0 } else { (pulled - m.de).max(0.0) };
        // mm of filament for each mm of the path
        let per = if length > 1e-9 { m.de / length } else { m.de.signum() };
        let path = if length > 1e-9 { length } else { m.de.abs() };
        let (v0, v1, v2, a) = (timing.entry[i], timing.peak[i], timing.exit[i], timing.accel[i].max(1e-9));
        let (up, down) = (((v1 - v0) / a).max(0.0), ((v1 - v2) / a).max(0.0));
        let mut gone = 0.0;
        let mut at = start;
        for (from, to, time) in [(v0, v1, up), (v1, v1, (timing.dur[i] - up - down).max(0.0)), (v1, v2, down)] {
            let mut t = 0.0;
            while time - t > 1e-9 {
                let speed = from + (to - from) * t / time;
                let mut h = time - t;
                let steady = from == to && t > SETTLED * n.real;
                if !steady && (seen || from != to || !bead) {
                    h = h.min(n.real / 4.0);
                    if seen {
                        h = h.min(m.width.max(0.1) / 4.0 / speed.max(1.0));
                    }
                }
                let after = from + (to - from) * (t + h) / time;
                let d = (speed + after) / 2.0 * h;
                let mut feed = per * d;
                if bead {
                    n.jump(per * speed);
                    feed += n.printer * per * (after - speed);
                    n.advance = per * after;
                }
                let out = n.run(feed, h);
                gone += d;
                at += h;
                t += h;
                if seen {
                    wall.add(i, m, (gone / path).min(1.0), Piece { length: d, planned: per * d, out });
                } else if !bead && out > 0.0 {
                    if leaks.last().is_some_and(|l| l.0 < at - h) {
                        leaks.push((at - h, leaked));
                    }
                    leaked += out;
                    leaks.push((at, leaked));
                }
            }
        }
        if seen {
            on_wall = Some(i);
        }
    }
    if let Some(k) = on_wall {
        wall.end(k);
    }

    let risk = |risk: &'static str, kind: &'static str, event: usize, position: [f64; 3], value: f64, limit: f64, in_fast: bool| {
        let Event::Move(m) = &prog.events[event] else { unreachable!("only moves have risks") };
        HeatRisk {
            risk, kind, confidence: Confidence::Low, line: m.line, layer: m.layer as i32, to_layer: m.layer as i32, time_s: timing.start[event],
            position, object: (m.object >= 0).then_some(m.object), filament: m.tool as i32 + 1, value, limit, unit: "mm", in_fast,
        }
    };
    // Layers that follow each other are one risk, with the worst place of them.
    let mut lines: Vec<((i32, bool), HeatRisk)> = Vec::new();
    for (&(object, wide, _), s) in &wall.worst {
        let mut r = risk("R2", if wide { "line_too_wide" } else { "line_too_thin" }, s.event, s.position, s.value, UNEVEN, false);
        match lines.last_mut().filter(|(k, o)| *k == (object, wide) && s.layer == o.to_layer + 1) {
            Some((_, o)) if r.value > o.value => {
                (r.layer, r.to_layer) = (o.layer, s.layer);
                *o = r;
            }
            Some((_, o)) => o.to_layer = s.layer,
            None => lines.push(((object, wide), r)),
        }
    }
    let mut strings = Vec::new();
    let mut leak = 0.0;
    for a in facts.air_runs() {
        let Event::Move(m) = &prog.events[a.event] else { continue };
        if !materials.iter().any(|x| x.filament == m.tool as i32 + 1 && x.is_on("stringing")) {
            continue;
        }
        let volume = (leak_at(&leaks, a.to_s) - leak_at(&leaks, a.from_s)) * lim.filament_area(m.tool);
        leak += volume;
        let thick = (4.0 * volume / (std::f64::consts::PI * a.length)).sqrt();
        if a.length >= STRING_LENGTH && thick > STRING {
            strings.push(risk("R1", "leak_in_open_air", a.event, a.start, thick, STRING, a.in_fast));
        }
    }
    let mut risks: Vec<HeatRisk> = Vec::new();
    let all: Vec<HeatRisk> = lines.into_iter().map(|l| l.1).chain(strings).collect();
    for kind in ["line_too_wide", "line_too_thin", "leak_in_open_air"] {
        let mut some: Vec<HeatRisk> = all.iter().filter(|r| r.kind == kind).cloned().collect();
        some.sort_by(|a, b| b.value.total_cmp(&a.value).then(a.line.cmp(&b.line)));
        risks.extend(some.into_iter().take(SHOWN));
    }
    Pressure {
        factor_s: first.unwrap_or(usual),
        factor_source: if list.is_empty() { "nozzle" } else { "gcode" },
        error,
        wall_mm: wall.length,
        uneven: wall.uneven / wall.length.max(1e-9),
        most_out_mm: wall.out,
        most_in_mm: wall.inward,
        leak_mm3: leak,
        count: all.len(),
        risks,
        shifts: wall.shifts,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn nozzle(real: f64, printer: f64) -> Nozzle {
        Nozzle { real, printer, held: 0.0, advance: 0.0 }
    }

    /// Constant acceleration from `v0` to `v1` in `time`, in small steps. Gives the filament that comes out.
    fn ramp(n: &mut Nozzle, v0: f64, v1: f64, time: f64) -> f64 {
        let (steps, mut out) = (200, 0.0);
        for i in 0..steps {
            let (a, b) = (v0 + (v1 - v0) * i as f64 / steps as f64, v0 + (v1 - v0) * (i + 1) as f64 / steps as f64);
            n.jump(a);
            let feed = (a + b) / 2.0 * time / steps as f64 + n.printer * (b - a);
            n.advance = b;
            out += n.run(feed, time / steps as f64);
        }
        out
    }

    #[test]
    fn a_correct_factor_gives_the_planned_flow() {
        let mut n = nozzle(0.02, 0.02);
        for (a, b, time) in [(0.0, 6.0, 0.04), (6.0, 6.0, 0.5), (6.0, 1.0, 0.03)] {
            let out = ramp(&mut n, a, b, time);
            assert!((out - (a + b) / 2.0 * time).abs() < 1e-3, "{out}");
        }
    }

    /// The formula: too little plastic after the speed goes up by `v`, and too much after it goes down, is (real - printer) · v.
    #[test]
    fn the_error_is_the_difference_of_the_factors() {
        let (mut n, v) = (nozzle(0.03, 0.02), 6.0);
        let up = ramp(&mut n, 0.0, v, 0.04) + ramp(&mut n, v, v, 1.0) - v * 1.02;
        assert!((up + 0.01 * v).abs() < 1e-6, "{up}");
        let down = ramp(&mut n, v, 0.0, 0.04) + ramp(&mut n, 0.0, 0.0, 1.0) - v * 0.02;
        assert!((down - 0.01 * v).abs() < 1e-6, "{down}");
    }

    #[test]
    fn plastic_is_not_lost() {
        let mut n = nozzle(0.02, 0.0);
        let mut sum = 0.0;
        let mut fed = 0.0;
        for (feed, time) in [(1.0, 0.2), (-0.8, 0.03), (0.0, 0.1), (0.8, 0.03), (0.3, 0.1), (0.0, 1.0)] {
            let out = n.run(feed, time);
            assert!(out >= 0.0);
            sum += out;
            fed += feed;
            assert!((fed - sum - n.held).abs() < 1e-9);
        }
    }

    #[test]
    fn a_retraction_stops_the_leak() {
        let (mut open, mut back) = (nozzle(0.02, 0.0), nozzle(0.02, 0.0));
        open.run(5.0, 1.0);
        back.run(5.0, 1.0);
        let pulled = back.run(-0.8, 0.8 / 30.0);
        assert!(pulled < 0.05, "{pulled}");
        assert_eq!(back.run(0.0, 1.0), 0.0);
        assert!((open.run(0.0, 1.0) - 0.1).abs() < 1e-6);
    }

    /// Kazmer and Peterson: one wall of ABS, nozzle 0.4 mm, 0.5 x 0.2 mm, without compensation. The start was 0.26 mm wide
    /// and the end 1.27 mm. They measured each 2.5 mm, so we look at the first and the last 2.5 mm at 73.9 mm/s.
    /// Their printer has 47 mm of filament between the gears and the nozzle, so a factor of 0.03 to 0.1 s is usual.
    #[test]
    fn start_and_end_like_the_study() {
        let area = std::f64::consts::PI * 1.75f64.powi(2) / 4.0;
        let (per, v, acc, look) = (0.5 * 0.2 / area, 73.9, 3000.0, 2.5);
        let width = |out: f64| out * area / look / 0.2;
        let time = v / acc;
        let mut fits = Vec::new();
        for k in 1..=20 {
            let mut n = nozzle(k as f64 * 0.01, 0.0);
            let first = width(ramp(&mut n, 0.0, v * per, time) + ramp(&mut n, v * per, v * per, (look - v * time / 2.0) / v));
            ramp(&mut n, v * per, v * per, 2.0);
            let last = width(ramp(&mut n, v * per, v * per, (look - v * time / 2.0) / v) + ramp(&mut n, v * per, 0.0, time) + ramp(&mut n, 0.0, 0.0, 2.0));
            if (first - 0.26).abs() < 0.13 && (last - 1.27).abs() < 0.4 {
                fits.push(n.real);
            }
        }
        println!("{fits:?}");
        assert!(fits.iter().any(|k| (0.03..=0.1).contains(k)), "{fits:?}");
    }

    #[test]
    fn factors_of_the_gcode() {
        let text = "; start = M900 K0.5\n  M900 L1000.0 M1.0\nM900 K0.000\n   M900 K0.015 M0.0998 ; x\n";
        assert_eq!(factors(text), [(4, 0.015)]);
    }
}
