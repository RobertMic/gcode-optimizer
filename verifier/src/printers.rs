//! Printer data (docs/SIMULATOR_SPEC.md, section 20). The files are in `printers/`, one for each type of printer.
//! The first one is the default: it applies if a G-code file does not name its printer.

use crate::planner::Thermal;
use serde::Deserialize;
use std::collections::HashMap;
use std::sync::LazyLock;

macro_rules! files {
    ($($name:literal),*) => { [$(($name, include_str!(concat!("../../printers/", $name, ".json")))),*] };
}
const FILES: [(&str, &str); 1] = files!("x1c");

/// The scripts use more fields of the file than this.
#[derive(Debug, Deserialize)]
pub struct Printer {
    pub name: String,
    pub space: Room,
    pub motion: Motion,
    pub temperatures: Temperatures,
    hotends: Hotends,
    pub filament: Filament,
    pub heating: Thermal,
    pub enclosure: Enclosure,
    start_flags: Flags,
}

/// The free space of the printer (mm).
#[derive(Debug, Deserialize)]
pub struct Room {
    pub size: [f64; 3],
    pub excluded: [f64; 4],
    pub rod_height: f64,
    pub rod_distance: f64,
    pub lid_height: f64,
    pub head_radius: f64,
    pub nozzle_height: f64,
}

/// Largest speed, acceleration and jerk of X, Y, Z and E.
#[derive(Debug, Deserialize)]
pub struct Motion {
    pub speed: [f64; 4],
    pub acceleration: [f64; 4],
    pub extruding: f64,
    pub retracting: f64,
    pub travel: f64,
    pub jerk: [f64; 4],
}

#[derive(Debug, Deserialize)]
pub struct Temperatures {
    pub nozzle: f64,
}

#[derive(Debug, Deserialize)]
struct Hotends {
    list: Vec<Hotend>,
}

#[derive(Debug, Deserialize)]
pub struct Hotend {
    pub diameter: f64,
    pub layer_height: [f64; 2],
    /// Factor of the pressure advance (s) in the start G-code, if the calibration fails.
    pub pressure: f64,
}

#[derive(Debug, Deserialize)]
pub struct Filament {
    pub diameter: f64,
    /// Time (s) to load and to unload it.
    pub load: f64,
    pub unload: f64,
}

/// The air in the closed printer.
#[derive(Debug, Deserialize)]
pub struct Enclosure {
    /// Part of the heat flow of the air that goes to the plate. The other part goes through the walls.
    pub from_plate: f64,
    /// The electronics, the motors and the nozzle make the air warmer (°C).
    pub from_printer: f64,
    /// The chamber fan at full speed, compared with the plate and the walls together.
    pub fan_flow: f64,
    /// Part of the temperature of the air that follows the walls and the frame. The other part follows the plate.
    pub from_walls: f64,
    /// Time for 63% of a change (s): the air, and the walls with the frame.
    pub air_time: f64,
    pub walls_time: f64,
}

#[derive(Debug, Deserialize)]
struct Flags {
    set: HashMap<String, i32>,
}

static PRINTERS: LazyLock<Vec<Printer>> = LazyLock::new(|| {
    FILES.iter().map(|(name, text)| serde_json::from_str(text).unwrap_or_else(|e| panic!("printers/{name}.json: {e}"))).collect()
});

/// The default printer.
pub fn first() -> &'static Printer {
    &PRINTERS[0]
}

/// The printer with this name. We never use the data of one printer for another one.
pub fn find(name: &str) -> Result<&'static Printer, String> {
    PRINTERS.iter().find(|p| p.name == name).ok_or_else(|| {
        let known: Vec<_> = PRINTERS.iter().map(|p| p.name.as_str()).collect();
        format!("no data for the printer \"{name}\"; printers/ has: {}", known.join(", "))
    })
}

impl Printer {
    /// The hot end with the nearest diameter.
    pub fn hotend(&self, diameter: f64) -> &Hotend {
        let away = |h: &Hotend| (h.diameter - diameter).abs();
        self.hotends.list.iter().min_by(|a, b| away(a).total_cmp(&away(b))).expect("a hot end")
    }

    /// What the print dialog of Bambu Studio sets for the start G-code.
    pub fn start_flags(&self) -> HashMap<String, i32> {
        self.start_flags.set.clone()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{EmbeddedConfig, Limits};

    #[test]
    fn each_file_is_complete_and_names_its_sources() {
        let folder = std::fs::read_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/../printers")).unwrap();
        assert_eq!(folder.filter(|f| f.as_ref().unwrap().path().extension().is_some_and(|e| e == "json")).count(), FILES.len());
        assert_eq!(PRINTERS.len(), FILES.len());
        for (name, text) in FILES {
            let v: serde_json::Value = serde_json::from_str(text).unwrap();
            for (part, x) in v.as_object().unwrap().iter().filter(|(_, x)| x.is_object()) {
                assert!(x["source"].as_str().is_some_and(|s| s.len() > 10), "{name}: {part} has no source");
            }
        }
    }

    #[test]
    fn an_unknown_printer_is_an_error() {
        let read = |name: &str| Limits::from_config(&EmbeddedConfig::parse(&format!("; CONFIG_BLOCK_START\n{name}; CONFIG_BLOCK_END\n")));
        assert!(read("; printer_model = Bambu Lab A1\n").unwrap_err().contains("Bambu Lab A1"));
        assert_eq!(read("; printer_model = Bambu Lab X1 Carbon\n").unwrap().printer().name, first().name);
        assert_eq!(read("").unwrap().printer().name, first().name);
    }

    #[test]
    fn settings_cannot_make_a_limit_looser() {
        let read = |s: &str| Limits::from_config(&EmbeddedConfig::parse(&format!("; CONFIG_BLOCK_START\n; nozzle_diameter = 0.4\n{s}; CONFIG_BLOCK_END\n"))).unwrap();
        let usual = read("");
        assert!(usual.differences.is_empty(), "{:?}", usual.differences);
        let loose = read("; machine_max_speed_x = 900\n; machine_max_acceleration_travel = 90000\n; max_layer_height = 0.5\n; min_layer_height = 0.01\n; printable_height = 400\n; extruder_clearance_max_radius = 10\n; nozzle_temperature_range_high = 350\n");
        assert_eq!(loose.max_speed, usual.max_speed);
        assert_eq!((loose.max_accel_travel, loose.max_layer_height, loose.min_layer_height), (usual.max_accel_travel, usual.max_layer_height, usual.min_layer_height));
        assert_eq!((loose.space.size, loose.head_radius, loose.nozzle_temp_high[0]), (usual.space.size, usual.head_radius, 300.0));
        assert_eq!(loose.differences.len(), 7, "{:?}", loose.differences);
        let strict = read("; machine_max_speed_x = 200\n; nozzle_temperature_range_high = 230\n");
        assert_eq!((strict.max_speed[0], strict.nozzle_temp_high[0]), (200.0, 230.0));
        assert_eq!(strict.differences, ["largest speed of X (mm/s): 200 in the settings, 500 in the data of the printer; 200 applies"]);
    }
}
