//! The checks gbench is trusted with, on small hand-written prints: each must pass the good print and
//! catch the same print with one thing wrong.
use verifier::config::{EmbeddedConfig, Limits};
use verifier::raster::{compare, RasterOptions};
use verifier::report::{analyze, Analysis, AnalyzeOptions};

const HEADER: &str = "; CONFIG_BLOCK_START\n\
; filament_colour = #FFFFFF;#000000\n; filament_diameter = 1.75,1.75\n; filament_max_volumetric_speed = 12,20\n\
; filament_type = PLA;PLA\n; layer_height = 0.2\n; initial_layer_print_height = 0.2\n\
; machine_max_acceleration_x = 20000,20000\n; machine_max_acceleration_y = 20000,20000\n; machine_max_acceleration_extruding = 20000,20000\n\
; machine_max_speed_x = 500,200\n; machine_max_speed_y = 500,200\n; machine_max_speed_z = 20,20\n; machine_max_speed_e = 30,30\n\
; max_layer_height = 0.28\n; min_layer_height = 0.08\n; nozzle_diameter = 0.4\n; nozzle_temperature = 220,220\n\
; nozzle_temperature_range_high = 240,240\n; nozzle_temperature_range_low = 190,190\n; CONFIG_BLOCK_END\n";

/// E for a 0.42 x 0.2 mm bead.
fn e(len: f64) -> f64 {
    len * 0.42 * 0.2 / (std::f64::consts::PI * 1.75 * 1.75 / 4.0)
}

/// Filled 20 mm squares, one per layer, at `f` mm/min; `hop` is the lift between layers.
fn squares(layers: usize, f: f64) -> String {
    let mut g = format!("{HEADER}M83\nM104 S220\nM204 S5000\n");
    for l in 0..layers {
        let z = 0.2 * (l + 1) as f64;
        g += &format!("; CHANGE_LAYER\n; Z_HEIGHT: {z:.1}\n; LAYER_HEIGHT: 0.2\nG1 Z{z:.1} F1200\n; FEATURE: Internal solid infill\n; LINE_WIDTH: 0.42\n");
        for i in 0..48 {
            let y = 100.0 + 0.42 * i as f64;
            g += &format!("G1 X100 Y{y:.2} F18000\nG1 F{f}\nG1 X120 Y{y:.2} E{:.5}\n", e(20.0));
        }
    }
    g
}

fn run(g: &str) -> Analysis {
    let lim = Limits::from_config(&EmbeddedConfig::parse(g)).unwrap();
    let mut o = AnalyzeOptions::default();
    o.raster = Some(RasterOptions::default());
    analyze(g, &lim, &o)
}

fn count(a: &Analysis, kind: &str) -> u64 {
    a.report.violation_counts.get(kind).copied().unwrap_or(0)
}

fn hits(a: &Analysis) -> u64 {
    a.report.raster.as_ref().unwrap().collision_moves
}

#[test]
fn a_plain_print_passes() {
    let a = run(&squares(5, 6000.0));
    assert_eq!(a.report.violation_counts.values().sum::<u64>(), 0, "{:?}", a.report.violation_counts);
    assert_eq!(hits(&a), 0);
}

#[test]
fn plastic_is_accounted_for() {
    let a = run(&squares(5, 6000.0));
    let want = 5.0 * 48.0 * 20.0 * 0.42 * 0.2;
    assert!((a.report.model_volume_mm3 - want).abs() / want < 0.001);
    assert!((a.report.raster.as_ref().unwrap().deposited_mm3 - want).abs() / want < 0.01);
}

#[test]
fn slower_feed_takes_longer() {
    assert!(run(&squares(3, 3000.0)).report.total_s > 1.5 * run(&squares(3, 6000.0)).report.total_s);
}

#[test]
fn too_much_flow_is_caught() {
    // 0.42 x 0.2 mm at 250 mm/s is 21 mm3/s; this filament takes 12
    assert!(count(&run(&squares(2, 15000.0)), "flow_above_cap") > 0);
}

#[test]
fn too_hot_is_caught() {
    let g = squares(2, 6000.0).replace("M104 S220", "M104 S265");
    assert!(run(&g).report.violation_counts.keys().any(|k| k.contains("temp")), "{:?}", run(&g).report.violation_counts);
}

#[test]
fn too_thick_a_layer_is_caught() {
    let g = squares(3, 3000.0).replace("; LAYER_HEIGHT: 0.2\nG1 Z0.6", "; LAYER_HEIGHT: 0.4\nG1 Z0.8").replace("; Z_HEIGHT: 0.6", "; Z_HEIGHT: 0.8");
    assert!(count(&run(&g), "layer_height") + run(&g).report.violation_counts.iter().filter(|(k, _)| k.contains("layer")).map(|(_, v)| v).sum::<u64>() > 0, "{:?}", run(&g).report.violation_counts);
}

#[test]
fn rounding_in_the_file_is_not_too_thick() {
    let at = |h: &str| run(&squares(3, 3000.0).replace("LAYER_HEIGHT: 0.2", &format!("LAYER_HEIGHT: {h}")));
    assert_eq!(count(&at("0.280003"), "layer_height"), 0);
    assert!(count(&at("0.281"), "layer_height") > 0);
    assert_eq!(count(&at("0.079998"), "layer_height"), 0);
    assert!(count(&at("0.079"), "layer_height") > 0);
}

#[test]
fn driving_through_the_print_is_caught() {
    // after five layers (1 mm), go back down and cross the part
    let g = squares(5, 6000.0) + "G1 Z3 F1200\nG1 X90 Y110 F18000\nG1 Z0.4 F1200\nG1 X130 Y110 F18000\n";
    assert!(hits(&run(&g)) > 0);
    let over = squares(5, 6000.0) + "G1 Z3 F1200\nG1 X90 Y110 F18000\nG1 X130 Y110 F18000\n";
    assert_eq!(hits(&run(&over)), 0, "passing above it is fine");
}

#[test]
fn the_toolhead_is_wider_than_the_nozzle() {
    // a 5 mm tower, then printing on the plate 15 mm beside it: the tip is clear, the toolhead is not
    let mut g = squares(25, 6000.0);
    g += "G1 Z8 F1200\nG1 X135 Y110 F18000\nG1 Z0.2 F1200\n; LAYER_HEIGHT: 0.2\n";
    g += &format!("G1 F6000\nG1 X140 Y110 E{:.5}\n", e(5.0));
    assert!(hits(&run(&g)) > 0);
}

#[test]
fn comparing_a_print_with_itself_finds_no_difference() {
    let (a, b) = (run(&squares(3, 6000.0)), run(&squares(3, 9000.0)));
    let eq = compare(a.grid.as_ref().unwrap(), b.grid.as_ref().unwrap());
    assert_eq!((eq.footprint_agreement, eq.top_color_agreement, eq.detail_kept), (1.0, 1.0, 1.0));
    assert!(eq.tools.iter().all(|t| t.misplaced_frac < 1e-6));
}

#[test]
fn a_missing_line_shows_up_as_misplaced_plastic() {
    let g = squares(3, 6000.0);
    let cut = g.rfind("G1 X120").unwrap();
    let (a, b) = (run(&g), run(&g[..cut]));
    let eq = compare(a.grid.as_ref().unwrap(), b.grid.as_ref().unwrap());
    assert!(eq.tools[0].misplaced_frac > 0.001);
}

/// A change from filament 0 (12 mm3/s) to 1 (20) or back, purging `mm` of filament at `q` mm3/s.
fn purge(from: i32, to: i32, mm: f64, q: f64) -> String {
    let f = q / (std::f64::consts::PI * 1.75 * 1.75 / 4.0) * 60.0;
    format!("{HEADER}M83\nM104 S220\nT{from}\n; CHANGE_LAYER\n; FEATURE: Inner wall\nG1 X100 Y100 Z0.2 F1200\nG1 X110 E{:.5} F3000\n; filament end gcode\nT{to}\n; FLUSH_START\nG1 E{mm} F{f:.1}\n; FLUSH_END\n; filament start gcode\n", e(10.0))
}

#[test]
fn old_filament_may_be_purged_at_its_own_speed() {
    assert_eq!(count(&run(&purge(1, 0, 20.0, 20.0)), "flow_above_cap"), 0, "still the old, faster filament");
    assert_eq!(count(&run(&purge(0, 1, 20.0, 20.0)), "flow_above_cap"), 0);
    assert!(count(&run(&purge(1, 0, 20.0, 26.0)), "flow_above_cap") > 0, "too fast for both");
}

#[test]
fn pushing_back_the_cut_filament_is_not_too_fast() {
    // Bambu pulls 18 mm out before the cut and pushes it back, still the old filament, before the purge starts
    let g = purge(1, 0, 23.7, 20.0).replace("T0\n; FLUSH_START", "T0\nG1 E18 F499\n; FLUSH_START");
    assert_eq!(count(&run(&g), "flow_above_cap"), 0, "{:?}", run(&g).report.violations);
}

#[test]
fn new_filament_must_keep_to_its_own_speed() {
    let g = purge(1, 0, 41.0, 20.0);
    let more = g + "; FLUSH_START\nG1 E20 F499\n; FLUSH_END\n";
    assert!(count(&run(&more), "flow_above_cap") > 0, "by now the slower filament is at the tip");
}
