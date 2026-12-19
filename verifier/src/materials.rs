//! Filament data and humidity (docs/SIMULATOR_SPEC.md, section 8). The files are in `materials/`.
//!
//! Each effect of a material is `on` (we have data or an estimate for it), `like NAME` (it uses the data of another
//! material, with low confidence) or `off` (it changes no score and gives no risk).

use crate::heat::HeatData;
use crate::shape::ShapeData;
use crate::EmbeddedConfig;
use serde::Serialize;
use serde_json::Value;
use std::collections::BTreeMap;

pub const EFFECTS: [&str; 6] = ["moisture", "stringing", "layer_bond", "shrinkage", "sag", "heat"];
/// Relative humidity (%) that nobody measured or gave.
const UNKNOWN_HUMIDITY: f64 = 50.0;
/// The humidity at which the filament is dry: the first value of the studies.
const DRY: f64 = 10.0;

macro_rules! files {
    ($($name:literal),*) => { [$(($name, include_str!(concat!("../../materials/", $name, ".json")))),*] };
}
const FILES: [(&str, &str); 11] = files!(
    "bambu_pla_basic", "bambu_abs", "polylite_pla", "polysonic_pla", "bambu_pla_silk", "pla_marble", "pla_sparkle",
    "pla_cf", "pla_wood", "tpu_95a_hf", "support_for_pla"
);

/// One filament number from 1, or `None` for all, and the value.
pub type PerFilament<T> = Vec<(Option<i32>, T)>;

/// What the command line says about the filaments.
#[derive(Debug, Clone, Default)]
pub struct MaterialOptions {
    pub humidity: PerFilament<f64>,
    pub ams_humidity: PerFilament<f64>,
    /// (effect, state)
    pub effects: PerFilament<(String, String)>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Humidity {
    /// Relative humidity (%).
    pub value: f64,
    /// `option`, `ams` or `assumed`.
    pub source: &'static str,
}

#[derive(Debug, Clone, Serialize)]
pub struct Effect {
    /// `on`, `off` or `like NAME`.
    pub state: String,
    /// Where the data come from, or why the effect is off or like another material.
    pub reason: String,
    #[serde(skip)]
    data: Value,
}

#[derive(Debug, Clone, Serialize)]
pub struct Material {
    /// Filament number, from 1.
    pub filament: i32,
    /// Name in the G-code.
    pub name: String,
    /// File in `materials/`; none if no file fits.
    pub file: Option<String>,
    pub humidity: Humidity,
    pub effects: BTreeMap<String, Effect>,
    pub warnings: Vec<String>,
}

fn plain(s: &str) -> String {
    s.chars().filter(|c| c.is_alphanumeric()).flat_map(|c| c.to_lowercase()).collect()
}

fn read(file: &str) -> Value {
    let text = FILES.iter().find(|f| f.0 == file).expect("a file in the list").1;
    serde_json::from_str(text).expect("a correct material file")
}

/// The file with this name. A longer name that fits is better than a shorter one.
fn find(name: &str) -> Option<&'static str> {
    let name = plain(name);
    let fits = FILES.iter().map(|f| (f.0, plain(read(f.0)["name"].as_str().unwrap_or("")))).filter(|f| name.contains(&f.1));
    fits.max_by_key(|f| f.1.len()).map(|f| f.0)
}

fn effect(state: &str, reason: &str) -> Result<Effect, String> {
    let data = match state.strip_prefix("like ") {
        Some(other) => {
            let file = find(other).filter(|f| plain(read(f)["name"].as_str().unwrap_or("")) == plain(other));
            read(file.ok_or(format!("no material file has the name \"{other}\""))?)
        }
        None => Value::Null,
    };
    Ok(Effect { state: state.into(), reason: reason.into(), data })
}

fn of_file(file: &str) -> BTreeMap<String, Effect> {
    let all = read(file);
    let one = |name: &&str| {
        let v = &all["effects"][*name];
        let reason = v["source"].as_str().or(v["reason"].as_str()).unwrap_or("");
        let mut e = effect(v["state"].as_str().unwrap_or("off"), reason).expect("a correct material file");
        e.data = if e.state == "on" { v.clone() } else { e.data["effects"][*name].clone() };
        (name.to_string(), e)
    };
    EFFECTS.iter().map(one).collect()
}

fn all_like(base: &str, reason: &str) -> BTreeMap<String, Effect> {
    let mut all = of_file(find(base).expect("a base material"));
    for e in all.values_mut().filter(|e| e.state == "on") {
        (e.state, e.reason) = (format!("like {base}"), reason.into());
    }
    all
}

/// The last value for this filament; a value for one filament goes before a value for all.
fn pick<T>(all: &PerFilament<T>, filament: i32) -> Option<&T> {
    let one = all.iter().rev().find(|v| v.0 == Some(filament));
    one.or(all.iter().rev().find(|v| v.0.is_none())).map(|v| &v.1)
}

/// `dry`, `normal`, `wet` or a relative humidity in %.
pub fn humidity(s: &str) -> Result<f64, String> {
    match s {
        "dry" => Ok(10.0),
        "normal" => Ok(50.0),
        "wet" => Ok(90.0),
        _ => s.trim_end_matches('%').parse().ok().filter(|v| (0.0..=100.0).contains(v)).ok_or(format!("bad humidity {s}: use dry, normal, wet or 0 to 100")),
    }
}

/// `[N=]VALUE`
pub fn per_filament(s: &str) -> Result<(Option<i32>, &str), String> {
    match s.split_once('=').and_then(|(n, v)| Some((n.parse::<i32>().ok()?, v))) {
        Some((n, _)) if n < 1 => Err(format!("filament numbers start at 1: {s}")),
        Some((n, v)) => Ok((Some(n), v)),
        None => Ok((None, s)),
    }
}

/// `NAME=on`, `NAME=off` or `NAME=like MATERIAL`
pub fn effect_option(s: &str) -> Result<(String, String), String> {
    let (name, state) = s.split_once('=').ok_or("--effect [N=]NAME=on|off|\"like MATERIAL\"")?;
    if !EFFECTS.contains(&name) {
        return Err(format!("unknown effect {name}: {}", EFFECTS.join(", ")));
    }
    if state != "on" && state != "off" {
        effect(state, "").ok().filter(|_| state.starts_with("like ")).ok_or(format!("bad state \"{state}\": on, off or \"like MATERIAL\""))?;
    }
    Ok((name.into(), state.into()))
}

/// The filaments (tool numbers, from 0) that the print uses.
pub fn materials(config: &EmbeddedConfig, tools: &[i32], options: &MaterialOptions) -> Result<Vec<Material>, String> {
    let list = |key: &str, tool: i32| -> String {
        let all = config.strs(key);
        all.get(tool.max(0) as usize).or(all.first()).map(|s| s.trim().trim_matches('"').to_string()).unwrap_or_default()
    };
    let mut out = Vec::new();
    for &tool in tools {
        let filament = tool + 1;
        let id = list("filament_settings_id", tool);
        let name = id.split(" @").next().unwrap_or("").trim().to_string();
        let kind = list("filament_type", tool);
        let mut warnings = Vec::new();
        let file = find(&name);
        let mut effects = match (file, kind.as_str()) {
            (Some(f), _) => of_file(f),
            (None, "PLA") => all_like("Bambu PLA Basic", "No material file fits; the G-code says PLA."),
            (None, "ABS") => all_like("Bambu ABS", "No material file fits; the G-code says ABS."),
            _ => {
                let off = || Effect { state: "off".into(), reason: "We have no data for this material.".into(), data: Value::Null };
                EFFECTS.iter().map(|n| (n.to_string(), off())).collect()
            }
        };
        if file.is_none() {
            warnings.push(format!("no file in materials/ for \"{name}\" ({kind})"));
        }
        for (_, (effect_name, state)) in options.effects.iter().filter(|e| e.0.is_none_or(|n| n == filament)) {
            let old = &effects[effect_name];
            if state == "on" && old.state == "off" {
                return Err(format!("filament {filament}: there are no data for {effect_name}, so it cannot be on; use \"like MATERIAL\""));
            }
            if state != "on" {
                let mut e = effect(state, "option for this run")?;
                e.data = e.data["effects"][effect_name.as_str()].clone();
                if state != "off" && e.data["state"] != "on" {
                    return Err(format!("\"{state}\" has no data for {effect_name}"));
                }
                effects.insert(effect_name.clone(), e);
            }
        }
        let humidity = match (pick(&options.humidity, filament), pick(&options.ams_humidity, filament)) {
            (Some(&value), _) => Humidity { value, source: "option" },
            (None, Some(&value)) => Humidity { value, source: "ams" },
            _ => Humidity { value: UNKNOWN_HUMIDITY, source: "assumed" },
        };
        if humidity.source == "assumed" && effects["moisture"].state != "off" {
            warnings.push(format!("humidity not known: {UNKNOWN_HUMIDITY}% assumed"));
        }
        out.push(Material { filament, name, file: file.map(|f| format!("{f}.json")), humidity, effects, warnings });
    }
    Ok(out)
}

impl Material {
    /// `on`, or `like` another material.
    pub fn is_on(&self, effect: &str) -> bool {
        self.effects.get(effect).is_some_and(|e| e.state != "off")
    }

    pub fn is_like(&self, effect: &str) -> bool {
        self.effects.get(effect).is_some_and(|e| e.state.starts_with("like "))
    }

    /// Heat data, for the `accurate` mode only.
    pub fn heat(&self) -> Option<HeatData> {
        let data = &self.effects.get("heat").filter(|_| self.is_on("heat"))?.data;
        let get = |key: &str| data[key].as_f64().filter(|v| *v > 0.0);
        Some(HeatData {
            density: get("density")?,
            specific_heat: get("specific_heat")?,
            conductivity: get("conductivity")?,
            glass_temperature: get("glass_temperature")?,
        })
    }

    /// Data for the movement of the plastic, for the `accurate` mode only.
    pub fn shape(&self) -> Option<ShapeData> {
        serde_json::from_value(self.effects.get("shrinkage").filter(|_| self.is_on("shrinkage"))?.data.clone()).ok()
    }

    /// A moisture value at a humidity: on the line between the two measured points, and constant outside them.
    fn moisture(&self, key: &str, humidity: f64) -> Option<f64> {
        let points: Vec<[f64; 2]> = serde_json::from_value(self.effects.get("moisture")?.data[key].clone()).ok()?;
        let (a, b) = (points.first()?, points.last()?);
        let t = ((humidity - a[0]) / (b[0] - a[0]).max(1e-9)).clamp(0.0, 1.0);
        Some(a[1] + t * (b[1] - a[1]))
    }

    fn against_dry(&self, key: &str) -> f64 {
        let dry = self.moisture(key, DRY).filter(|v| *v > 0.0);
        dry.and_then(|d| Some(self.moisture(key, self.humidity.value)? / d)).unwrap_or(1.0)
    }

    /// Strength against dry filament: 1 or less.
    pub fn wet_strength(&self) -> f64 {
        self.against_dry("strength")
    }

    /// Melt flow against dry filament: 1 or more.
    pub fn wet_flow(&self) -> f64 {
        self.against_dry("melt_flow")
    }

    /// Part of the plastic that moisture turns into holes.
    pub fn wet_holes(&self) -> f64 {
        let at = |h: f64| self.moisture("holes", h).unwrap_or(0.0);
        (at(self.humidity.value) - at(DRY)) / 100.0
    }
}
