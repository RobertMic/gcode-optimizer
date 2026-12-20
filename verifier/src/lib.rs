//! G-code verifier and benchmark.
//!
//! * Time: a slicer-compatible motion planner (plus junction-deviation and naive variants).
//! * Floor: the physical lower bound for a file — its plastic volume at the hotend's max flow,
//!   plus purges, filament swaps and the fixed start/end sequence.
//! * Limits: flow, speed, acceleration, temperature and layer height against a *reference*
//!   profile, so a candidate file cannot loosen its own limits.
//! * Deposition: a raster of where plastic lands — nozzle collisions with already printed
//!   plastic, re-heating (how soon each spot gets its next layer), and cell-by-cell
//!   equivalence between two files (same part, same colours on top).

pub mod checks;
pub mod config;
pub mod heat;
pub mod machine;
pub mod materials;
pub mod parse;
pub mod planner;
pub mod pressure;
pub mod printers;
pub mod png;
pub mod raster;
pub mod report;
pub mod risks;
pub mod scores;
pub mod shape;
pub mod solid;
pub mod view;

pub use checks::{check, Checks, Outcome, RefFacts};
pub use config::{EmbeddedConfig, Limits};
pub use heat::{estimate, heat, Heat, HeatOptions};
pub use materials::{effect_option, humidity, materials, per_filament, Material, MaterialOptions};
pub use risks::{short_layers, risks, Facts, RiskResult};
pub use machine::{interpret, Event, InterpOptions, Move, MoveKind, Program, Section};
pub use planner::{plan, Model, Thermal, Timing};
pub use raster::{compare, rasterize, BBox, Equivalence, Grid, RasterOptions, RasterStats};
pub use report::{analyze, hms, AnalyzeOptions, Analysis, Report};
pub use scores::{scores, Scores};

/// Limits from a reference file: a `.json` Limits file, or the config block of a G-code file.
pub fn load_limits(path: &std::path::Path) -> std::io::Result<Limits> {
    let text = std::fs::read_to_string(path)?;
    if path.extension().map(|e| e == "json").unwrap_or(false) {
        let mut l: Limits = serde_json::from_str(&text).map_err(std::io::Error::other)?;
        l.keep_to_the_printer().map(|_| l).map_err(std::io::Error::other)
    } else {
        Limits::from_config(&EmbeddedConfig::parse(&text)).map_err(std::io::Error::other)
    }
}
