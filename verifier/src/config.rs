//! Settings embedded in slicer G-code, and the machine/filament limits derived from them.

use crate::printers::{self, Printer};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::f64::consts::PI;

/// `; key = value` lines from the CONFIG block that Bambu Studio / Orca / PrusaSlicer write.
#[derive(Debug, Clone, Default)]
pub struct EmbeddedConfig {
    pub map: HashMap<String, String>,
}

impl EmbeddedConfig {
    pub fn parse(text: &str) -> Self {
        let mut map = HashMap::new();
        let mut inside = false;
        for line in text.lines() {
            let l = line.trim_end();
            if l.starts_with("; CONFIG_BLOCK_START") {
                inside = true;
                continue;
            }
            if l.starts_with("; CONFIG_BLOCK_END") {
                inside = false;
                continue;
            }
            if inside {
                Self::take(l, &mut map);
            }
        }
        if map.is_empty() {
            // PrusaSlicer/Orca style: config comments at the end of the file, no block markers.
            for l in text.lines().rev().take(5000) {
                Self::take(l, &mut map);
            }
        }
        EmbeddedConfig { map }
    }

    fn take(l: &str, map: &mut HashMap<String, String>) {
        if let Some(rest) = l.strip_prefix("; ") {
            if let Some((k, v)) = rest.split_once(" = ") {
                map.insert(k.trim().to_string(), v.trim().to_string());
            }
        }
    }

    /// Both files come from the same slice: each setting is the same.
    pub fn same_as(&self, o: &EmbeddedConfig) -> bool {
        !self.map.is_empty() && self.map == o.map
    }

    pub fn get(&self, k: &str) -> Option<&str> {
        self.map.get(k).map(|s| s.as_str())
    }

    pub fn nums(&self, k: &str) -> Vec<f64> {
        self.get(k)
            .map(|v| {
                v.split([',', ';'])
                    .filter_map(|s| s.trim().trim_end_matches('%').parse::<f64>().ok())
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn num(&self, k: &str) -> Option<f64> {
        self.nums(k).first().copied()
    }

    pub fn strs(&self, k: &str) -> Vec<String> {
        self.get(k)
            .map(|v| v.split([',', ';']).map(|s| s.trim().to_string()).collect())
            .unwrap_or_default()
    }
}

/// The bounds a G-code file must respect. Taken from a *reference* profile (the slicer's own
/// output), never from the candidate file, so an optimizer cannot relax its own limits.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Limits {
    /// Max axis speed X, Y, Z, E (mm/s).
    pub max_speed: [f64; 4],
    /// Max axis acceleration X, Y, Z, E (mm/s²).
    pub max_accel: [f64; 4],
    pub max_accel_extruding: f64,
    pub max_accel_retracting: f64,
    pub max_accel_travel: f64,
    /// Classic jerk X, Y, Z, E (mm/s).
    pub max_jerk: [f64; 4],
    pub filament_diameter: Vec<f64>,
    /// Max volumetric flow per filament (mm³/s): how fast the hotend can melt plastic.
    pub max_volumetric: Vec<f64>,
    pub nozzle_temp_low: Vec<f64>,
    pub nozzle_temp_high: Vec<f64>,
    /// AMS filament load / unload time (s), as the slicer's estimator uses them.
    pub load_time: f64,
    pub unload_time: f64,
    /// Minimum layer time for cooling (s), per filament.
    pub min_layer_time: Vec<f64>,
    pub nozzle_diameter: f64,
    /// How far the nozzle tip sits below the rest of the toolhead, and that toolhead's radius (mm).
    pub nozzle_height: f64,
    pub head_radius: f64,
    pub min_layer_height: f64,
    pub max_layer_height: f64,
    /// Where the toolhead can go and what is above it.
    #[serde(default)]
    pub space: Space,
    /// Display colours per filament, "#RRGGBB".
    pub colors: Vec<String>,
    /// Name of the printer, as in `printers/`.
    #[serde(default = "usual")]
    pub printer: String,
    /// Where the settings and the data of the printer do not agree. The stricter value applies.
    #[serde(skip)]
    pub differences: Vec<String>,
}

fn usual() -> String {
    printers::first().name.clone()
}

/// The printer's free space (mm). The defaults are the values of the default printer.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Space {
    /// Print volume: largest X, Y and Z. The smallest are 0.
    pub size: [f64; 3],
    /// Area where no plastic may be: x0, y0, x1, y1 (the filament cutter and the wiper).
    pub excluded: [f64; 4],
    /// The X rods: their height above the nozzle tip, and their distance from the nozzle in Y.
    pub rod_height: f64,
    pub rod_distance: f64,
    /// Height of the lid above the nozzle tip.
    pub lid_height: f64,
    /// Gap that the slicer leaves on purpose between a support and the model.
    pub support_gap: f64,
}

impl Default for Space {
    fn default() -> Self {
        Space::of(printers::first())
    }
}

impl Space {
    fn of(p: &Printer) -> Space {
        let s = &p.space;
        Space {
            size: s.size,
            excluded: s.excluded,
            rod_height: s.rod_height,
            rod_distance: s.rod_distance,
            lid_height: s.lid_height,
            support_gap: 0.2,
        }
    }

    fn from_config(c: &EmbeddedConfig, d: Space) -> Space {
        let f = |k: &str, d: f64| c.num(k).unwrap_or(d);
        // "0x0,18x0,18x28,0x28": the box around the points
        let points = |k: &str| -> Option<[f64; 4]> {
            let p: Vec<(f64, f64)> = c
                .strs(k)
                .iter()
                .filter_map(|s| s.split_once('x').and_then(|(x, y)| Some((x.trim().parse().ok()?, y.trim().parse().ok()?))))
                .collect();
            if p.len() < 3 {
                return None;
            }
            let lo = |g: fn(&(f64, f64)) -> f64| p.iter().map(g).fold(f64::MAX, f64::min);
            let hi = |g: fn(&(f64, f64)) -> f64| p.iter().map(g).fold(f64::MIN, f64::max);
            Some([lo(|p| p.0), lo(|p| p.1), hi(|p| p.0), hi(|p| p.1)])
        };
        let area = points("printable_area").unwrap_or([0.0, 0.0, d.size[0], d.size[1]]);
        Space {
            size: [area[2], area[3], f("printable_height", d.size[2])],
            excluded: points("bed_exclude_area").unwrap_or(d.excluded),
            rod_height: f("extruder_clearance_height_to_rod", d.rod_height),
            rod_distance: f("extruder_clearance_dist_to_rod", d.rod_distance),
            lid_height: f("extruder_clearance_height_to_lid", d.lid_height),
            support_gap: f("support_top_z_distance", d.support_gap).max(f("support_bottom_z_distance", d.support_gap)),
        }
    }
}

fn stricter(found: &mut Vec<String>, name: &str, value: &mut f64, printer: f64, pick: fn(f64, f64) -> f64) {
    if (*value - printer).abs() > 1e-6 {
        let used = pick(*value, printer);
        found.push(format!("{name}: {value} in the settings, {printer} in the data of the printer; {used} applies"));
        *value = used;
    }
}

impl Limits {
    /// This printer with this nozzle (mm) and Bambu PLA Basic.
    pub fn of(p: &Printer, nozzle: f64) -> Self {
        let (m, [min_layer_height, max_layer_height]) = (&p.motion, p.hotend(nozzle).layer_height);
        Limits {
            max_speed: m.speed,
            max_accel: m.acceleration,
            max_accel_extruding: m.extruding,
            max_accel_retracting: m.retracting,
            max_accel_travel: m.travel,
            max_jerk: m.jerk,
            filament_diameter: vec![p.filament.diameter],
            max_volumetric: vec![2.0],
            nozzle_temp_low: vec![190.0],
            nozzle_temp_high: vec![240.0],
            load_time: p.filament.load,
            unload_time: p.filament.unload,
            min_layer_time: vec![4.0],
            nozzle_diameter: nozzle,
            nozzle_height: p.space.nozzle_height,
            head_radius: p.space.head_radius,
            min_layer_height,
            max_layer_height,
            space: Space::of(p),
            printer: p.name.clone(),
            differences: Vec::new(),
            colors: vec!["#F7F7F5".into(), "#171717".into(), "#D8292F".into(), "#777C80".into()],
        }
    }

    /// The data of its printer. `find` was successful when these limits were made.
    pub fn printer(&self) -> &'static Printer {
        printers::find(&self.printer).expect("a known printer")
    }

    /// The limits in the settings of a G-code file. An error if we have no data for its printer.
    pub fn from_config(c: &EmbeddedConfig) -> Result<Self, String> {
        let p = match c.strs("printer_model").first().map(|s| s.trim().trim_matches('"')) {
            Some(name) if !name.is_empty() => printers::find(name)?,
            _ => printers::first(),
        };
        let mut l = Self::of(p, c.num("nozzle_diameter").unwrap_or(0.2));
        let f = |k: &str, d: f64| c.num(k).unwrap_or(d);
        l.max_speed = [
            f("machine_max_speed_x", l.max_speed[0]),
            f("machine_max_speed_y", l.max_speed[1]),
            f("machine_max_speed_z", l.max_speed[2]),
            f("machine_max_speed_e", l.max_speed[3]),
        ];
        l.max_accel = [
            f("machine_max_acceleration_x", l.max_accel[0]),
            f("machine_max_acceleration_y", l.max_accel[1]),
            f("machine_max_acceleration_z", l.max_accel[2]),
            f("machine_max_acceleration_e", l.max_accel[3]),
        ];
        l.max_accel_extruding = f("machine_max_acceleration_extruding", l.max_accel_extruding);
        l.max_accel_retracting = f("machine_max_acceleration_retracting", l.max_accel_retracting);
        l.max_accel_travel = f("machine_max_acceleration_travel", l.max_accel_travel);
        l.max_jerk = [
            f("machine_max_jerk_x", l.max_jerk[0]),
            f("machine_max_jerk_y", l.max_jerk[1]),
            f("machine_max_jerk_z", l.max_jerk[2]),
            f("machine_max_jerk_e", l.max_jerk[3]),
        ];
        let set = |dst: &mut Vec<f64>, k: &str| {
            let v = c.nums(k);
            if !v.is_empty() {
                *dst = v;
            }
        };
        set(&mut l.filament_diameter, "filament_diameter");
        set(&mut l.max_volumetric, "filament_max_volumetric_speed");
        set(&mut l.nozzle_temp_low, "nozzle_temperature_range_low");
        set(&mut l.nozzle_temp_high, "nozzle_temperature_range_high");
        set(&mut l.min_layer_time, "slow_down_layer_time");
        l.load_time = f("machine_load_filament_time", l.load_time);
        l.unload_time = f("machine_unload_filament_time", l.unload_time);
        l.nozzle_height = f("nozzle_height", l.nozzle_height);
        l.head_radius = f("extruder_clearance_max_radius", l.head_radius);
        l.min_layer_height = f("min_layer_height", l.min_layer_height);
        l.max_layer_height = f("max_layer_height", l.max_layer_height);
        l.space = Space::from_config(c, l.space);
        let cols = c.strs("filament_colour");
        if !cols.is_empty() {
            l.colors = cols;
        }
        l.keep_to_the_printer()?;
        Ok(l)
    }

    /// The settings can make a limit of the printer stricter, never looser. Each difference goes into the report.
    pub fn keep_to_the_printer(&mut self) -> Result<(), String> {
        let d = Self::of(printers::find(&self.printer)?, self.nozzle_diameter);
        let hottest = self.printer().temperatures.nozzle;
        let mut found = Vec::new();
        let mut most = |name: &str, value: &mut f64, printer: f64| stricter(&mut found, name, value, printer, f64::min);
        for (i, axis) in ["X", "Y", "Z", "E"].iter().enumerate() {
            most(&format!("largest speed of {axis} (mm/s)"), &mut self.max_speed[i], d.max_speed[i]);
            most(&format!("largest acceleration of {axis} (mm/s²)"), &mut self.max_accel[i], d.max_accel[i]);
            most(&format!("largest jerk of {axis} (mm/s)"), &mut self.max_jerk[i], d.max_jerk[i]);
        }
        most("largest acceleration with plastic (mm/s²)", &mut self.max_accel_extruding, d.max_accel_extruding);
        most("largest acceleration of a retraction (mm/s²)", &mut self.max_accel_retracting, d.max_accel_retracting);
        most("largest acceleration of a travel (mm/s²)", &mut self.max_accel_travel, d.max_accel_travel);
        for (i, axis) in ["X", "Y", "Z"].iter().enumerate() {
            most(&format!("largest {axis} (mm)"), &mut self.space.size[i], d.space.size[i]);
        }
        most("thickest layer (mm)", &mut self.max_layer_height, d.max_layer_height);
        most("height of the rods (mm)", &mut self.space.rod_height, d.space.rod_height);
        most("height of the lid (mm)", &mut self.space.lid_height, d.space.lid_height);
        most("height of the nozzle (mm)", &mut self.nozzle_height, d.nozzle_height);
        let mut least = |name: &str, value: &mut f64, printer: f64| stricter(&mut found, name, value, printer, f64::max);
        least("thinnest layer (mm)", &mut self.min_layer_height, d.min_layer_height);
        least("distance of the rods (mm)", &mut self.space.rod_distance, d.space.rod_distance);
        least("radius of the toolhead (mm)", &mut self.head_radius, d.head_radius);
        // the range of a filament is its own value: a lower one is no difference
        for (i, t) in self.nozzle_temp_high.iter_mut().enumerate().filter(|(_, t)| **t > hottest) {
            stricter(&mut found, &format!("hottest nozzle for filament {} (°C)", i + 1), t, hottest, f64::min);
        }
        self.differences = found;
        Ok(())
    }

    fn pick(v: &[f64], tool: i32, d: f64) -> f64 {
        if tool >= 0 && (tool as usize) < v.len() {
            v[tool as usize]
        } else {
            v.first().copied().unwrap_or(d)
        }
    }

    pub fn qmax(&self, tool: i32) -> f64 {
        Self::pick(&self.max_volumetric, tool, 2.0)
    }

    pub fn filament_area(&self, tool: i32) -> f64 {
        let d = Self::pick(&self.filament_diameter, tool, 1.75);
        PI * d * d / 4.0
    }

    pub fn temp_range(&self, tool: i32) -> (f64, f64) {
        (Self::pick(&self.nozzle_temp_low, tool, 0.0), Self::pick(&self.nozzle_temp_high, tool, 1e9))
    }

    pub fn min_layer_time(&self, tool: i32) -> f64 {
        Self::pick(&self.min_layer_time, tool, 0.0)
    }

    pub fn color_rgb(&self, tool: i32) -> [u8; 3] {
        let fallback = [[230, 230, 230], [30, 30, 30], [210, 40, 47], [120, 124, 128], [40, 90, 200]];
        let s = if tool >= 0 { self.colors.get(tool as usize) } else { None };
        if let Some(s) = s {
            let h = s.trim_start_matches('#');
            if h.len() >= 6 {
                if let (Ok(r), Ok(g), Ok(b)) = (
                    u8::from_str_radix(&h[0..2], 16),
                    u8::from_str_radix(&h[2..4], 16),
                    u8::from_str_radix(&h[4..6], 16),
                ) {
                    return [r, g, b];
                }
            }
        }
        fallback[(tool.max(0) as usize) % fallback.len()]
    }
}
