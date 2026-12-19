//! Interprets G-code into a flat list of events (moves, waits, tool changes, temperatures).
//! Understands the Bambu dialect: AMS blocks, firmware flag conditionals (M1002/M622/M623),
//! flush markers, arcs with full-circle helix lifts (G2/G3 ... P1), feed overrides (M220 B/R).

use crate::config::Limits;
use crate::parse::{parse_code, parse_params, split_comment, Code, Params};
use serde::Serialize;
use std::collections::HashMap;
use std::f64::consts::PI;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
pub enum Section {
    /// Machine start G-code (heating, homing, calibration, purge line).
    Start,
    /// The print itself.
    Print,
    /// Colour/filament change blocks (AMS cut, unload, load, wipe), excluding flushing.
    ToolChange,
    /// Purging old colour out of the nozzle.
    Flush,
    /// Machine end G-code.
    End,
}

impl Section {
    pub const ALL: [Section; 5] =
        [Section::Start, Section::Print, Section::ToolChange, Section::Flush, Section::End];
    pub fn name(self) -> &'static str {
        match self {
            Section::Start => "start",
            Section::Print => "print",
            Section::ToolChange => "tool_change",
            Section::Flush => "flush",
            Section::End => "end",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum MoveKind {
    /// XY(Z) motion while extruding.
    Extrude,
    /// Motion without extrusion.
    Travel,
    /// Motion while retracting.
    Wipe,
    /// Filament only, backwards.
    Retract,
    /// Filament only, forwards (unretract, prime or flush).
    Unretract,
}

#[derive(Debug, Clone)]
pub struct Move {
    pub line: u32,
    pub from: [f64; 3],
    pub to: [f64; 3],
    /// Filament length (mm), signed, flow override applied.
    pub de: f64,
    /// Part of `de` that is newly melted (not re-priming an earlier retraction).
    pub melt: f64,
    /// Requested feed (mm/s), feed override applied.
    pub feed: f64,
    pub accel: f64,
    pub travel_accel: f64,
    pub jerk: [f64; 4],
    pub kind: MoveKind,
    pub section: Section,
    pub role: u16,
    pub tool: i32,
    pub layer: u32,
    pub layer_height: f64,
    pub width: f64,
    /// Bambu's `; OBJECT_ID:` (-1: none).
    pub object: i32,
}

impl Move {
    pub fn delta(&self) -> [f64; 4] {
        [self.to[0] - self.from[0], self.to[1] - self.from[1], self.to[2] - self.from[2], self.de]
    }
    pub fn xy_len(&self) -> f64 {
        (self.to[0] - self.from[0]).hypot(self.to[1] - self.from[1])
    }
    pub fn xyz_len(&self) -> f64 {
        let d = self.delta();
        (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]).sqrt()
    }
}

#[derive(Debug, Clone)]
pub enum Event {
    Move(Move),
    Dwell { line: u32, secs: f64, section: Section },
    /// Wait for motion to finish (M400): breaks the planner's look-ahead.
    Sync { line: u32 },
    ToolChange { line: u32, from: i32, to: i32, section: Section },
    Temp { line: u32, target: f64, wait: bool, bed: bool, section: Section, tool: i32 },
    /// M106/M107. `fan`: 0 and 1 = part cooling, 2 = auxiliary, 3 = chamber. `speed` is 0 to 1.
    Fan { line: u32, fan: u8, speed: f64, section: Section },
    /// M142 P1: the firmware sets the chamber fan, off below `start` and full from `full` (°C in the chamber).
    ChamberAuto { line: u32, start: f64, full: f64, section: Section },
}

impl Event {
    pub fn section(&self) -> Section {
        match self {
            Event::Move(m) => m.section,
            Event::Dwell { section, .. } => *section,
            Event::ToolChange { section, .. } => *section,
            Event::Temp { section, .. } => *section,
            Event::Fan { section, .. } => *section,
            Event::ChamberAuto { section, .. } => *section,
            Event::Sync { .. } => Section::Print,
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct Program {
    pub events: Vec<Event>,
    pub roles: Vec<String>,
    pub layer_count: u32,
    pub warnings: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct InterpOptions {
    /// Firmware flags tested by `M1002 judge_flag <name>`; unknown flags use `default_flag`.
    pub flags: HashMap<String, i32>,
    pub default_flag: i32,
}

impl Default for InterpOptions {
    fn default() -> Self {
        let mut flags = HashMap::new();
        // Bambu Studio's print dialog defaults on an X1C.
        flags.insert("g29_before_print_flag".to_string(), 1);
        flags.insert("extrude_cali_flag".to_string(), 1);
        flags.insert("timelapse_record_flag".to_string(), 0);
        InterpOptions { flags, default_flag: 0 }
    }
}

struct St {
    pos: [f64; 4],
    abs_xyz: bool,
    abs_e: bool,
    feed: f64,
    feed_pct: f64,
    feed_pct_saved: f64,
    flow_pct: f64,
    accel: f64,
    travel_accel: f64,
    jerk: [f64; 4],
    tool: i32,
    role: u16,
    section: Section,
    section_before_flush: Section,
    layer: u32,
    layer_h: f64,
    width: f64,
    object: i32,
    retracted: f64,
    judged: String,
    cond: Vec<bool>,
}

struct Interp<'a> {
    st: St,
    prog: Program,
    role_ids: HashMap<String, u16>,
    opts: &'a InterpOptions,
}

impl<'a> Interp<'a> {
    fn role_id(&mut self, name: &str) -> u16 {
        if let Some(&id) = self.role_ids.get(name) {
            return id;
        }
        let id = self.prog.roles.len() as u16;
        self.prog.roles.push(name.to_string());
        self.role_ids.insert(name.to_string(), id);
        id
    }

    fn active(&self) -> bool {
        self.st.cond.iter().all(|&b| b)
    }

    fn comment(&mut self, c: &str) {
        let take = |c: &str, keys: &[&str]| -> Option<String> {
            for k in keys {
                if let Some(r) = c.strip_prefix(k) {
                    return Some(r.trim().to_string());
                }
            }
            None
        };
        if let Some(r) = take(c, &["FEATURE:", "TYPE:"]) {
            let id = self.role_id(&r);
            self.st.role = id;
        } else if c.starts_with("CHANGE_LAYER") || c.starts_with("LAYER_CHANGE") {
            self.st.layer += 1;
            self.prog.layer_count = self.prog.layer_count.max(self.st.layer);
        } else if let Some(r) = take(c, &["LAYER_HEIGHT:", "HEIGHT:"]) {
            if let Ok(v) = r.parse::<f64>() {
                self.st.layer_h = v;
            }
        } else if let Some(r) = take(c, &["LINE_WIDTH:", "WIDTH:"]) {
            if let Ok(v) = r.parse::<f64>() {
                self.st.width = v;
            }
        } else if let Some(r) = take(c, &["OBJECT_ID:"]) {
            self.st.object = r.parse().unwrap_or(-1);
        } else if c.starts_with("FLUSH_START") {
            if self.st.section != Section::Flush {
                self.st.section_before_flush = self.st.section;
            }
            self.st.section = Section::Flush;
        } else if c.starts_with("FLUSH_END") {
            if self.st.section == Section::Flush {
                self.st.section = self.st.section_before_flush;
            }
        } else if c.starts_with("filament end gcode") {
            if self.st.section == Section::Print {
                self.st.section = Section::ToolChange;
            }
        } else if c.starts_with("filament start gcode") {
            if self.st.section == Section::ToolChange {
                self.st.section = Section::Print;
            }
        } else if c.starts_with("MACHINE_START_GCODE_END") {
            self.st.section = Section::Print;
        } else if c.starts_with("MACHINE_END_GCODE_START") {
            self.st.section = Section::End;
        }
    }

    fn push_move(&mut self, line: u32, to: [f64; 3], de: f64) {
        let s = &mut self.st;
        let from = [s.pos[0], s.pos[1], s.pos[2]];
        let d = [to[0] - from[0], to[1] - from[1], to[2] - from[2]];
        let xyz = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]).sqrt();
        s.pos[0] = to[0];
        s.pos[1] = to[1];
        s.pos[2] = to[2];
        if xyz < 1e-9 && de.abs() < 1e-9 {
            return;
        }
        let kind = if xyz > 1e-9 {
            if de > 1e-9 {
                MoveKind::Extrude
            } else if de < -1e-9 {
                MoveKind::Wipe
            } else {
                MoveKind::Travel
            }
        } else if de < 0.0 {
            MoveKind::Retract
        } else {
            MoveKind::Unretract
        };
        let melt = if de > 0.0 {
            let re = de.min(s.retracted);
            s.retracted -= re;
            de - re
        } else {
            s.retracted = (s.retracted - de).min(50.0);
            0.0
        };
        let feed = s.feed / 60.0 * s.feed_pct / 100.0;
        self.prog.events.push(Event::Move(Move {
            line,
            from,
            to,
            de,
            melt,
            feed,
            accel: s.accel,
            travel_accel: s.travel_accel,
            jerk: s.jerk,
            kind,
            section: s.section,
            role: s.role,
            tool: s.tool,
            layer: s.layer,
            layer_height: s.layer_h,
            width: s.width,
            object: s.object,
        }));
    }

    fn target(&self, p: &Params) -> [f64; 3] {
        let mut t = [self.st.pos[0], self.st.pos[1], self.st.pos[2]];
        for (k, c) in [b'X', b'Y', b'Z'].iter().enumerate() {
            if let Some(v) = p.get(*c) {
                t[k] = if self.st.abs_xyz { v } else { self.st.pos[k] + v };
            }
        }
        t
    }

    fn take_e(&mut self, p: &Params) -> f64 {
        match p.get(b'E') {
            Some(e) => {
                let de = if self.st.abs_e { e - self.st.pos[3] } else { e };
                self.st.pos[3] += de;
                de * self.st.flow_pct / 100.0
            }
            None => 0.0,
        }
    }

    fn linear(&mut self, line: u32, p: &Params) {
        let t = self.target(p);
        let de = self.take_e(p);
        if let Some(f) = p.get(b'F') {
            self.st.feed = f;
        }
        self.push_move(line, t, de);
    }

    fn arc(&mut self, line: u32, p: &Params, cw: bool) {
        let start = [self.st.pos[0], self.st.pos[1], self.st.pos[2]];
        let end = self.target(p);
        let de = self.take_e(p);
        if let Some(f) = p.get(b'F') {
            self.st.feed = f;
        }
        let i = p.get(b'I').unwrap_or(0.0);
        let j = p.get(b'J').unwrap_or(0.0);
        let r = i.hypot(j);
        if r < 1e-9 {
            self.push_move(line, end, de);
            return;
        }
        let (cx, cy) = (start[0] + i, start[1] + j);
        let a0 = (start[1] - cy).atan2(start[0] - cx);
        let a1 = (end[1] - cy).atan2(end[0] - cx);
        let mut sweep = if cw { a0 - a1 } else { a1 - a0 };
        while sweep <= 1e-7 {
            sweep += 2.0 * PI;
        }
        while sweep > 2.0 * PI + 1e-7 {
            sweep -= 2.0 * PI;
        }
        let turns = p.get(b'P').unwrap_or(1.0).max(1.0);
        sweep += 2.0 * PI * (turns - 1.0);
        let n = ((sweep * r / 1.0).ceil()).max((sweep / (PI / 12.0)).ceil()).max(1.0) as usize;
        for k in 1..=n {
            let f = k as f64 / n as f64;
            let ang = if cw { a0 - sweep * f } else { a0 + sweep * f };
            let mut q = [cx + r * ang.cos(), cy + r * ang.sin(), start[2] + (end[2] - start[2]) * f];
            if k == n {
                q = end;
            }
            self.push_move(line, q, de / n as f64);
        }
    }

    fn command(&mut self, line: u32, code: Code, rest: &str) {
        // Conditionals are evaluated even inside inactive blocks to keep nesting balanced.
        match code {
            Code::M(622, 0) => {
                let p = parse_params(rest);
                let want = p.get(b'J').unwrap_or(1.0) as i32;
                let have = *self.opts.flags.get(&self.st.judged).unwrap_or(&self.opts.default_flag);
                let on = self.active() && have == want;
                self.st.cond.push(on);
                return;
            }
            Code::M(623, 0) => {
                self.st.cond.pop();
                return;
            }
            _ => {}
        }
        if !self.active() {
            return;
        }
        let sec = self.st.section;
        match code {
            Code::G(0, 0) | Code::G(1, 0) | Code::G(380, _) => {
                let p = parse_params(rest);
                self.linear(line, &p);
            }
            Code::G(2, 0) | Code::G(3, 0) => {
                let p = parse_params(rest);
                self.arc(line, &p, code == Code::G(2, 0));
            }
            Code::G(4, 0) => {
                let p = parse_params(rest);
                let secs = p.get(b'S').unwrap_or(0.0) + p.get(b'P').unwrap_or(0.0) / 1000.0;
                if secs > 0.0 {
                    self.prog.events.push(Event::Dwell { line, secs, section: sec });
                }
            }
            Code::G(28, 0) => {
                let p = parse_params(rest);
                let any = p.present(b'X') || p.present(b'Y') || p.present(b'Z');
                let mut t = [self.st.pos[0], self.st.pos[1], self.st.pos[2]];
                for (k, c) in [b'X', b'Y', b'Z'].iter().enumerate() {
                    if !any || p.present(*c) {
                        t[k] = 0.0;
                    }
                }
                self.push_move(line, t, 0.0);
            }
            Code::G(90, 0) => self.st.abs_xyz = true,
            Code::G(91, 0) => self.st.abs_xyz = false,
            Code::G(92, 0) => {
                let p = parse_params(rest);
                for (k, c) in [b'X', b'Y', b'Z', b'E'].iter().enumerate() {
                    if let Some(v) = p.get(*c) {
                        self.st.pos[k] = v;
                    }
                }
            }
            Code::M(82, 0) => self.st.abs_e = true,
            Code::M(83, 0) => self.st.abs_e = false,
            Code::M(104, 0) | Code::M(109, 0) | Code::M(140, 0) | Code::M(190, 0) => {
                let p = parse_params(rest);
                if let Some(t) = p.get(b'S').or(p.get(b'R')) {
                    let (n, bed) = match code {
                        Code::M(n, _) => (n, n == 140 || n == 190),
                        _ => unreachable!(),
                    };
                    self.prog.events.push(Event::Temp {
                        line,
                        target: t,
                        wait: n == 109 || n == 190,
                        bed,
                        section: sec,
                        tool: self.st.tool,
                    });
                }
            }
            Code::M(106, 0) | Code::M(107, 0) => {
                let p = parse_params(rest);
                let speed = if matches!(code, Code::M(107, _)) { 0.0 } else { p.get(b'S').unwrap_or(255.0) / 255.0 };
                let fan = p.get(b'P').unwrap_or(0.0) as u8;
                self.prog.events.push(Event::Fan { line, fan, speed: speed.clamp(0.0, 1.0), section: sec });
            }
            Code::M(142, 0) => {
                let p = parse_params(rest);
                if let (Some(start), Some(full)) = (p.get(b'R'), p.get(b'S')) {
                    self.prog.events.push(Event::ChamberAuto { line, start, full, section: sec });
                }
            }
            Code::M(204, 0) => {
                let p = parse_params(rest);
                if let Some(s) = p.get(b'S') {
                    self.st.accel = s;
                    self.st.travel_accel = s;
                }
                if let Some(v) = p.get(b'P') {
                    self.st.accel = v;
                }
                if let Some(v) = p.get(b'T') {
                    self.st.travel_accel = v;
                }
            }
            Code::M(205, 0) => {
                let p = parse_params(rest);
                for (k, c) in [b'X', b'Y', b'Z', b'E'].iter().enumerate() {
                    if let Some(v) = p.get(*c) {
                        self.st.jerk[k] = v;
                    }
                }
            }
            Code::M(220, 0) => {
                let p = parse_params(rest);
                if let Some(v) = p.get(b'S') {
                    self.st.feed_pct = v;
                } else if p.present(b'B') {
                    self.st.feed_pct_saved = self.st.feed_pct;
                } else if p.present(b'R') {
                    self.st.feed_pct = self.st.feed_pct_saved;
                }
            }
            Code::M(221, 0) => {
                let p = parse_params(rest);
                if let Some(v) = p.get(b'S') {
                    if !(p.present(b'X') || p.present(b'Y') || p.present(b'Z')) {
                        self.st.flow_pct = v;
                    }
                }
            }
            Code::M(400, 0) => {
                let p = parse_params(rest);
                let secs = p.get(b'S').unwrap_or(0.0) + p.get(b'P').unwrap_or(0.0) / 1000.0;
                if secs > 0.0 {
                    self.prog.events.push(Event::Dwell { line, secs, section: sec });
                } else {
                    self.prog.events.push(Event::Sync { line });
                }
            }
            Code::M(1002, 0) => {
                let mut w = rest.split_whitespace();
                if let (Some(a), Some(b)) = (w.next(), w.next()) {
                    if a == "judge_flag" {
                        self.st.judged = b.to_string();
                    }
                } else if let Some(a) = rest.split_whitespace().next() {
                    if a.starts_with("judge_") {
                        self.st.judged = a.to_string();
                    }
                }
            }
            Code::T(n) => {
                if n >= 1000 {
                    return; // Bambu nozzle-space switches, not filament changes
                }
                let to = if n == 255 { -1 } else { n as i32 };
                if to != self.st.tool {
                    self.prog.events.push(Event::ToolChange { line, from: self.st.tool, to, section: sec });
                    self.st.tool = to;
                    self.st.retracted = 0.0;
                }
            }
            _ => {}
        }
    }
}

pub fn interpret(text: &str, lim: &Limits, opts: &InterpOptions) -> Program {
    let mut it = Interp {
        st: St {
            pos: [0.0; 4],
            abs_xyz: true,
            abs_e: true,
            feed: 1500.0,
            feed_pct: 100.0,
            feed_pct_saved: 100.0,
            flow_pct: 100.0,
            accel: 10000.0_f64.min(lim.max_accel_extruding),
            travel_accel: 10000.0_f64.min(lim.max_accel_travel),
            jerk: lim.max_jerk,
            tool: -1,
            role: 0,
            section: Section::Start,
            section_before_flush: Section::Print,
            layer: 0,
            layer_h: 0.2,
            width: 0.0,
            object: -1,
            retracted: 0.0,
            judged: String::new(),
            cond: Vec::new(),
        },
        prog: Program::default(),
        role_ids: HashMap::new(),
        opts,
    };
    it.role_id("Custom");
    let has_markers = text.contains("MACHINE_START_GCODE_END");
    if !has_markers {
        it.st.section = Section::Print;
        it.prog.warnings.push("no machine start/end markers; whole file treated as print".into());
    }
    for (i, raw) in text.lines().enumerate() {
        let line = (i + 1) as u32;
        let (code_part, comment) = split_comment(raw);
        if !comment.is_empty() {
            it.comment(comment);
        }
        let (code, rest) = parse_code(code_part);
        if code != Code::Other {
            it.command(line, code, rest);
        }
    }
    if !it.st.cond.is_empty() {
        it.prog.warnings.push(format!("{} unclosed M622 blocks", it.st.cond.len()));
    }
    it.prog
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(g: &str) -> Program {
        interpret(g, &Limits::x1c_02(), &InterpOptions::default())
    }

    #[test]
    fn relative_e_and_kinds() {
        let p = run("M83\nG1 X10 Y0 E1 F600\nG1 E-0.4 F1800\nG1 X20 F6000\nG1 E0.4\nG1 X30 E1");
        let kinds: Vec<_> = p
            .events
            .iter()
            .filter_map(|e| if let Event::Move(m) = e { Some((m.kind, m.melt)) } else { None })
            .collect();
        assert_eq!(kinds[0].0, MoveKind::Extrude);
        assert_eq!(kinds[1].0, MoveKind::Retract);
        assert_eq!(kinds[2].0, MoveKind::Travel);
        assert_eq!(kinds[3].0, MoveKind::Unretract);
        assert!(kinds[3].1.abs() < 1e-9, "unretract re-primes, melts nothing");
        assert!((kinds[4].1 - 1.0).abs() < 1e-9);
    }

    #[test]
    fn full_circle_helix_lift() {
        let p = run("G1 X10 Y10 Z1 F6000\nG3 Z1.4 I1 J0 P1 F30000");
        let moves: Vec<_> =
            p.events.iter().filter_map(|e| if let Event::Move(m) = e { Some(m.clone()) } else { None }).collect();
        let len: f64 = moves[1..].iter().map(|m| m.xy_len()).sum();
        assert!((len - 2.0 * PI).abs() < 0.05, "circumference {len}");
        let last = moves.last().unwrap();
        assert!((last.to[2] - 1.4).abs() < 1e-9 && (last.to[0] - 10.0).abs() < 1e-9);
    }

    #[test]
    fn conditional_blocks_follow_flags() {
        let g = "M1002 judge_flag g29_before_print_flag\nM622 J1\nG1 X50 F600\nM623\nM622 J0\nG1 X99 F600\nM623";
        let p = run(g);
        let xs: Vec<f64> =
            p.events.iter().filter_map(|e| if let Event::Move(m) = e { Some(m.to[0]) } else { None }).collect();
        assert_eq!(xs, vec![50.0]);
    }
}
