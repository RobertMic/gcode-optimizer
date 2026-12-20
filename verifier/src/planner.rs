//! Motion-planning time models.
//!
//! `Model::Slicer` reproduces the estimator used by PrusaSlicer / Bambu Studio (Marlin-style
//! classic-jerk junctions, trapezoidal velocity profiles, forward + reverse look-ahead passes,
//! machine-limit clamping). It is the model to use when comparing against the slicer's numbers.
//! `Model::JunctionDeviation` uses Marlin 2 / Klipper style cornering instead, and
//! `Model::Naive` is distance / feed with no acceleration at all.

use crate::config::Limits;
use crate::machine::{Event, Move, MoveKind, Program};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub enum Model {
    Slicer,
    /// Square-corner velocity (mm/s), as Klipper defines it.
    JunctionDeviation { square_corner_velocity: f64 },
    Naive,
}

/// How fast the nozzle and the plate become warm and cold (°C/s), and the room (°C).
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct Thermal {
    pub nozzle_heat: f64,
    pub nozzle_cool: f64,
    pub bed_heat: f64,
    pub bed_cool: f64,
    pub ambient: f64,
}

impl Default for Thermal {
    /// The default printer. Only used for the optional "with heating waits" figure.
    fn default() -> Self {
        crate::printers::first().heating
    }
}

#[derive(Debug, Clone)]
pub struct Timing {
    /// Start time (s) of each event.
    pub start: Vec<f64>,
    /// Duration (s) of each event, excluding thermal waits.
    pub dur: Vec<f64>,
    /// Peak speed reached by each move (mm/s along its path); 0 for non-moves.
    pub peak: Vec<f64>,
    /// Speed at the start and at the end of each move (mm/s), and its acceleration (mm/s²).
    pub entry: Vec<f64>,
    pub exit: Vec<f64>,
    pub accel: Vec<f64>,
    /// Extra heating/cooling wait per event under the thermal model.
    pub thermal: Vec<f64>,
    pub total: f64,
    pub total_thermal: f64,
}

#[derive(Clone, Copy, Default)]
struct Block {
    ev: usize,
    distance: f64,
    accel: f64,
    cruise: f64,
    entry: f64,
    exit: f64,
    max_entry: f64,
    nominal: bool,
}

#[derive(Clone, Copy, Default)]
struct Prev {
    feedrate: f64,
    safe: f64,
    axis_feed: [f64; 4],
    dir: [f64; 3],
    valid: bool,
}

fn max_allowable(accel: f64, target: f64, distance: f64) -> f64 {
    // speed reachable at the start of `distance` that can still slow to `target` at its end
    (target * target + 2.0 * accel * distance).max(0.0).sqrt()
}

fn trapezoid(b: &Block) -> (f64, f64) {
    let (a, d, v0, vc, v1) = (b.accel, b.distance, b.entry, b.cruise, b.exit);
    if a <= 0.0 || vc <= 0.0 {
        return (if vc > 0.0 { d / vc } else { 0.0 }, vc);
    }
    let mut acc_d = ((vc * vc - v0 * v0) / (2.0 * a)).max(0.0);
    let dec_d = ((vc * vc - v1 * v1) / (2.0 * a)).max(0.0);
    let mut cruise_d = d - acc_d - dec_d;
    let mut vpeak = vc;
    if cruise_d < 0.0 {
        acc_d = ((2.0 * a * d - v0 * v0 + v1 * v1) / (4.0 * a)).clamp(0.0, d);
        cruise_d = 0.0;
        vpeak = (v0 * v0 + 2.0 * a * acc_d).sqrt();
    }
    let t = (vpeak - v0).max(0.0) / a + cruise_d / vc + (vpeak - v1).max(0.0) / a;
    (t, vpeak)
}

fn make_block(ev: usize, m: &Move, lim: &Limits, model: &Model, prev: &mut Prev) -> Block {
    let d = m.delta();
    let xyz = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]).sqrt();
    let distance = if xyz > 0.0 { xyz } else { d[3].abs() };
    let inv = 1.0 / distance;
    let mut cruise = m.feed.max(0.001);
    let mut axis_feed = [0.0; 4];
    let mut factor: f64 = 1.0;
    for a in 0..4 {
        axis_feed[a] = cruise * d[a] * inv;
        let af = axis_feed[a].abs();
        if af > 0.0 && lim.max_speed[a] > 0.0 {
            factor = factor.min(lim.max_speed[a] / af);
        }
    }
    cruise *= factor;
    for f in axis_feed.iter_mut() {
        *f *= factor;
    }
    let mut accel = match m.kind {
        MoveKind::Travel => m.travel_accel.min(lim.max_accel_travel),
        MoveKind::Retract | MoveKind::Unretract => lim.max_accel_retracting,
        _ => m.accel.min(lim.max_accel_extruding),
    };
    for a in 0..4 {
        let comp = d[a].abs() * inv;
        if comp > 0.0 && accel * comp > lim.max_accel[a] {
            accel = lim.max_accel[a] / comp;
        }
    }
    let jerk = m.jerk;
    let mut safe = cruise;
    for a in 0..4 {
        if axis_feed[a].abs() > jerk[a] {
            safe = safe.min(jerk[a]);
        }
    }
    let dir = if xyz > 0.0 { [d[0] * inv, d[1] * inv, d[2] * inv] } else { [0.0; 3] };

    let mut vmax_j = safe;
    if prev.valid && prev.feedrate > 1e-4 {
        match model {
            Model::Slicer => {
                let prev_larger = prev.feedrate > cruise;
                let smaller =
                    if prev_larger { cruise / prev.feedrate } else { prev.feedrate / cruise };
                vmax_j = if prev_larger { cruise } else { prev.feedrate };
                let mut v_factor = 1.0;
                let mut limited = false;
                let mut exit_v = [prev.dir[0] * prev.feedrate, prev.dir[1] * prev.feedrate, prev.dir[2] * prev.feedrate];
                if prev_larger {
                    for v in exit_v.iter_mut() {
                        *v *= smaller;
                    }
                }
                let mut jv = [0.0; 3];
                for i in 0..3 {
                    jv[i] = (cruise * dir[i] - exit_v[i]).abs();
                }
                for i in 0..3 {
                    if jv[i] > jerk[i] {
                        v_factor *= jerk[i] / jv[i];
                        for v in jv.iter_mut() {
                            *v *= v_factor;
                        }
                        limited = true;
                    }
                }
                let mut v_exit = prev.axis_feed[3];
                let mut v_entry = axis_feed[3];
                if prev_larger {
                    v_exit *= smaller;
                }
                if limited {
                    v_exit *= v_factor;
                    v_entry *= v_factor;
                }
                let je = if v_exit > v_entry {
                    if v_entry > 0.0 || v_exit < 0.0 { v_exit - v_entry } else { v_exit.max(-v_entry) }
                } else if v_entry < 0.0 || v_exit > 0.0 {
                    v_entry - v_exit
                } else {
                    (-v_exit).max(v_entry)
                };
                if je > jerk[3] {
                    v_factor *= jerk[3] / je;
                    limited = true;
                }
                if limited {
                    vmax_j *= v_factor;
                }
                let thr = vmax_j * 0.99;
                if prev.safe > thr && safe > thr {
                    vmax_j = safe;
                }
            }
            Model::JunctionDeviation { square_corner_velocity } => {
                let scv = *square_corner_velocity;
                let jd = scv * scv * (2f64.sqrt() - 1.0) / accel.max(1.0);
                let cos_t = -(prev.dir[0] * dir[0] + prev.dir[1] * dir[1] + prev.dir[2] * dir[2]);
                let lim_v = prev.feedrate.min(cruise);
                vmax_j = if xyz == 0.0 || (prev.dir == [0.0; 3]) {
                    safe.min(lim_v)
                } else if cos_t > 0.999999 {
                    0.0
                } else if cos_t < -0.999999 {
                    lim_v
                } else {
                    let s = (0.5 * (1.0 - cos_t)).sqrt();
                    (accel * jd * s / (1.0 - s)).sqrt().min(lim_v)
                };
            }
            Model::Naive => {}
        }
    }
    let v_allow = max_allowable(accel, safe, distance);
    let entry = vmax_j.min(v_allow);
    *prev = Prev { feedrate: cruise, safe, axis_feed, dir, valid: true };
    Block { ev, distance, accel, cruise, entry, exit: safe, max_entry: vmax_j, nominal: cruise <= v_allow }
}

fn finish_chain(chain: &mut Vec<Block>, out: &mut Timing) {
    let n = chain.len();
    if n == 0 {
        return;
    }
    // reverse pass
    for i in (0..n.saturating_sub(1)).rev() {
        let next_entry = chain[i + 1].entry;
        let b = &mut chain[i];
        if b.entry != b.max_entry {
            if !b.nominal && b.max_entry > next_entry {
                b.entry = b.max_entry.min(max_allowable(b.accel, next_entry, b.distance));
            } else {
                b.entry = b.max_entry;
            }
        }
    }
    // forward pass
    for i in 1..n {
        let (p_entry, p_acc, p_dist, p_nom) = (chain[i - 1].entry, chain[i - 1].accel, chain[i - 1].distance, chain[i - 1].nominal);
        let b = &mut chain[i];
        if !p_nom && p_entry < b.entry {
            let e = b.entry.min(max_allowable(p_acc, p_entry, p_dist));
            if e < b.entry {
                b.entry = e;
            }
        }
    }
    for i in 0..n {
        let exit = if i + 1 < n { chain[i + 1].entry } else { chain[i].exit };
        chain[i].exit = exit;
        let (t, vp) = trapezoid(&chain[i]);
        let (b, ev) = (&chain[i], chain[i].ev);
        (out.dur[ev], out.peak[ev]) = (t, vp);
        (out.entry[ev], out.exit[ev], out.accel[ev]) = (b.entry.min(vp), b.exit.min(vp), b.accel);
    }
    chain.clear();
}

pub fn plan(prog: &Program, lim: &Limits, model: &Model, thermal: Option<&Thermal>) -> Timing {
    let n = prog.events.len();
    let zero = || vec![0.0; n];
    let mut out = Timing { start: zero(), dur: zero(), peak: zero(), entry: zero(), exit: zero(), accel: zero(), thermal: zero(), total: 0.0, total_thermal: 0.0 };
    let mut chain: Vec<Block> = Vec::with_capacity(4096);
    let mut prev = Prev::default();
    for (i, ev) in prog.events.iter().enumerate() {
        match ev {
            Event::Move(m) => {
                if *model == Model::Naive {
                    let d = m.xyz_len().max(m.de.abs());
                    let mut v = m.feed.max(0.001);
                    let dl = m.delta();
                    for a in 0..4 {
                        let c = dl[a].abs() / d;
                        if c > 0.0 && v * c > lim.max_speed[a] {
                            v = lim.max_speed[a] / c;
                        }
                    }
                    out.dur[i] = d / v;
                    (out.peak[i], out.entry[i], out.exit[i]) = (v, v, v);
                    continue;
                }
                let b = make_block(i, m, lim, model, &mut prev);
                chain.push(b);
                if chain.len() >= 100_000 {
                    finish_chain(&mut chain, &mut out);
                }
            }
            Event::Dwell { secs, .. } => {
                finish_chain(&mut chain, &mut out);
                prev.valid = false;
                out.dur[i] = *secs;
            }
            Event::Sync { .. } => {
                finish_chain(&mut chain, &mut out);
                prev.valid = false;
            }
            Event::ToolChange { from, to, .. } => {
                finish_chain(&mut chain, &mut out);
                prev.valid = false;
                let mut t = 0.0;
                if *from >= 0 {
                    t += lim.unload_time;
                }
                if *to >= 0 {
                    t += lim.load_time;
                }
                out.dur[i] = t;
            }
            Event::Temp { .. } | Event::Fan { .. } | Event::ChamberAuto { .. } => {}
        }
    }
    finish_chain(&mut chain, &mut out);
    for i in 0..n {
        out.start[i] = out.total;
        out.total += out.dur[i];
    }
    if let Some(th) = thermal {
        out.thermal = thermal_waits(prog, &out.dur, th);
    }
    out.total_thermal = out.total + out.thermal.iter().sum::<f64>();
    out
}

/// Simple rate-limited heater model: temperatures move toward their targets at fixed rates
/// while time passes; M109/M190 wait until the target is reached.
fn thermal_waits(prog: &Program, dur: &[f64], th: &Thermal) -> Vec<f64> {
    let mut w = vec![0.0; prog.events.len()];
    let (mut tn, mut tn_target) = (th.ambient, th.ambient);
    let (mut tb, mut tb_target) = (th.ambient, th.ambient);
    let step = |cur: &mut f64, target: f64, up: f64, down: f64, dt: f64| {
        if *cur < target {
            *cur = (*cur + up * dt).min(target);
        } else {
            *cur = (*cur - down * dt).max(target);
        }
    };
    for (i, ev) in prog.events.iter().enumerate() {
        if let Event::Temp { target, wait, bed, .. } = ev {
            if *bed {
                tb_target = *target;
                if *wait {
                    let rate = if tb < tb_target { th.bed_heat } else { th.bed_cool };
                    let t = (tb_target - tb).abs() / rate;
                    w[i] = t;
                    tb = tb_target;
                    step(&mut tn, tn_target, th.nozzle_heat, th.nozzle_cool, t);
                }
            } else {
                tn_target = *target;
                if *wait {
                    let rate = if tn < tn_target { th.nozzle_heat } else { th.nozzle_cool };
                    let t = (tn_target - tn).abs() / rate;
                    w[i] = t;
                    tn = tn_target;
                    step(&mut tb, tb_target, th.bed_heat, th.bed_cool, t);
                }
            }
        }
        let dt = dur[i];
        if dt > 0.0 {
            step(&mut tn, tn_target, th.nozzle_heat, th.nozzle_cool, dt);
            step(&mut tb, tb_target, th.bed_heat, th.bed_cool, dt);
        }
    }
    w
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::machine::{interpret, InterpOptions};

    fn total(g: &str, model: Model) -> f64 {
        let lim = Limits::of(crate::printers::first(), 0.2);
        let p = interpret(g, &lim, &InterpOptions::default());
        plan(&p, &lim, &model, None).total
    }

    #[test]
    fn single_move_trapezoid() {
        // 100 mm at 100 mm/s, accel 1000, jerk 9: entry/exit at 9 mm/s
        let t = total("M204 S1000\nG1 X100 F6000", Model::Slicer);
        let (v0, vc, a) = (9.0_f64, 100.0_f64, 1000.0_f64);
        let da = (vc * vc - v0 * v0) / (2.0 * a);
        let expect = 2.0 * (vc - v0) / a + (100.0 - 2.0 * da) / vc;
        assert!((t - expect).abs() < 1e-6, "{t} vs {expect}");
    }

    #[test]
    fn straight_segments_keep_speed() {
        let split = total("M204 S1000\nG1 X50 F6000\nG1 X100", Model::Slicer);
        let whole = total("M204 S1000\nG1 X100 F6000", Model::Slicer);
        assert!((split - whole).abs() < 1e-6);
    }

    #[test]
    fn naive_is_distance_over_feed() {
        assert!((total("G1 X100 F6000", Model::Naive) - 1.0).abs() < 1e-9);
    }

    #[test]
    fn tool_change_adds_load_unload() {
        let t = total("T0\nT1", Model::Slicer);
        assert!((t - (29.0 + 28.0 + 29.0)).abs() < 1e-9);
    }
}
