//! Data for the page that shows the simulation to a person (scripts/simulate.py --page).
//!
//! The file has one line of JSON and then one block of binary data for each column, little-endian, in the order of
//! `columns`. Each column has one value for each bead of the print, in the order of time. `size` is the number of values
//! for one bead. `UNKNOWN` in a column of results: the simulation has no value for this bead.

use crate::heat::Heat;
use crate::planner::Timing;
use crate::pressure::{Pressure, UNEVEN};
use crate::shape::{beads, height, width, Shape, LIFT};
use crate::{BBox, EmbeddedConfig, Program};
use serde_json::json;

const UNKNOWN: i16 = i16::MIN;
/// The corner of the data is this far below the smallest corner of the print (mm).
const MARGIN: f64 = 1.0;

/// A value as a whole number of `unit`, or `UNKNOWN`.
fn small(value: f64, unit: f64) -> i16 {
    if value.is_finite() { (value / unit).round().clamp(-32767.0, 32767.0) as i16 } else { UNKNOWN }
}

pub fn view(text: &str, prog: &Program, timing: &Timing, heat: &Heat, shape: Option<&Shape>, pressure: Option<&Pressure>) -> Result<Vec<u8>, String> {
    let bbox = BBox::of_print(prog, MARGIN).ok_or("the file has no beads")?;
    let corner = [bbox.x0, bbox.y0, 0.0];
    let count = beads(prog).count();
    let mut columns = Vec::new();
    let mut data: Vec<u8> = Vec::with_capacity(count * 36);
    let mut column = |name: &str, kind: &str, size: usize, unit: f64, bytes: Vec<u8>| {
        columns.push(json!({ "name": name, "type": kind, "size": size, "unit": unit }));
        data.extend(bytes);
    };
    let of = |f: &dyn Fn(usize, usize, &crate::Move) -> Vec<u8>| beads(prog).enumerate().flat_map(|(n, (i, m))| f(n, i, m)).collect::<Vec<u8>>();
    let short = |v: f64, unit: f64| ((v / unit).round().clamp(0.0, 65535.0) as u16).to_le_bytes();
    let results = |v: &[f64], unit: f64| v.iter().flat_map(|v| small(*v, unit).to_le_bytes()).collect::<Vec<u8>>();

    column("time", "f32", 1, 1.0, of(&|_, i, _| (timing.start[i] as f32).to_le_bytes().to_vec()));
    column("line", "u32", 1, 1.0, of(&|_, _, m| m.line.to_le_bytes().to_vec()));
    column("place", "u16", 6, 0.01, of(&|_, _, m| [m.from, m.to].iter().flat_map(|p| (0..3).flat_map(|a| short(p[a] - corner[a], 0.01))).collect()));
    column("size", "u16", 2, 0.01, of(&|_, _, m| [width(m), height(m)].iter().flat_map(|v| short(*v, 0.01)).collect()));
    column("layer", "u16", 1, 1.0, of(&|_, _, m| short(m.layer as f64, 1.0).to_vec()));
    column("kind", "u8", 2, 1.0, of(&|_, _, m| vec![m.role.min(255) as u8, m.tool.clamp(0, 255) as u8]));
    column("speed", "i16", 1, 0.1, of(&|_, i, m| results(&[m.xy_len() / timing.dur[i].max(1e-9)], 0.1)));
    column("temperature", "i16", 1, 0.1, of(&|_, i, _| results(&[heat.bead_c.get(i).map_or(f64::NAN, |t| *t as f64)], 0.1)));
    column("lift", "i16", 2, 0.001, of(&|n, _, _| results(&shape.and_then(|s| s.lifts.get(n)).map_or([f64::NAN; 2], |l| l.map(|v| v as f64)), 0.001)));
    column("wall", "i16", 1, 0.001, of(&|_, i, _| results(&[pressure.and_then(|p| p.shifts.get(i)).map_or(f64::NAN, |s| *s as f64)], 0.001)));

    let head = json!({
        "beads": count, "corner": corner, "box": [bbox.x1 - bbox.x0, bbox.y1 - bbox.y0], "columns": columns, "unknown": UNKNOWN, "roles": prog.roles,
        "colours": EmbeddedConfig::parse(text).strs("filament_colour"),
        "limits": { "temperature": heat.soft_c, "lift": LIFT, "wall": UNEVEN },
        "air_c": heat.chamber_c, "plate_c": heat.plate_c, "total_s": timing.total,
    });
    let mut out = head.to_string().into_bytes();
    out.push(b'\n');
    out.extend(data);
    Ok(out)
}
