//! gopt: re-schedule the multi-colour tail of a Bambu Studio print (prime tower off).
//!
//! The slicer prints layer by layer and changes filament inside every layer that has more than
//! one colour. gopt drops that rule. It cuts the window [first layer .. last layer] into chunks
//! (runs of extrusion between travels) and builds a dependency graph:
//!
//!   a -> b  when a sits in a lower layer than b and is close enough that
//!           - b rests on a (support), or
//!           - printing a after b would put the nozzle tip or cone into b (clearance).
//!
//! Any topological order of that graph is printable. gopt searches for the order with the fewest
//! filament changes: with tool t loaded it prints every chunk of t whose dependencies are met
//! (sweeping up through the layers), then branches on which tool to load next (iterative
//! deepening, exact for the number of changes).
//!
//! Emission reuses the slicer's own text wherever two chunks keep their original neighbour
//! (connector lines copied verbatim); only at seams it writes its own retract / lift / travel /
//! drop / unretract, lifting clear of everything printed so far. Change blocks are reused from the
//! original file. The result should be checked with `gbench OUT --ref IN`.
//!
//! Exit codes: 0 written, 1 no usable schedule, 2 input not supported, 3 nothing to gain. In every
//! case but 0 the caller should keep the slicer's own file.
//!
//! Options: see HELP.

use std::collections::HashMap;
use std::fmt::Write as _;

const FIL_AREA: f64 = std::f64::consts::PI * 1.75 * 1.75 / 4.0;

#[derive(Clone, Copy, PartialEq, Debug)]
enum K { Ext, Wipe, Travel, ZMove, ArcZ, Ret, Unret, Other }

#[derive(Clone, Copy, Default)]
struct P { g: i32, x: Option<f64>, y: Option<f64>, z: Option<f64>, e: Option<f64>, f: Option<f64>, i: Option<f64>, j: Option<f64> }

fn parse(s: &str) -> (K, P) {
    let code = s.split(';').next().unwrap_or("").trim();
    let mut p = P { g: -1, ..Default::default() };
    let mut it = code.split_whitespace();
    let Some(w) = it.next() else { return (K::Other, p) };
    p.g = match w { "G0" => 0, "G1" => 1, "G2" => 2, "G3" => 3, _ => return (K::Other, p) };
    for t in it {
        if t.len() < 2 { continue; }
        let (c, v) = t.split_at(1);
        let Ok(v) = v.parse::<f64>() else { continue };
        match c { "X" => p.x = Some(v), "Y" => p.y = Some(v), "Z" => p.z = Some(v), "E" => p.e = Some(v),
                  "F" => p.f = Some(v), "I" => p.i = Some(v), "J" => p.j = Some(v), _ => {} }
    }
    let xy = p.x.is_some() || p.y.is_some();
    let e = p.e.unwrap_or(0.0);
    let arc = p.g >= 2;
    let k = if xy || (arc && (p.i.is_some() || p.j.is_some()) && p.z.is_none()) {
        if e > 0.0 { K::Ext } else if e < 0.0 { K::Wipe } else { K::Travel }
    } else if arc && p.z.is_some() { K::ArcZ }
    else if p.z.is_some() { K::ZMove }
    else if e < 0.0 { K::Ret } else if e > 0.0 { K::Unret } else { K::Other };
    (k, p)
}

fn tool_line(s: &str) -> Option<usize> {
    let c = s.split(';').next().unwrap_or("").trim();
    let t = c.strip_prefix('T')?;
    let n: usize = t.parse().ok()?;
    (n < 64).then_some(n)
}

/// Modal machine state, tracked through any stream of lines.
#[derive(Clone)]
struct St { x: f64, y: f64, z: f64, f: f64, acc: f64, rel: bool, r: f64, role: String, width: String, lh: String, fans: [Option<f64>; 4] }

impl St {
    fn new() -> St { St { x: 0.0, y: 0.0, z: 0.0, f: 6000.0, acc: 10000.0, rel: false, r: 0.0, role: String::new(), width: String::new(), lh: String::new(), fans: [None; 4] } }
    /// Apply one line; returns the polyline it traces (for extrusion sampling) when it moves in XY.
    fn step(&mut self, s: &str, pts: Option<&mut Vec<(f64, f64)>>) -> K {
        let (k, p) = parse(s);
        let c = s.split(';').next().unwrap_or("").trim();
        if let Some(cm) = s.find(';').map(|i| s[i + 1..].trim()) {
            if let Some(r) = cm.strip_prefix("FEATURE:") { self.role = r.trim().to_string(); }
            if let Some(w) = cm.strip_prefix("LINE_WIDTH:") { self.width = w.trim().to_string(); }
            if let Some(w) = cm.strip_prefix("LAYER_HEIGHT:") { self.lh = w.trim().to_string(); }
        }
        if c == "G91" { self.rel = true; }
        if c == "G90" { self.rel = false; }
        if c.starts_with("M204") {
            if let Some(v) = c.split_whitespace().find_map(|t| t.strip_prefix('S')).and_then(|v| v.parse().ok()) { self.acc = v; }
        }
        if c.starts_with("M106") {
            let mut pi = 1usize; let mut sv = None;
            for t in c.split_whitespace().skip(1) {
                if let Some(v) = t.strip_prefix('P') { pi = v.parse().unwrap_or(1); }
                if let Some(v) = t.strip_prefix('S') { sv = v.parse().ok(); }
            }
            if pi < 4 { self.fans[pi] = sv; }
        }
        if p.g < 0 { return k; }
        if let Some(f) = p.f { self.f = f; }
        let (x0, y0) = (self.x, self.y);
        let nx = p.x.map(|v| if self.rel { self.x + v } else { v }).unwrap_or(self.x);
        let ny = p.y.map(|v| if self.rel { self.y + v } else { v }).unwrap_or(self.y);
        if let Some(z) = p.z { self.z = if self.rel { self.z + z } else { z }; }
        if let Some(pts) = pts {
            if k == K::Ext {
                if p.g >= 2 {
                    let (cx, cy) = (x0 + p.i.unwrap_or(0.0), y0 + p.j.unwrap_or(0.0));
                    let r = ((x0 - cx).powi(2) + (y0 - cy).powi(2)).sqrt();
                    let a0 = (y0 - cy).atan2(x0 - cx);
                    let a1 = (ny - cy).atan2(nx - cx);
                    let mut sw = a1 - a0;
                    let tau = std::f64::consts::TAU;
                    if p.g == 3 { while sw <= 1e-9 { sw += tau; } } else { while sw >= -1e-9 { sw -= tau; } }
                    let n = ((sw.abs() * r / 0.2).ceil() as usize).clamp(1, 2000);
                    for s in 1..=n { let a = a0 + sw * s as f64 / n as f64; pts.push((cx + r * a.cos(), cy + r * a.sin())); }
                } else {
                    let d = ((nx - x0).powi(2) + (ny - y0).powi(2)).sqrt();
                    let n = ((d / 0.2).ceil() as usize).max(1);
                    for s in 1..=n { let t = s as f64 / n as f64; pts.push((x0 + (nx - x0) * t, y0 + (ny - y0) * t)); }
                }
            }
        }
        self.x = nx; self.y = ny;
        let e = p.e.unwrap_or(0.0);
        match k {
            K::Ret | K::Wipe => self.r -= e,
            K::Unret => self.r = (self.r - e).max(0.0),
            K::Ext => self.r = 0.0,
            _ => {}
        }
        k
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum EK { Header, Chunk, Block }

struct Elem {
    kind: EK,
    conn: (usize, usize),
    body: (usize, usize),
    prev: Option<usize>,
    layer: usize,
    tool: usize,
    z: f64,
    st: St,              // modal state at the first extrusion (chunks)
    start: (f64, f64),
    pts: Vec<(f64, f64)>,
    est: f64,            // rough print time of a chunk (s)
    width: f64,          // widest bead of a chunk (mm)
}

/// Height field of what has been printed, on 0.5 mm cells.
struct HMap { cell: f64, base: f64, top: f64, m: HashMap<(i32, i32), f64> }
impl HMap {
    fn key(&self, x: f64, y: f64) -> (i32, i32) { ((x / self.cell).floor() as i32, (y / self.cell).floor() as i32) }
    fn put(&mut self, x: f64, y: f64, z: f64) { if z > self.top { self.top = z; } let k = self.key(x, y); let e = self.m.entry(k).or_insert(z); if z > *e { *e = z; } }
    fn around(&self, x: f64, y: f64, r: f64) -> f64 {
        let (kx, ky) = self.key(x, y); let n = (r / self.cell).ceil() as i32;
        let mut h = self.base;
        for dx in -n..=n { for dy in -n..=n { if let Some(v) = self.m.get(&(kx + dx, ky + dy)) { h = h.max(*v); } } }
        h
    }
    /// Highest material along the middle of a travel, ignoring `skip` mm at each end.
    fn along_mid(&self, a: (f64, f64), b: (f64, f64), r: f64, skip: f64) -> f64 {
        let d = ((b.0 - a.0).powi(2) + (b.1 - a.1).powi(2)).sqrt();
        if d <= 2.0 * skip { return f64::MIN; }
        let n = (((d - 2.0 * skip) / (self.cell * 0.5)).ceil() as usize).max(1);
        (0..=n).map(|s| { let t = (skip + (d - 2.0 * skip) * s as f64 / n as f64) / d; self.around(a.0 + (b.0 - a.0) * t, a.1 + (b.1 - a.1) * t, r) }).fold(f64::MIN, f64::max)
    }
    fn along(&self, a: (f64, f64), b: (f64, f64), r: f64) -> f64 {
        let d = ((b.0 - a.0).powi(2) + (b.1 - a.1).powi(2)).sqrt();
        let n = ((d / self.cell).ceil() as usize).max(1);
        (0..=n).map(|s| { let t = s as f64 / n as f64; self.around(a.0 + (b.0 - a.0) * t, a.1 + (b.1 - a.1) * t, r) }).fold(self.base, f64::max)
    }
}

/// Space between the flat tip and the side of a higher bead (mm). gbench adds 0.2 mm to the nozzle for the errors of map and
/// path (check C1). The rest is for the distance between the points of a path.
const CLEAR: f64 = 0.25;

const HELP: &str = "\
gopt IN.gcode OUT.gcode [options]      reorder a Bambu Studio print so that it needs fewer filament changes

  --first N      first layer of the window (default: first layer with a filament change)
  --tol MM       accepted nozzle penetration into taller neighbours (default 0: none; more is flagged by gbench)
  --tip MM       nozzle tip radius used for clearance (default 0.4)
  --max-rise MM  never print more than MM above the lowest unfinished layer (default 2.0), so the toolhead above the
                 nozzle (4.2 mm on the X1 Carbon) always clears what is already printed
  --smart-hop    skip the z-hop on travels whose path crosses nothing at or above the nozzle
  --keep-order   keep the slicer's order and its filament changes; use it with --smart-hop, from the first layer on
  --dry          only report the schedule, write nothing

Slice with the prime tower off. Exit codes: 0 written, 1 no usable schedule, 2 input not supported, 3 nothing to gain.
In every case but 0 keep the slicer's own file. Check the result with: gbench OUT.gcode --ref IN.gcode";

/// The path points of one layer's chunks in 1 mm cells. A run holds the points of one chunk in one cell.
struct Near { x0: i32, y0: i32, w: i32, h: i32, first: Vec<u32>, runs: Vec<Run>, pts: Vec<(f32, f32)> }
struct Run { chunk: u32, from: u32, to: u32, x0: f32, y0: f32, x1: f32, y1: f32 }

impl Near {
    fn new<'a>(chunks: impl Iterator<Item = (u32, &'a [(f64, f64)])>) -> Near {
        let mut p: Vec<(i32, i32, u32, f32, f32)> = vec![];
        for (c, pts) in chunks { p.extend(pts.iter().map(|&(x, y)| (y.floor() as i32, x.floor() as i32, c, x as f32, y as f32))); }
        p.sort_by_key(|q| (q.0, q.1));   // stable: inside a cell the chunks and their points keep their order
        let (y0, y1) = (p.first().map_or(0, |q| q.0), p.last().map_or(-1, |q| q.0));
        let (x0, x1) = (p.iter().map(|q| q.1).min().unwrap_or(0), p.iter().map(|q| q.1).max().unwrap_or(-1));
        let (w, h) = (x1 - x0 + 1, y1 - y0 + 1);
        let mut first = vec![0u32; (w * h) as usize + 1];
        let mut runs: Vec<Run> = vec![];
        let mut last = None;
        for (i, &(ky, kx, chunk, x, y)) in p.iter().enumerate() {
            if last != Some((ky, kx, chunk)) {
                last = Some((ky, kx, chunk));
                first[((ky - y0) * w + kx - x0) as usize + 1] += 1;
                runs.push(Run { chunk, from: i as u32, to: i as u32, x0: x, y0: y, x1: x, y1: y });
            }
            let r = runs.last_mut().unwrap();
            r.to += 1;
            r.x0 = r.x0.min(x); r.x1 = r.x1.max(x); r.y0 = r.y0.min(y); r.y1 = r.y1.max(y);
        }
        for k in 1..first.len() { first[k] += first[k - 1]; }
        Near { x0, y0, w, h, first, runs, pts: p.iter().map(|q| (q.3, q.4)).collect() }
    }

    fn cell(&self, kx: i32, ky: i32) -> &[Run] {
        let (x, y) = (kx - self.x0, ky - self.y0);
        if x < 0 || y < 0 || x >= self.w || y >= self.h { return &[]; }
        let k = (y * self.w + x) as usize;
        &self.runs[self.first[k] as usize..self.first[k + 1] as usize]
    }
}

struct Args { input: String, output: String, first: Option<usize>, tol: f64, tip: f64, dry: bool, smart_hop: bool, keep_order: bool, max_rise: f64 }

fn args() -> Args {
    let v: Vec<String> = std::env::args().skip(1).collect();
    let mut a = Args { input: String::new(), output: String::new(), first: None, tol: 0.0, tip: 0.4, dry: false, smart_hop: false, keep_order: false, max_rise: 2.0 };
    let mut pos = vec![];
    let mut i = 0;
    while i < v.len() {
        match v[i].as_str() {
            "--first" => { i += 1; a.first = v[i].parse().ok(); }
            "--tol" => { i += 1; a.tol = v[i].parse().unwrap(); }
            "--tip" => { i += 1; a.tip = v[i].parse().unwrap(); }
            "--max-rise" => { i += 1; a.max_rise = v[i].parse().unwrap(); }
            "--dry" => a.dry = true,
            "--smart-hop" => a.smart_hop = true,
            "--keep-order" => a.keep_order = true,
            "-h" | "--help" => { println!("{HELP}"); std::process::exit(0); }
            s => pos.push(s.to_string()),
        }
        i += 1;
    }
    if pos.len() != 2 { eprintln!("{HELP}"); std::process::exit(2); }
    a.input = pos[0].clone(); a.output = pos[1].clone();
    a
}

fn main() {
    let a = args();
    let text = std::fs::read_to_string(&a.input).expect("read input");
    let lines: Vec<&str> = text.split('\n').collect();
    if lines.iter().any(|l| l.starts_with("; FEATURE: Prime tower")) {
        eprintln!("prime tower present: slice with the prime tower off"); std::process::exit(2);
    }
    let reject = |why: &str| -> ! { eprintln!("not supported: {why}"); std::process::exit(2) };
    let cfg_str = |key: &str| -> Option<&str> {
        let pre = format!("; {key} = ");
        lines.iter().rev().find_map(|l| l.strip_prefix(pre.as_str())).map(|v| v.trim())
    };
    let cfg_list = |key: &str| -> Vec<String> {
        cfg_str(key).map(|v| v.split([',', ';']).map(|x| x.trim().to_string()).collect()).unwrap_or_default()
    };
    if cfg_str("print_sequence").is_some_and(|v| v != "by layer") { reject("objects printed one by one"); }
    if cfg_list("filament_map").windows(2).any(|w| w[0] != w[1]) { reject("more than one extruder in use"); }
    // (the end G-code unloads the last filament too: only changes inside the print count)
    let print_end = lines.iter().position(|l| l.starts_with("; close powerlost recovery") || l.starts_with("; MACHINE_END_GCODE_START")).unwrap_or(lines.len());
    if a.keep_order && !a.smart_hop { eprintln!("nothing to gain: --keep-order alone changes nothing"); std::process::exit(3); }
    if !a.keep_order && !lines[..print_end].iter().any(|l| l.starts_with("; filament end gcode")) { eprintln!("nothing to gain: no filament changes"); std::process::exit(3); }
    let layer_starts: Vec<usize> = lines.iter().enumerate().filter(|(_, l)| l.starts_with("; CHANGE_LAYER")).map(|(i, _)| i).collect();
    let nl = layer_starts.len();
    let post = lines.iter().position(|l| l.starts_with("; close powerlost recovery"))
        .or_else(|| lines.iter().position(|l| l.starts_with("; MACHINE_END_GCODE_START"))).expect("no end marker");
    let layer_of = |i: usize| layer_starts.iter().rposition(|&s| s <= i).map(|p| p + 1).unwrap_or(0);
    if nl == 0 { reject("no layer markers (not Bambu Studio G-code?)"); }
    let first = a.first.unwrap_or_else(|| {
        if a.keep_order { return 1; }
        let blk = lines.iter().position(|l| l.starts_with("; filament end gcode")).expect("no filament change in file");
        layer_of(blk)
    });
    let ws = layer_starts[first - 1];
    let cfg_num = |key: &str, dflt: f64| -> f64 {
        let pre = format!("; {key} = ");
        lines.iter().rev().find_map(|l| l.strip_prefix(pre.as_str()))
            .and_then(|v| v.split(|c| c == ',' || c == ';').next()).and_then(|v| v.trim().trim_end_matches('%').parse().ok()).unwrap_or(dflt)
    };
    let lim = verifier::Limits::from_config(&verifier::EmbeddedConfig::parse(&text)).unwrap_or_else(|e| reject(&e));
    let (fast, usual_accel) = (lim.max_speed[0].min(lim.max_speed[1]) * 60.0, 10000.0_f64.min(lim.max_accel[0]).min(lim.max_accel[1]));
    let qmax = cfg_num("filament_max_volumetric_speed", 2.0);
    let min_lt = cfg_num("slow_down_layer_time", 4.0);

    // ---- replay the prefix for modal state and the active tool
    let mut st = St::new();
    let mut tool = 0usize;
    for l in &lines[..ws] { st.step(l, None); if let Some(t) = tool_line(l) { tool = t; } }
    let tool0 = tool;
    let base_h = if first == 1 { 0.0 } else { st.z };   // before the first layer there is only the plate

    // ---- cut the window into elements
    let mut el: Vec<Elem> = vec![];
    let mut i = ws;
    let mut es = ws;      // start of the next element's connector
    let mut layer = first - 1;
    let mut zl = st.z;
    while i < post {
        let l = lines[i];
        if l.starts_with("; CHANGE_LAYER") {
            layer += 1;
            for x in &lines[i..(i + 4).min(post)] { if let Some(v) = x.strip_prefix("; Z_HEIGHT:") { zl = v.trim().parse().unwrap(); } }
            for x in &lines[es..i] { st.step(x, None); }
            let mut h = i;
            while h < post {
                let (k, _) = parse(lines[h]);
                if k == K::Travel || k == K::Ext || lines[h].starts_with("; filament end gcode") { break; }
                st.step(lines[h], None);
                h += 1;
            }
            let prev = el.len().checked_sub(1);
            el.push(Elem { kind: EK::Header, conn: (es, i), body: (i, h), prev, layer, tool, z: zl, st: st.clone(), start: (st.x, st.y), pts: vec![], est: 0.0, width: 0.0 });
            es = h; i = h; continue;
        }
        if l.starts_with("; filament end gcode") {
            for x in &lines[es..i] { st.step(x, None); }
            let j = (i..post).find(|&j| lines[j].starts_with("; filament start gcode")).expect("unterminated change block");
            let mut t = tool;
            for x in &lines[i..=j] { st.step(x, None); if let Some(n) = tool_line(x) { t = n; } }
            tool = t;
            let prev = el.len().checked_sub(1);
            el.push(Elem { kind: EK::Block, conn: (es, i), body: (i, j + 1), prev, layer, tool, z: zl, st: st.clone(), start: (st.x, st.y), pts: vec![], est: 150.0, width: 0.0 });
            es = j + 1; i = j + 1; continue;
        }
        let (k, _) = parse(l);
        if k == K::Ext {
            for x in &lines[es..i] { st.step(x, None); }
            let s0 = st.clone();
            let start = (st.x, st.y);
            let mut pts = vec![start];
            let mut last = i;
            let mut j = i;
            while j < post {
                let lj = lines[j];
                let (kj, _) = parse(lj);
                if kj == K::Ext { last = j; }
                else if kj != K::Other || lj.starts_with("; CHANGE_LAYER") || lj.starts_with("; filament end gcode") { break; }
                j += 1;
            }
            let mut est = 0.0;
            let mut width = 0.0f64;
            for x in &lines[i..=last] {
                let (x0, y0) = (st.x, st.y);
                let (k, p) = parse(x);
                st.step(x, Some(&mut pts));
                if k == K::Ext {
                    width = width.max(st.width.parse().unwrap_or(0.0));
                    let d = ((st.x - x0).powi(2) + (st.y - y0).powi(2)).sqrt();
                    let vol = p.e.unwrap_or(0.0) * FIL_AREA;
                    est += (d / (st.f / 60.0).max(1.0)).max(vol / qmax);
                }
            }
            let prev = el.len().checked_sub(1);
            el.push(Elem { kind: EK::Chunk, conn: (es, i), body: (i, last + 1), prev, layer, tool, z: st.z, st: s0, start, pts, est, width });
            es = last + 1; i = last + 1; continue;
        }
        i += 1;
    }
    let tail = (es, post);
    let last_layer = layer;
    if last_layer != nl { eprintln!("warning: window ends at layer {last_layer} of {nl}"); }

    let chunks: Vec<usize> = (0..el.len()).filter(|&e| el[e].kind == EK::Chunk).collect();
    let nch = chunks.len();
    let mut cid = vec![usize::MAX; el.len()];
    for (c, &e) in chunks.iter().enumerate() { cid[e] = c; }
    let tools: Vec<usize> = { let mut t: Vec<usize> = chunks.iter().map(|&e| el[e].tool).collect(); t.sort(); t.dedup(); t };
    let orig_changes = el.iter().filter(|e| e.kind == EK::Block).count();
    eprintln!("window: layers {first}..{last_layer}, {nch} chunks, tools {tools:?}, {orig_changes} filament changes in the original");

    // ---- dependency graph
    let mut by_layer: Vec<Vec<u32>> = vec![vec![]; last_layer + 2];
    for (c, &e) in chunks.iter().enumerate() { by_layer[el[e].layer].push(c as u32); }
    let mut near: Vec<Option<Near>> = (0..last_layer + 2).map(|_| None).collect();   // made when needed
    let lz: Vec<f64> = { let mut v = vec![0.0; last_layer + 2]; for e in &el { if e.kind == EK::Header { v[e.layer] = e.z; } } v };
    // From the side of the flat tip to the middle of a bead that is already higher: half of the widest bead, and the space.
    let tip = a.tip.max(cfg_num("nozzle_diameter", 0.0));
    let mut clear = vec![0.0f64; last_layer + 2];
    for &e in &chunks {
        let w = el[e].width;
        clear[el[e].layer] = clear[el[e].layer].max(w / 2.0 + CLEAR);
    }
    let mut preds: Vec<Vec<u32>> = vec![vec![]; nch];
    let mut sup: Vec<Vec<u32>> = vec![vec![]; nch];   // directly underneath (one layer down)
    let mut seen = vec![u32::MAX; nch];
    let mut seen_sup = vec![u32::MAX; nch];
    let mut nedges = 0usize;
    for (b, &eb) in chunks.iter().enumerate() {
        let lb = el[eb].layer;
        for la in first..lb {
            let dz = lz[lb] - lz[la];
            if dz > a.max_rise + 1e-6 { near[la] = None; continue; }   // the max-rise rule already orders these
            let d = if dz > a.tol + 1e-9 { tip + clear[lb] + (dz - a.tol) } else { 0.4 };
            let d2 = (d * d) as f32;
            let below = la + 1 == lb;
            let reach = (if below { d.max(0.4) } else { d } + 0.01) as f32;   // a little more, for rounding
            let grid = near[la].get_or_insert_with(|| Near::new(by_layer[la].iter().map(|&c| (c, &el[chunks[c as usize]].pts[..]))));
            let n = d.ceil() as i32;
            for &(x, y) in &el[eb].pts {
                let (kx, ky) = (x.floor() as i32, y.floor() as i32);
                let (x, y) = (x as f32, y as f32);
                for dx in -n..=n { for dy in -n..=n {
                    for r in grid.cell(kx + dx, ky + dy) {
                        let ca = r.chunk as usize;
                        let mut want = seen[ca] != b as u32;
                        let mut want_sup = below && seen_sup[ca] != b as u32;
                        if !want && !want_sup { continue; }
                        if x < r.x0 - reach || x > r.x1 + reach || y < r.y0 - reach || y > r.y1 + reach { continue; }
                        for &(qx, qy) in &grid.pts[r.from as usize..r.to as usize] {
                            let (ex, ey) = (qx - x, qy - y);
                            let r2 = ex * ex + ey * ey;
                            if want_sup && r2 < 0.16 { want_sup = false; seen_sup[ca] = b as u32; sup[b].push(r.chunk); }
                            if want && r2 < d2 { want = false; seen[ca] = b as u32; preds[b].push(r.chunk); nedges += 1; }
                            if !want && !want_sup { break; }
                        }
                    }
                }}
            }
        }
    }
    eprintln!("dependency graph: {nedges} edges");

    // order inside a pass: layer, then original position
    let mut by_tool: HashMap<usize, Vec<usize>> = HashMap::new();
    for c in 0..nch { by_tool.entry(el[chunks[c]].tool).or_default().push(c); }
    for v in by_tool.values_mut() { v.sort_by_key(|&c| (el[chunks[c]].layer, c)); }

    let layer_c: Vec<usize> = chunks.iter().map(|&e| el[e].layer).collect();
    let closure = |t: usize, done: &mut Vec<bool>| -> Vec<usize> {
        let mut out = vec![];
        let mut left = vec![0u32; last_layer + 2];
        for (c, d) in done.iter().enumerate() { if !d { left[layer_c[c]] += 1; } }
        let mut low = first;
        while low <= last_layer && left[low] == 0 { low += 1; }
        if let Some(v) = by_tool.get(&t) {
            for &c in v {
                if done[c] { continue; }
                let l = layer_c[c];
                if lz[l] - lz[low.min(last_layer)] > a.max_rise + 1e-6 { break; }   // v is sorted by layer
                if preds[c].iter().all(|&p| done[p as usize]) {
                    done[c] = true; out.push(c); left[l] -= 1;
                    while low <= last_layer && left[low] == 0 { low += 1; }
                }
            }
        }
        out
    };

    // ---- change blocks: which filament changes the original file can supply
    let blocks: Vec<usize> = (0..el.len()).filter(|&e| el[e].kind == EK::Block).collect();
    let from_tool: HashMap<usize, usize> = { let mut m = HashMap::new(); let mut t = tool0; for &b in &blocks { m.insert(b, t); t = el[b].tool; } m };
    let flush: Vec<f64> = cfg_list("flush_volumes_matrix").iter().filter_map(|v| v.parse().ok()).collect();
    let nf = (flush.len() as f64).sqrt().round() as usize;
    let purge = |from: usize, to: usize| -> f64 { if nf * nf == flush.len() && from < nf && to < nf { flush[from * nf + to] } else { f64::NAN } };
    // temperatures and retraction in a change block belong to both filaments: reuse across pairs only if they match
    let same_filaments = ["nozzle_temperature", "nozzle_temperature_range_high", "nozzle_temperature_range_low", "filament_type", "retraction_length",
                          "filament_max_volumetric_speed", "filament_flush_temp", "filament_flush_volumetric_speed", "long_retractions_when_cut", "filament_long_retractions_when_cut",
                          "retraction_distances_when_cut", "filament_retraction_distances_when_cut"].iter().all(|k| {
        let v = cfg_list(k);
        // per-variant lists repeat each filament, so compare every entry
        v.windows(2).all(|w| w[0] == w[1])
    });
    let block_ok = |b: usize, from: usize, to: usize| -> bool {
        let f0 = from_tool[&b];
        if el[b].tool != to { return false; }
        if f0 == from { return true; }
        same_filaments && purge(f0, to) >= purge(from, to) - 1e-6
    };
    let can_change = |from: usize, to: usize| -> bool { blocks.iter().any(|&b| block_ok(b, from, to)) };

    // ---- search: fewest filament changes (iterative deepening)
    fn dfs(done: &Vec<bool>, cur: usize, left: usize, seq: &mut Vec<usize>, tools: &[usize],
           can_change: &dyn Fn(usize, usize) -> bool, tool_of: &dyn Fn(usize) -> usize, closure: &dyn Fn(usize, &mut Vec<bool>) -> Vec<usize>, nodes: &mut usize, budget: usize) -> bool {
        *nodes += 1;
        let mut rem: Vec<usize> = vec![];
        for (c, d) in done.iter().enumerate() { if !d { let t = tool_of(c); if !rem.contains(&t) { rem.push(t); } } }
        if rem.is_empty() { return true; }
        if rem.len() > left || *nodes > budget { return false; }
        for &t in tools {
            if t == cur || !rem.contains(&t) || !can_change(cur, t) { continue; }
            let mut d2 = done.clone();
            if closure(t, &mut d2).is_empty() { continue; }
            seq.push(t);
            if dfs(&d2, t, left - 1, seq, tools, can_change, tool_of, closure, nodes, budget) { return true; }
            seq.pop();
        }
        false
    }
    let tool_of = |c: usize| el[chunks[c]].tool;
    let mut done0 = vec![a.keep_order; nch];
    let first_pass = if a.keep_order { vec![] } else { closure(tool0, &mut done0) };
    let mut seq = vec![];
    let mut found = a.keep_order;
    let mut nodes = 0;
    let budget = (400_000_000 / nch.max(1)).clamp(500, 200_000);
    for depth in 0..if a.keep_order { 0 } else { 25 } {
        seq.clear();
        if dfs(&done0, tool0, depth, &mut seq, &tools, &can_change, &tool_of, &closure, &mut nodes, budget) { found = true; break; }
        if nodes > budget { break; }
    }
    if !found {
        // too many changes for an exact search: look a few changes ahead, commit the first, repeat
        fn ahead(done: &Vec<bool>, cur: usize, depth: usize, tools: &[usize], can_change: &dyn Fn(usize, usize) -> bool, closure: &dyn Fn(usize, &mut Vec<bool>) -> Vec<usize>) -> (usize, Option<usize>) {
            let n = done.iter().filter(|d| **d).count();
            if depth == 0 || n == done.len() { return (n * 8 + depth, None); }
            let mut best = (n * 8, None);
            for &t in tools {
                if t == cur || !can_change(cur, t) { continue; }
                let mut d2 = done.clone();
                if closure(t, &mut d2).is_empty() { continue; }
                let (v, _) = ahead(&d2, t, depth - 1, tools, can_change, closure);
                if v > best.0 { best = (v, Some(t)); }
            }
            best
        }
        seq.clear();
        let look = if tools.len() <= 2 { 2 } else { 3 };
        let (mut d, mut cur) = (done0.clone(), tool0);
        while d.iter().any(|x| !x) {
            let Some(t) = ahead(&d, cur, look, &tools, &can_change, &closure).1 else { eprintln!("no schedule found"); std::process::exit(1) };
            closure(t, &mut d); seq.push(t); cur = t;
            if seq.len() >= orig_changes { break; }
        }
        eprintln!("exact search too large; using {look}-change lookahead");
    }
    if !a.keep_order && seq.len() >= orig_changes && a.first.is_none() && !a.smart_hop { eprintln!("nothing to gain: {} filament changes either way", orig_changes); std::process::exit(3); }
    if seq.len() > orig_changes || (!found && seq.len() >= orig_changes) { eprintln!("nothing to gain: no schedule with fewer than {orig_changes} filament changes"); std::process::exit(3); }
    eprintln!("schedule: start T{tool0}, then {} changes: {}  (searched {nodes} nodes)", seq.len(),
              seq.iter().map(|t| format!("T{t}")).collect::<Vec<_>>().join(" -> "));
    let mut order: Vec<(usize, Vec<usize>)> = vec![(tool0, first_pass)];
    let mut done = done0.clone();
    for &t in &seq { let v = closure(t, &mut done); order.push((t, v)); }
    if a.keep_order {
        for c in 0..nch {
            let t = tool_of(c);
            if order.last().is_none_or(|o| o.0 != t) { order.push((t, vec![])); }
            order.last_mut().unwrap().1.push(c);
        }
    }
    for (t, v) in &order {
        let mut per = std::collections::BTreeMap::new();
        for &c in v { *per.entry(el[chunks[c]].layer).or_insert(0usize) += 1; }
        eprintln!("  T{t}: {} chunks  {}", v.len(), per.iter().map(|(l, n)| format!("L{l}:{n}")).collect::<Vec<_>>().join(" "));
    }
    if a.dry { return; }

    // ---- emission
    let mut out = String::with_capacity(text.len() + (1 << 16));
    let mut em = St::new();
    let mut hm = HMap { cell: 0.5, base: base_h, top: base_h, m: HashMap::new() };
    for l in &lines[..ws] { em.step(l, None); out.push_str(l); out.push('\n'); }
    let mut last: Option<usize> = None;     // last element emitted
    let mut last_ok = true;                 // its end state matches the original stream
    let mut synth = 0usize;
    let mut resync = 0usize;
    let mut hops_saved = 0usize;
    let mut clock = 0.0f64;
    let mut t_start = vec![f64::NEG_INFINITY; nch];
    let (mut waits, mut wait_total) = (0usize, 0.0f64);
    let mut kept = 0usize;
    let mut active = tool0;
    let mut next_header = first;
    let headers: Vec<usize> = (0..el.len()).filter(|&e| el[e].kind == EK::Header).collect();
    let mut emitted = vec![false; el.len()];
    macro_rules! put { ($s:expr) => {{ let s: &str = $s; em.step(s, None); out.push_str(s); out.push('\n'); }} }

    // lines that originally followed chunk `e`: its wipe and retraction
    let exit_lines = |e: usize| -> Vec<&str> {
        let mut v = vec![];
        let mut wipe = false;
        for &l in &lines[el[e].body.1..] {
            if l.starts_with("; close powerlost recovery") || l.starts_with("; MACHINE_END_GCODE_START") || l.starts_with("; filament end gcode") { break; }
            if l.starts_with("; WIPE_START") { wipe = true; v.push(l); continue; }
            if l.starts_with("; WIPE_END") { wipe = false; v.push(l); continue; }
            let (k, _) = parse(l);
            if wipe { if k == K::Ext || k == K::Travel { break; } v.push(l); continue; }
            match k { K::Ret => v.push(l), K::Other => {}, _ => break }
        }
        v
    };
    // is it safe to replay these connector lines from the current state?
    let conn_safe = |rng: (usize, usize), em: &St, hm: &HMap| -> bool {
        let mut s = em.clone();
        for &l in &lines[rng.0..rng.1] {
            let (x0, y0, z0) = (s.x, s.y, s.z);
            let k = s.step(l, None);
            if k == K::ArcZ && hm.around(x0, y0, 2.5) > z0 + 0.05 { return false; }
            if k == K::Travel && (s.x - x0).abs() + (s.y - y0).abs() > 1e-6 {
                let h = hm.along((x0, y0), (s.x, s.y), 0.9);
                if h > z0.min(s.z) + 0.02 { return false; }
            }
        }
        true
    };

    let emit_exit = |e: Option<usize>, out: &mut String, em: &mut St| {
        if let Some(e) = e { if el[e].kind == EK::Chunk { for l in exit_lines(e) { em.step(l, None); out.push_str(l); out.push('\n'); } } }
    };

    // patch the first helix lift in a list of lines so it clears everything near the nozzle
    // (drop_moves: also drop wipe/travel moves before the lift, which belong to another chunk)
    let patched = |src: &[&str], layer_z: f64, em: &St, hm: &HMap, drop_moves: bool| -> Vec<String> {
        let mut v = vec![];
        let mut done = false;
        for &l in src {
            let (k, p) = parse(l);
            if drop_moves && !done && matches!(k, K::Wipe | K::Travel) { continue; }
            // the block's own clearance lift (height of its layer + 3 mm), raised to what is printed now
            if done && k == K::ZMove && p.z.is_some_and(|z| z > layer_z + 1.0 && z < hm.top + 3.0) {
                v.push(format!("G1 Z{:.3} F{}", hm.top + 3.0, p.f.unwrap_or(1200.0)));
                continue;
            }
            if !done && k == K::ArcZ {
                done = true;
                let local = hm.around(em.x, em.y, 3.0);
                let target = p.z.unwrap().max(em.z + 0.4).max(local + 0.4);
                if local > em.z + 0.01 { v.push(format!("G1 Z{target:.3} F1200 ; gopt: clear taller neighbours first")); }
                let mut s = String::new();
                for t in l.split(';').next().unwrap().split_whitespace() {
                    if t.starts_with('Z') { write!(s, "Z{target:.3} ").unwrap(); } else { write!(s, "{t} ").unwrap(); }
                }
                v.push(s.trim_end().to_string());
                continue;
            }
            v.push(l.to_string());
        }
        v
    };

    let mut seq_all: Vec<usize> = vec![];
    for (_, v) in &order { for &c in v { seq_all.push(chunks[c]); } }

    for &e in &seq_all {
        let y = &el[e];
        // headers up to this layer
        while next_header <= y.layer {
            let h = headers[next_header - first];
            let hh = &el[h];
            if last == hh.prev && last_ok {
                for &l in &lines[hh.conn.0..hh.body.1] { put!(l); }
                kept += 1; last_ok = true;
            } else {
                emit_exit(last, &mut out, &mut em);
                for &l in &lines[hh.body.0..hh.body.1] {
                    let (k, _) = parse(l);
                    let c = l.split(';').next().unwrap().trim();
                    if k != K::Other || c.starts_with("M204") || c.starts_with("G17") { continue; }
                    put!(l);
                }
                last_ok = false;
            }
            emitted[h] = true; last = Some(h); next_header += 1;
        }
        // filament change
        if y.tool != active {
            let mut cand: Vec<usize> = blocks.iter().copied().filter(|&b| block_ok(b, active, y.tool)).collect();
            cand.sort_by(|&p, &q| purge(from_tool[&p], y.tool).partial_cmp(&purge(from_tool[&q], y.tool)).unwrap_or(std::cmp::Ordering::Equal));
            let Some(&b) = cand.iter().find(|&&b| el[b].prev == last && last_ok && !emitted[b]).or(cand.iter().find(|&&b| !emitted[b])).or(cand.first())
                else { eprintln!("no usable change block T{active} -> T{} (purge volume or filament settings differ)", y.tool); std::process::exit(1) };
            let bb = &el[b];
            if bb.prev == last && last_ok {
                for &l in &lines[bb.conn.0..bb.conn.1] { put!(l); }
                let v = patched(&lines[bb.body.0..bb.body.1], bb.z, &em, &hm, false);
                for l in &v { put!(l); }
                kept += 1;
            } else {
                emit_exit(last, &mut out, &mut em);
                let need = 2.0 - em.r;
                if need.abs() > 1e-5 { let s = format!("G1 E{:.5} F1800 ; gopt: retract for filament change", -need); put!(&s); }
                let v = patched(&lines[bb.body.0..bb.body.1], bb.z, &em, &hm, false);
                for l in &v { put!(l); }
                synth += 1;
            }
            em.r = 2.0;
            clock += el[b].est;
            active = y.tool; emitted[b] = true; last = Some(b); last_ok = true;
        }
        // cooling: what lies directly underneath must have had min_lt seconds before this covers it.
        // The slicer's own order has the slicer's own cooling.
        let cy = cid[e];
        let wait = sup[cy].iter().map(|&a| t_start[a as usize] + min_lt - (clock + 0.3)).fold(0.0, f64::max);
        let wait = if wait > 0.05 && !a.keep_order { waits += 1; wait_total += wait; wait } else { 0.0 };
        // the chunk itself
        if wait == 0.0 && last == y.prev && last_ok && conn_safe(y.conn, &em, &hm) {
            // does a later part of the travel, without a height of its own, need the lift of this part?
            let later = |i: usize, mut at: (f64, f64), z: f64| -> bool {
                for &l in &lines[i + 1..y.conn.1] {
                    let (k, p) = parse(l);
                    if p.z.is_some() { return false; }
                    let to = (p.x.unwrap_or(at.0), p.y.unwrap_or(at.1));
                    if k == K::Travel && hm.along_mid(at, to, 0.5, 0.6) >= z - 0.05 { return true; }
                    at = to;
                }
                false
            };
            let mut drop_to: Option<f64> = None;      // after a lift that is left out: the height of the nozzle
            for i in y.conn.0..y.conn.1 {
                let l = lines[i];
                let (k, p) = parse(l);
                if a.smart_hop && k == K::Travel && p.z.map_or(false, |z| z > em.z + 0.05) && (em.z - y.z).abs() < 1e-6 {
                    let to = (p.x.unwrap_or(em.x), p.y.unwrap_or(em.y));
                    // if a later part needs the lift, the slicer's one move with the lift is faster than a separate one
                    if hm.along_mid((em.x, em.y), to, 0.5, 0.6) < em.z - 0.05 && !later(i, to, em.z) {
                        drop_to = Some(em.z);
                        let s = format!("G1 X{} Y{} F{} ; gopt: no hop needed", to.0, to.1, p.f.unwrap_or(em.f)); put!(&s);
                        hops_saved += 1;
                        continue;
                    }
                }
                if let (Some(z0), K::ZMove) = (drop_to, k) { if p.z.map_or(false, |z| (z - z0).abs() < 1e-6) { drop_to = None; continue; } }
                if p.z.is_some() { drop_to = None; }
                put!(l);
            }
            kept += 1;
        } else {
            emit_exit(last, &mut out, &mut em);
            if em.r < 0.4 - 1e-6 { let s = format!("G1 E{:.5} F1800 ; gopt retract", -(0.4 - em.r)); put!(&s); }
            let path_h = hm.along((em.x, em.y), y.start, 1.0);
            let mut lift = em.z.max(y.z + 0.4).max(path_h + 0.4);
            if a.smart_hop && (em.z - y.z).abs() < 1e-6 && hm.along_mid((em.x, em.y), y.start, 0.5, 0.6) < em.z - 0.05 { lift = em.z; hops_saved += 1; }
            if (em.acc - usual_accel).abs() > 1e-6 { let s = format!("M204 S{usual_accel}"); put!(&s); }
            if wait > 0.0 { lift = lift.max(path_h + 1.0); }
            if lift > em.z + 1e-6 { let s = format!("G1 Z{lift:.3} F1200"); put!(&s); }
            if wait > 0.0 { let s = format!("G4 P{} ; gopt: let the layer below cool", (wait * 1000.0).ceil() as i64); put!(&s); }
            let s = format!("G1 X{:.3} Y{:.3} F{fast}", y.start.0, y.start.1); put!(&s);
            let s = format!("G1 Z{:.3} F1200", y.z); put!(&s);
            if em.r > 1e-6 { let s = format!("G1 E{:.5} F1800", em.r); put!(&s); }
            if !y.st.role.is_empty() { let s = format!("; FEATURE: {}", y.st.role); put!(&s); }
            if !y.st.width.is_empty() { let s = format!("; LINE_WIDTH: {}", y.st.width); put!(&s); }
            if !y.st.lh.is_empty() && y.st.lh != em.lh { let s = format!("; LAYER_HEIGHT: {}", y.st.lh); put!(&s); }
            for (p, v) in y.st.fans.iter().enumerate() {
                if let Some(v) = v { if em.fans[p] != Some(*v) {
                    let s = if p == 1 { format!("M106 S{v}") } else { format!("M106 P{p} S{v}") }; put!(&s);
                } }
            }
            if (em.acc - y.st.acc).abs() > 1e-6 { let s = format!("M204 S{}", y.st.acc); put!(&s); }
            let s = format!("G1 F{}", y.st.f); put!(&s);
            synth += 1;
        }
        // whatever came before, the chunk starts with the settings it had in the original file
        if !y.st.role.is_empty() && em.role != y.st.role { let s = format!("; FEATURE: {}", y.st.role); put!(&s); }
        if !y.st.width.is_empty() && em.width != y.st.width { let s = format!("; LINE_WIDTH: {}", y.st.width); put!(&s); }
        if !y.st.lh.is_empty() && em.lh != y.st.lh { let s = format!("; LAYER_HEIGHT: {}", y.st.lh); put!(&s); }
        for (p, v) in y.st.fans.iter().enumerate() {
            if let Some(v) = v { if em.fans[p] != Some(*v) {
                let s = if p == 1 { format!("M106 S{v}") } else { format!("M106 P{p} S{v}") }; put!(&s);
            } }
        }
        if (em.acc - y.st.acc).abs() > 1e-6 { let s = format!("M204 S{}", y.st.acc); put!(&s); resync += 1; }
        if (em.f - y.st.f).abs() > 1e-6 { let s = format!("G1 F{}", y.st.f); put!(&s); resync += 1; }
        clock += 0.3 + wait;
        t_start[cy] = clock;
        clock += y.est;
        for &l in &lines[y.body.0..y.body.1] { put!(l); }
        for &(x, yy) in &y.pts { hm.put(x, yy, y.z); }
        emitted[e] = true; last = Some(e); last_ok = true;
    }
    while next_header <= last_layer {
        let h = headers[next_header - first];
        emit_exit(last, &mut out, &mut em);
        for &l in &lines[el[h].body.0..el[h].body.1] { if parse(l).0 == K::Other && !l.starts_with("M204") { put!(l); } }
        last = Some(h); last_ok = false; next_header += 1;
    }
    let orig_last = el.len() - 1;
    if last == Some(orig_last) && last_ok {
        for &l in &lines[tail.0..tail.1] { put!(l); }
        for &l in &lines[post..] { out.push_str(l); out.push('\n'); }
    } else {
        emit_exit(last, &mut out, &mut em);
        let v = patched(&lines[post..], em.z, &em, &hm, true);
        for l in &v { out.push_str(l); out.push('\n'); }
    }
    out.pop();
    if a.keep_order && hops_saved == 0 { eprintln!("nothing to gain: each lift is necessary"); std::process::exit(3); }
    std::fs::write(&a.output, out).expect("write output");
    eprintln!("wrote {}: {kept} slicer connectors kept, {synth} written by gopt, {hops_saved} z-hops dropped, {waits} cooling waits ({wait_total:.0} s), {resync} speed/acceleration settings restored", a.output);
}
