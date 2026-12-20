//! gbench: time, lower bound, limit checks and equivalence for G-code files.
//!
//! gbench CANDIDATE.gcode [--ref REF.gcode] [options]
//!
//! The hard checks C1 to C10 always run (docs/SIMULATOR_SPEC.md); C10 needs --ref.
//! Exit code: 0 no check failed, 1 a check failed, 2 the file could not be examined.
//!
//!   --ref FILE        reference print: limits come from it, and the candidate is compared to it
//!   --limits FILE     limits from this G-code config block or Limits .json (default: --ref, else candidate)
//!   --model M         slicer (default) | jd[=SCV] | naive
//!   --flag NAME=V     firmware flag, e.g. g29_before_print_flag=0 (bed levelling off)
//!   --ref-cache FILE  keep the drawn reference here and reuse it (same --ref and --cell)
//!   --save-grid FILE  keep the drawn FILE.gcode here, to use as --ref-cache when it is the --ref (implies --raster)
//!   --raster          deposition analysis: collisions, re-heating (implied by --ref)
//!   --cell MM         raster cell size (default 0.1)
//!   --tip MM          nozzle flat-tip radius for collisions (default 0.4)
//!   --png FILE        top view coloured by filament
//!   --json FILE       write the full report as JSON
//!   --view FILE       with --accurate: write the beads and their results for the page of simulate.py
//!   --brief           one line per file
//!   --rh [N=]VALUE    humidity where filament N was stored: dry, normal, wet or 0 to 100 (%); no N = all filaments
//!   --ams-rh [N=]VALUE  the same, as measured by the AMS; --rh goes before it
//!   --effect [N=]NAME=STATE  moisture, stringing, layer_bond, shrinkage, sag or heat of filament N: on, off, "like MATERIAL"
//!   --m73 OUT         write a copy with M73 progress/remaining-time lines recomputed from this timing
//!
//! The accurate mode calculates the flow of heat between voxels. It can take many minutes:
//!   --estimate        only give the run time of the accurate mode for each voxel size; does not start it
//!   --accurate        the accurate mode: all of the above, and then the heat
//!   --here            permit the accurate mode on this computer (necessary outside CI), with at most 2 cores
//!   --voxel MM        size of a voxel: 0.1 to 0.5 (default 0.2); voxels of half the size take 32 times as long
//!   --chamber C       temperature of the air in the printer (default: calculated from the plate and the chamber fan)
//!   --room C          temperature around the printer (default 23)
//!   --without STEPS   do not calculate these: shrinkage, gravity, force, pressure (with commas between them)
//!   --minutes N       do not start if the estimate is longer, and stop after this time (default 30)
//!   --cores N         threads (default: all in CI, 2 outside)
//!   --speed N         million voxels for each second and core, from the record of real run times

use std::path::PathBuf;
use std::process::ExitCode;
use verifier::*;

struct Args {
    file: PathBuf,
    reference: Option<PathBuf>,
    ref_cache: Option<PathBuf>,
    save_grid: Option<PathBuf>,
    limits: Option<PathBuf>,
    model: Model,
    flags: Vec<(String, i32)>,
    raster: bool,
    cell: f64,
    tip: f64,
    png: Option<PathBuf>,
    json: Option<PathBuf>,
    view: Option<PathBuf>,
    brief: bool,
    m73: Option<PathBuf>,
    materials: MaterialOptions,
    estimate: bool,
    accurate: bool,
    here: bool,
    voxel: f64,
    chamber: Option<f64>,
    room: f64,
    without: Vec<String>,
    minutes: f64,
    cores: Option<usize>,
    speed: f64,
}

fn parse_args() -> Result<Args, String> {
    let mut a = Args {
        file: PathBuf::new(),
        reference: None,
        ref_cache: None,
        save_grid: None,
        limits: None,
        model: Model::Slicer,
        flags: Vec::new(),
        raster: false,
        cell: 0.1,
        tip: 0.4,
        png: None,
        json: None,
        view: None,
        brief: false,
        m73: None,
        materials: MaterialOptions::default(),
        estimate: false,
        accurate: false,
        here: false,
        voxel: 0.2,
        chamber: None,
        room: verifier::heat::ROOM,
        without: Vec::new(),
        minutes: 30.0,
        cores: None,
        speed: verifier::heat::SPEED / 1e6,
    };
    let mut it = std::env::args().skip(1);
    let mut file = None;
    while let Some(s) = it.next() {
        let mut val = |n: &str| it.next().ok_or(format!("{n} needs a value"));
        match s.as_str() {
            "--ref" => a.reference = Some(val("--ref")?.into()),
            "--limits" => a.limits = Some(val("--limits")?.into()),
            "--model" => {
                let v = val("--model")?;
                a.model = match v.split_once('=') {
                    _ if v == "slicer" => Model::Slicer,
                    _ if v == "naive" => Model::Naive,
                    _ if v == "jd" => Model::JunctionDeviation { square_corner_velocity: 5.0 },
                    Some(("jd", x)) => Model::JunctionDeviation {
                        square_corner_velocity: x.parse().map_err(|_| "bad jd value")?,
                    },
                    _ => return Err(format!("unknown model {v}")),
                }
            }
            "--flag" => {
                let v = val("--flag")?;
                let (k, x) = v.split_once('=').ok_or("--flag NAME=0|1")?;
                a.flags.push((k.to_string(), x.parse().map_err(|_| "flag value must be a number")?));
            }
            "--raster" => a.raster = true,
            "--ref-cache" => a.ref_cache = Some(val("--ref-cache")?.into()),
            "--save-grid" => a.save_grid = Some(val("--save-grid")?.into()),
            "--cell" => a.cell = val("--cell")?.parse().map_err(|_| "bad --cell")?,
            "--rh" | "--ams-rh" => {
                let v = val(&s)?;
                let (n, v) = per_filament(&v)?;
                let to = if s == "--rh" { &mut a.materials.humidity } else { &mut a.materials.ams_humidity };
                to.push((n, humidity(v)?));
            }
            "--effect" => {
                let v = val("--effect")?;
                let (n, v) = per_filament(&v)?;
                a.materials.effects.push((n, effect_option(v)?));
            }
            "--tip" => a.tip = val("--tip")?.parse().map_err(|_| "bad --tip")?,
            "--png" => a.png = Some(val("--png")?.into()),
            "--json" => a.json = Some(val("--json")?.into()),
            "--view" => a.view = Some(val("--view")?.into()),
            "--brief" => a.brief = true,
            "--m73" => a.m73 = Some(val("--m73")?.into()),
            "--estimate" => a.estimate = true,
            "--accurate" => a.accurate = true,
            "--here" => a.here = true,
            "--without" => {
                a.without = val(&s)?.split(',').map(|v| v.trim().to_string()).collect();
                let steps = [&verifier::shape::STEPS[..], &[verifier::pressure::STEP]].concat();
                if let Some(bad) = a.without.iter().find(|v| !steps.contains(&v.as_str())) {
                    return Err(format!("--without {bad}: use {}", steps.join(", ")));
                }
            }
            "--voxel" | "--chamber" | "--room" | "--minutes" | "--cores" | "--speed" => {
                let v: f64 = val(&s)?.parse().map_err(|_| format!("{s} needs a number"))?;
                let (low, high) = match s.as_str() {
                    "--voxel" => (0.1, 0.5),
                    "--chamber" => (0.0, 100.0),
                    "--room" => (0.0, 50.0),
                    "--minutes" => (0.01, 360.0),
                    "--cores" => (1.0, 64.0),
                    _ => (1.0, 1e5),
                };
                if !(low..=high).contains(&v) {
                    return Err(format!("{s} must be {low} to {high}"));
                }
                match s.as_str() {
                    "--voxel" => a.voxel = v,
                    "--chamber" => a.chamber = Some(v),
                    "--room" => a.room = v,
                    "--minutes" => a.minutes = v,
                    "--cores" => a.cores = Some(v as usize),
                    _ => a.speed = v,
                }
            }
            "-h" | "--help" => return Err(String::new()),
            _ if s.starts_with("--") => return Err(format!("unknown option {s}")),
            _ => file = Some(PathBuf::from(s)),
        }
    }
    a.file = file.ok_or("no input file")?;
    if a.accurate && !in_ci() && !a.here {
        return Err("the accurate mode runs in CI. To run it on this computer, a person must ask for it: --here".into());
    }
    if a.view.is_some() && !a.accurate {
        return Err("--view needs --accurate".into());
    }
    if a.reference.is_some() || a.save_grid.is_some() {
        a.raster = true;
    }
    Ok(a)
}

/// The most memory that the accurate mode can use (MB; docs/SIMULATOR_SPEC.md, section 4).
const MAX_MEMORY: f64 = 6000.0;

fn in_ci() -> bool {
    std::env::var("CI").is_ok_and(|v| v == "true")
}

/// Outside CI a person uses the computer at the same time: 2 cores at most.
fn cores(a: &Args) -> usize {
    let all = std::thread::available_parallelism().map_or(1, |n| n.get());
    a.cores.unwrap_or(all).min(if in_ci() { all } else { 2.min(all) })
}

fn print_report(name: &str, r: &Report) {
    println!("== {name}");
    println!(
        "time {:>10}   (with heating waits {})   model {:?}",
        hms(r.total_s),
        hms(r.total_with_heating_s),
        r.model
    );
    let s = &r.sections_s;
    println!(
        "  start {}  print {}  filament change {}  flush {}  end {}",
        hms(s["start"]),
        hms(s["print"]),
        hms(s["tool_change"]),
        hms(s["flush"]),
        hms(s["end"])
    );
    let f = &r.floor;
    println!(
        "lower bound {:>10}   efficiency {:.0}%   (extrusion {} for {:.0} mm³, flush {}, swaps {}, start/end {})",
        hms(f.total_s),
        r.efficiency * 100.0,
        hms(f.extrusion_s),
        r.model_volume_mm3,
        hms(f.flush_s),
        hms(f.filament_swap_s),
        hms(f.start_end_s)
    );
    println!(
        "flow: extruding {} at mean {:.2} mm³/s, {:.0}% of it at the cap;  travel {}  retract/wipe {}",
        hms(r.flow.extrusion_time_s),
        r.flow.mean_flow,
        r.flow.at_cap_frac * 100.0,
        hms(r.travel_s),
        hms(r.retract_wipe_s)
    );
    println!(
        "counts: {} layers, {} filament changes, {:.1} m travel, {} retractions",
        r.counts.layers,
        r.counts.filament_changes,
        r.counts.travel_mm / 1000.0,
        r.counts.retractions
    );
    let mut roles: Vec<_> = r.roles.iter().collect();
    roles.sort_by(|a, b| b.1.time_s.partial_cmp(&a.1.time_s).unwrap());
    for (k, v) in roles.iter().take(8) {
        println!("    {:<26} {:>10} {:>9.0} mm³", k, hms(v.time_s), v.volume_mm3);
    }
    if r.violation_counts.is_empty() {
        println!("limits: OK");
    } else {
        println!("limits: {:?}", r.violation_counts);
        for v in r.violations.iter().take(5) {
            println!("    line {}: {} {:.3} (limit {:.3})", v.line, v.kind, v.value, v.limit);
        }
    }
    if let Some(x) = &r.raster {
        println!(
            "deposition: {:.0} mm³ placed;  collisions {} moves (max {:.2} mm deep);  re-heat p1/p5/p50 {:.1}/{:.1}/{:.1} s, {:.2}% under {:.0} s",
            x.deposited_mm3,
            x.collision_moves,
            x.max_interference_mm,
            x.reheat_p1_s,
            x.reheat_p5_s,
            x.reheat_p50_s,
            x.reheat_below_min_frac * 100.0,
            x.min_layer_time_s
        );
        if let Some(w) = &x.worst_collision {
            println!("    worst collision line {} at ({:.2},{:.2},{:.2})", w.line, w.x, w.y, w.z);
        }
    }
    for w in &r.warnings {
        println!("warning: {w}");
    }
}

fn main() -> ExitCode {
    let a = match parse_args() {
        Ok(a) => a,
        Err(e) => {
            if !e.is_empty() {
                eprintln!("error: {e}");
            }
            eprintln!("{}", include_str!("gbench.rs").lines().skip(2).take(32).map(|l| l.trim_start_matches("//!")).collect::<Vec<_>>().join("\n"));
            return ExitCode::from(2);
        }
    };
    let lim_src = a.limits.clone().or(a.reference.clone()).unwrap_or(a.file.clone());
    let lim = match load_limits(&lim_src) {
        Ok(l) => l,
        Err(e) => {
            eprintln!("error reading limits from {}: {e}", lim_src.display());
            return ExitCode::from(2);
        }
    };
    let printer = lim.printer();
    let mut opts = AnalyzeOptions { model: a.model, thermal: printer.heating, interp: InterpOptions::of(printer), ..Default::default() };
    for (k, v) in &a.flags {
        opts.interp.flags.insert(k.clone(), *v);
    }
    if a.raster || a.png.is_some() {
        opts.raster = Some(RasterOptions { cell: a.cell, tip_radius: a.tip, ..Default::default() });
    }
    let read = |p: &PathBuf| std::fs::read_to_string(p).map_err(|e| format!("{}: {e}", p.display()));

    // the reference is only looked at: what it would hit is not checked (nor reported)
    let mut ref_opts = opts.clone();
    if let Some(r) = &mut ref_opts.raster {
        r.collisions = false;
    }
    struct Ref {
        path: PathBuf,
        total_s: f64,
        grid: Option<Grid>,
        bbox: Option<BBox>,
        report: Option<Report>,
        facts: RefFacts,
    }
    let saved = a.ref_cache.as_ref().and_then(|p| Grid::load(p)).filter(|(g, _)| g.cell == a.cell);
    let reference = match (&a.reference, saved) {
        (Some(p), saved) => match read(p) {
            Ok(t) => {
                if saved.is_some() {
                    ref_opts.raster = None;
                }
                let r = analyze(&t, &lim, &ref_opts);
                let facts = RefFacts::new(&t, &r.program, &r.timing, &r.report, &lim);
                if let (Some(c), Some(g)) = (&a.ref_cache, &r.grid) {
                    if let Err(e) = g.save(r.report.total_s, c) {
                        eprintln!("warning: {}: {e}", c.display());
                    }
                }
                let drawn = saved.is_some();
                let (bbox, grid) = match saved {
                    Some((g, _)) => (Some(g.bbox), Some(g)),
                    None => (r.bbox, r.grid),
                };
                Some(Ref { path: p.clone(), total_s: r.report.total_s, grid, bbox, report: (!drawn).then_some(r.report), facts })
            }
            Err(e) => {
                eprintln!("error: {e}");
                return ExitCode::from(2);
            }
        },
        _ => None,
    };
    if let Some(r) = &reference {
        opts.bbox = r.bbox;
    }
    let text = match read(&a.file) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("error: {e}");
            return ExitCode::from(2);
        }
    };
    let cand = analyze(&text, &lim, &opts);
    let (checks, facts, corners) = check(&text, &cand.program, &cand.timing, &cand.report, &lim, a.tip, reference.as_ref().map(|r| &r.facts));
    if let (Some(p), Some(g)) = (&a.save_grid, &cand.grid) {
        if let Err(e) = g.save(cand.report.total_s, p) {
            eprintln!("error: {}: {e}", p.display());
            return ExitCode::from(2);
        }
    }
    if let Some(p) = &a.m73 {
        if let Err(e) = std::fs::write(p, rewrite_m73(&text, &cand)) {
            eprintln!("error: {}: {e}", p.display());
            return ExitCode::from(2);
        }
    }

    let mut out = serde_json::json!({ "file": a.file.display().to_string(), "limits_from": lim_src.display().to_string(), "report": cand.report, "checks": checks });
    if a.brief {
        let r = &cand.report;
        println!(
            "{}\t{}\tbound {}\teff {:.0}%\tchanges {}\tviolations {}\tchecks {}",
            a.file.display(),
            hms(r.total_s),
            hms(r.floor.total_s),
            r.efficiency * 100.0,
            r.counts.filament_changes,
            r.violation_counts.values().sum::<u64>(),
            if checks.result == Outcome::Fail { checks.failed().iter().map(|c| c.check).collect::<Vec<_>>().join(" ") } else { "ok".into() }
        );
    } else {
        if let Some((p, r)) = reference.as_ref().and_then(|r| Some((&r.path, r.report.as_ref()?))) {
            print_report(&format!("reference {}", p.display()), r);
            println!();
        }
        print_report(&format!("{}", a.file.display()), &cand.report);
        print_checks(&checks);
    }
    let mut kept = 1.0;
    if let Some(r) = &reference {
        let dt = cand.report.total_s - r.total_s;
        if let (Some(ga), Some(gb)) = (&r.grid, &cand.grid) {
            let eq = compare(ga, gb);
            kept = eq.model.detail_kept_worst;
            println!(
                "\ncompare: {} {} ({:+.1}%)   footprint {:.2}%  top colour {:.2}%  height differs on {:.2}%",
                if dt <= 0.0 { "saves" } else { "ADDS" },
                hms(dt.abs()),
                100.0 * dt / r.total_s,
                eq.footprint_agreement * 100.0,
                eq.top_color_agreement * 100.0,
                eq.height_differs_frac * 100.0
            );
            for t in &eq.tools {
                println!(
                    "    T{} {:>8.0} -> {:>8.0} mm³   misplaced {:.1}% (1 mm blocks {:.1}%)",
                    t.tool,
                    t.ref_mm3,
                    t.cand_mm3,
                    t.misplaced_frac * 100.0,
                    t.misplaced_1mm_frac * 100.0
                );
            }
            out["compare"] = serde_json::json!({ "reference": a.reference.as_ref().unwrap().display().to_string(), "time_delta_s": dt, "equivalence": eq });
        }
    }
    let config = EmbeddedConfig::parse(&text);
    let materials = match materials(&config, &facts.tools(), &a.materials) {
        Ok(m) => m,
        Err(e) => {
            eprintln!("error: {e}");
            return ExitCode::from(2);
        }
    };
    let nozzle = config.nums("nozzle_diameter").first().copied().unwrap_or(0.4);
    let mut s = opts.raster.is_some().then(|| scores(&cand.program, &lim, nozzle, kept)).flatten();
    let (risks, losses) = risks(&facts, reference.as_ref().map(|r| &r.facts), &materials, s.as_ref(), &lim, &corners);
    if !a.brief {
        print_risks(&materials, &risks);
    }
    if let Some(s) = &mut s {
        s.apply(&losses);
        if !a.brief {
            let (q, t) = (&s.quality, &s.strength);
            println!("\nquality {:.3}: detail {:.2}, lines {:.2}, finish {:.2}, relief {:.2}, holes {:.1}%", q.score, q.detail, q.lines, q.finish, q.relief, q.holes * 100.0);
            println!("strength {:.3}: stiffness {:.2}, layer bond {:.2}, weakest layer {:.2} at {:.2} mm", t.score, t.stiffness, t.bond, t.weakest, t.weakest_z);
        }
        out["scores"] = serde_json::json!(s);
    }
    out["materials"] = serde_json::json!(materials);
    out["risks"] = serde_json::json!(risks);
    if a.estimate || a.accurate {
        match heat_part(&a, &cand, &lim, &materials, &facts, &text, &mut out) {
            Ok((name, value)) => out[name] = value,
            Err(e) => {
                eprintln!("error: {e}");
                return ExitCode::from(2);
            }
        }
    }
    if let (Some(p), Some(g)) = (&a.png, &cand.grid) {
        if let Err(e) = g.write_top_png(&lim, p) {
            eprintln!("png: {e}");
        }
    }
    if let Some(p) = &a.json {
        if let Err(e) = std::fs::write(p, serde_json::to_string_pretty(&out).unwrap()) {
            eprintln!("json: {e}");
        }
    }
    if checks.result == Outcome::Fail { ExitCode::from(1) } else { ExitCode::SUCCESS }
}

/// The estimate, or the accurate mode: name and value for the report.
fn heat_part(a: &Args, cand: &Analysis, lim: &Limits, materials: &[Material], facts: &Facts, text: &str, out: &mut serde_json::Value) -> Result<(&'static str, serde_json::Value), String> {
    let (prog, timing) = (&cand.program, &cand.timing);
    let cores = cores(a);
    let mut sizes = verifier::heat::SIZES.to_vec();
    if a.accurate {
        sizes = vec![a.voxel];
    }
    let list = estimate(prog, timing, lim, materials, &sizes, a.speed * 1e6 * cores as f64)?;
    if !a.accurate {
        println!("\naccurate mode, estimate for {cores} cores (limit {} minutes):", a.minutes);
        for e in &list {
            let word = if e.seconds > a.minutes * 60.0 { "  too long" } else { "" };
            println!("    voxel {} mm: {} s, {:.0} MB{word}", e.voxel_mm, e.seconds.ceil(), e.memory_mb);
        }
        return Ok(("estimate", serde_json::json!({ "cores": cores, "limit_s": a.minutes * 60.0, "sizes": list })));
    }
    if list[0].seconds > a.minutes * 60.0 {
        return Err(format!("voxels of {} mm need about {:.0} minutes, the limit is {} minutes: use larger voxels", a.voxel, list[0].seconds / 60.0, a.minutes));
    }
    if list[0].memory_mb > MAX_MEMORY {
        return Err(format!("voxels of {} mm need about {:.0} MB, the limit is {MAX_MEMORY} MB: use larger voxels", a.voxel, list[0].memory_mb));
    }
    let o = HeatOptions { voxel: a.voxel, cores, chamber: a.chamber, room: a.room, max_seconds: a.minutes * 60.0 };
    let began = std::time::Instant::now();
    let mut plan = Some(verifier::shape::Plan::new(prog, lim)?);
    let h = heat(prog, timing, lim, materials, &short_layers(facts, lim), &o, &mut plan)?;
    let seconds = began.elapsed().as_secs_f64();
    println!("\naccurate mode, voxel {} mm: heat data of filament {}, air {:.0} °C, {:.0} to {:.0} ({})", h.voxel_mm, h.filament, h.chamber_c, h.chamber_range_c[0], h.chamber_range_c[1], h.chamber_source);
    for w in &h.warnings {
        println!("    warning: {w}");
    }
    println!("    below the new bead: mean {:.0} °C, hottest layer {:.0} °C (limit {:.0} °C)", h.below_mean_c, h.below_hottest_c, h.soft_c);
    println!("    bond above {:.0} °C: median {:.1} s, worst tenth {:.1} s, shortest layer {:.1} s at {:.2} mm", h.data.glass_temperature, h.bond.median_s, h.bond.p10_s, h.bond.shortest_s, h.bond.shortest_z);
    if h.count > 0 {
        let r = &h.risks[0];
        println!("R3 soft layer below: {} times; worst {:.0} °C, layers {} to {}, confidence {}, {}", h.count, r.value, r.layer, r.to_layer, r.confidence.word(), if r.in_fast { "also in the fast mode" } else { "not in the fast mode" });
    }
    for l in &h.only_fast {
        println!("R3 of the fast mode, layers {} to {}: the heat calculation does not confirm it", l[0], l[1]);
    }
    // The run time is not in the report: the same print must always give the same report.
    eprintln!("run time {seconds:.2} s, {cores} cores, work {:.0} million voxels", h.work / 1e6);
    let shape = shape_part(a, cand, lim, materials, facts, text, &h, &plan.expect("a plan"), began)?;
    out["shape"] = serde_json::json!(shape);
    out["pressure"] = serde_json::Value::Null;
    let mut pressure = None;
    if !a.without.iter().any(|w| w == verifier::pressure::STEP) {
        let p = verifier::pressure::pressure(text, prog, timing, lim, materials, facts);
        print_pressure(&p);
        out["pressure"] = serde_json::json!(p);
        pressure = Some(p);
    }
    if let Some(path) = &a.view {
        let data = verifier::view::view(text, prog, timing, &h, shape.as_ref(), pressure.as_ref())?;
        std::fs::write(path, data).map_err(|e| format!("{}: {e}", path.display()))?;
    }
    Ok(("heat", serde_json::json!(h)))
}

fn print_pressure(p: &verifier::pressure::Pressure) {
    println!("pressure in the nozzle (low confidence): factor {} s ({}), if it is wrong by {:.0}%:", p.factor_s, p.factor_source, p.error * 100.0);
    println!("    visible walls move out {:.3} mm and in {:.3} mm at most; {:.1}% of their length is uneven", p.most_out_mm, p.most_in_mm, p.uneven * 100.0);
    println!("    {:.2} mm³ leaks in open air between visible walls", p.leak_mm3);
    for kind in ["line_too_wide", "line_too_thin", "leak_in_open_air"] {
        if let Some(r) = p.risks.iter().find(|r| r.kind == kind) {
            println!("{} {}: worst {:.2} {} (limit {:.2}), line {}, layer {}, confidence {}", r.risk, r.kind, r.value, r.unit, r.limit, r.line, r.layer, r.confidence.word());
        }
    }
}

/// The movement of the plastic: shrinkage, gravity and force of the nozzle.
#[allow(clippy::too_many_arguments)]
fn shape_part(
    a: &Args, cand: &Analysis, lim: &Limits, materials: &[Material], facts: &Facts, text: &str, heat: &Heat, plan: &verifier::shape::Plan,
    began: std::time::Instant,
) -> Result<Option<verifier::shape::Shape>, String> {
    use verifier::shape::{shape, Input};
    let Some((m, data)) = materials.iter().find(|m| m.filament == heat.filament).and_then(|m| Some((m, m.shape()?))) else {
        println!("movement of the plastic: not calculated, because shrinkage is off for filament {}", heat.filament);
        return Ok(None);
    };
    let mut without: Vec<String> = a.without.iter().filter(|w| *w != verifier::pressure::STEP).cloned().collect();
    if !m.is_on("sag") && !without.iter().any(|w| w == "gravity") {
        without.push("gravity".into());
    }
    let until = began + std::time::Duration::from_secs_f64(a.minutes * 60.0);
    let start = std::time::Instant::now();
    let s = shape(&Input { text, prog: &cand.program, timing: &cand.timing, lim, tip: a.tip, facts, heat, data: &data, without: &without, until }, plan)?;
    println!("movement of the plastic (low confidence){}:", if without.is_empty() { String::new() } else { format!(", without {}", without.join(", ")) });
    if let Some(w) = &s.warp {
        println!("    plate: tension {:.2} MPa (bond {:.2} MPa), {:.0} of {:.0} mm² loose, lift {}{:.2} mm{}", w.plate_tension_mpa, w.plate_bond_mpa, w.loose_mm2, w.foot_mm2,
            if w.lost_at_mm.is_some() { "at least " } else { "" }, w.lift_mm,
            w.lost_at_mm.map_or(String::new(), |z| format!(" (stopped at a height of {z:.1} mm: the print came loose)")));
    }
    if let Some(c) = s.curl.iter().max_by(|a, b| a.lift_mm.total_cmp(&b.lift_mm)) {
        println!("    overhangs: the edge goes up {:.3} mm at layer {} (limit {:.3} mm)", c.lift_mm, c.layer, c.limit_mm);
    }
    if let Some(g) = s.sag.first() {
        println!("    beads without support: {:.1} mm long, sag {:.2} mm at layer {}", g.length_mm, g.sag_mm, g.layer);
    }
    if let Some(f) = &s.force {
        print!("    nozzle: {} moves touch plastic that moved up, force {:.1} N", f.hits, f.most_n);
        println!("{}", f.feet.first().map_or(String::new(), |x| format!("; the weakest part holds {:.0} N", x.holds_n)));
    }
    for r in &s.risks {
        println!("{} {}: {:.2} {} (limit {:.2}), layer {}, confidence {}", r.risk, r.kind, r.value, r.unit, r.limit, r.layer, r.confidence.word());
    }
    eprintln!("run time of the movement {:.2} s, work {:.0} million blocks", start.elapsed().as_secs_f64(), s.work / 1e6);
    Ok(Some(s))
}

fn print_checks(c: &Checks) {
    let shown: Vec<_> = c.checks.iter().filter(|c| matches!(c.result, Outcome::Fail | Outcome::Baseline)).collect();
    if shown.is_empty() {
        println!("checks: OK{}", if c.compared == "none" { " (C10 needs a reference)" } else { "" });
    }
    for r in shown {
        let word = if r.result == Outcome::Fail { "FAIL" } else { "baseline" };
        println!("check {} {word}: {}, {} times", r.check, r.name, r.fails + r.baselines);
        if let Some(f) = &r.worst {
            let p = f.position;
            let from = f.plastic_line.map_or(String::new(), |l| format!(", plastic of line {l}"));
            println!(
                "    worst: {} {:.3} {} (limit {:.3}) at line {}, layer {}, ({:.1}, {:.1}, {:.2}){from}",
                f.kind, f.value, f.unit, f.limit, f.line, f.layer, p[0], p[1], p[2]
            );
        }
    }
}

fn print_risks(materials: &[Material], risks: &[RiskResult]) {
    println!("\nrisks (they never make a check fail):");
    for m in materials {
        let other: Vec<_> = m.effects.iter().filter(|e| e.1.state != "on").map(|(n, e)| format!("{n} {}", e.state)).collect();
        println!("    filament {} {}: humidity {:.0}% ({}); {}", m.filament, m.name, m.humidity.value, m.humidity.source, other.join(", "));
        for w in &m.warnings {
            println!("        warning: {w}");
        }
    }
    for r in risks.iter().filter(|r| r.count > 0) {
        let new = if r.new > 0 { format!(" ({} not in the reference)", r.new) } else { String::new() };
        println!("{} {}: {} times{new}", r.risk, r.name, r.count);
        if let Some(f) = r.findings.first() {
            let p = f.position;
            println!(
                "    worst: {} {:.2} {} (limit {:.2}), confidence {}, line {}, layer {}, ({:.1}, {:.1}, {:.2})",
                f.kind, f.value, f.unit, f.limit, f.confidence.word(), f.line, f.layer, p[0], p[1], p[2]
            );
        }
    }
}

fn event_line(e: &Event) -> u32 {
    match e {
        Event::Move(m) => m.line,
        Event::Dwell { line, .. } | Event::Sync { line } | Event::ToolChange { line, .. } | Event::Temp { line, .. }
        | Event::Fan { line, .. }
        | Event::ChamberAuto { line, .. } => *line,
    }
}

/// Recompute `M73 P<percent> R<minutes left>` from the planned timeline (other M73 forms kept).
fn rewrite_m73(text: &str, an: &Analysis) -> String {
    let tm = &an.timing;
    let ev = &an.program.events;
    let total = tm.total.max(1.0);
    let mut out = String::with_capacity(text.len());
    let (mut k, mut t) = (0usize, 0.0f64);
    for (i, l) in text.split('\n').enumerate() {
        let ln = (i + 1) as u32;
        while k < ev.len() && event_line(&ev[k]) < ln {
            t = t.max(tm.start[k] + tm.dur[k]);
            k += 1;
        }
        if i > 0 {
            out.push('\n');
        }
        let code = l.split(';').next().unwrap_or("").trim();
        let mut w = code.split_whitespace();
        if w.next() == Some("M73") {
            let parts: Vec<&str> = w.collect();
            if parts.len() == 2 && parts[0].starts_with('P') && parts[1].starts_with('R') {
                let pct = (100.0 * t / total).floor().clamp(0.0, 100.0) as i64;
                let left = ((total - t) / 60.0).round().max(0.0) as i64;
                out.push_str(&format!("M73 P{pct} R{left}"));
                continue;
            }
        }
        out.push_str(l);
    }
    out
}
