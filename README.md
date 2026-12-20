# gcode-optimizer

Tools for measuring and shortening Bambu Lab X1C prints. The X1C is the only printer for now: where a tool needs a value of the
printer, it uses that of the X1C.

```bash
python3 scripts/autoprint.py projects/MODEL.3mf --want quality,speed --open
```

**[docs/WORKFLOW.md](docs/WORKFLOW.md)** explains how to use it: the sliders, your inventory in `config.toml`,
swapping parts, reading the printer, and the tests (quick ones here, the full suite on GitHub when asked). LLMs follow `.agents/skills/optimize-3d-print/SKILL.md`, and
`.agents/skills/design-3d-model/SKILL.md` to design a new model.
Every command is in **[docs/CLI.md](docs/CLI.md)**, everything learned so far in **[docs/FINDINGS.md](docs/FINDINGS.md)**.

**The `accurate` mode of the simulator is a first version.** It calculates heat, shrinkage and the pressure in the nozzle, but its limits are
estimates: no test print has proved them. Real prints must do that first. [docs/TEST_PARTS.md](docs/TEST_PARTS.md) has the parts, the predictions
and what to measure. Until then, use it to compare two versions of a print, not as a fact.

Keep working models in `projects/` (create it locally if needed). Git ignores this folder, and tests,
CI and verification runs skip it. Generated files go in `prints/`. If a model exposes a bug or an
interesting result worth checking again, move the source model into `tests/samples/` and commit it.

Colours are matched by default: a spool in the wrong colour is never suggested, and the report says so when what is
loaded has no right one. Name a colour with `--colours white`, or use `--colours any` when only the part matters.

For a load-bearing part, use `--want strength` for a solid body or `--want strength,speed` for a
lighter starting point. The optimizer checks for overhangs, adds build-plate supports where appropriate,
and reports where it found support paths and changes to fine detail. Review those areas in Preview.
See [body presets and supports](docs/WORKFLOW.md#body-presets-and-supports) for overrides.

## Where the optimizing happens

Not inside Bambu Studio, which has no plugins for this. The tools here run beside it:

1. `printer.py` asks the printer what is loaded. `filaments.py` matches the model's colours to it.
2. `autoprint.py` writes copies of the project with different settings and has Bambu Studio's command line
   slice each one. Bambu's slicer makes all the G-code.
3. `gbench` simulates every result: it times it, looks for collisions and values out of Bambu's limits, and measures
   how much detail survives.
   `tradeoff.py` scores speed, quality and strength, and picks what to try next.
   With `--region`, parts of the model (a box, a cylinder, any closed mesh, or a range of heights) have their own settings: those of an
   earlier print that fits (a lock, `lock.py`), or the best ones for their own sliders. The search decides the rest.
4. `swaps.py` looks at everything else in the inventory. If another hot end, filament or plate would be clearly
   better, the report asks whether to swap. The file for what is loaded is made either way.
5. `gopt` reorders the winner's colours, which Bambu's slicer cannot do, and `gbench` checks it again.
6. The finished G-code goes into a `.gcode.3mf` with no model inside. Bambu Studio can only show and send
   that, so it prints our G-code and not a fresh slice of its own.

`bambu_hook.py` is the one piece Bambu Studio can call itself, as a post-processing script.

## The first experiments

The rest of this page is about one test print, a souvenir boarding pass (`inputs/boarding_pass.3mf`: a
180 × 65 mm white card with black, red and grey raised details, sliced for the 0.2 mm nozzle). Its settings
were tuned by hand, for four colours of one filament. `autoprint.py` uses what is loaded, so its times differ.

### Results

Times are from `gbench` and leave out heating waits. Against Bambu Studio's own estimate, which includes heating,
`gbench` with heating was on average 1.8% higher and at worst 5.1% off on 40 slices (the fast 0.4 file: 39m58s
against 40m23s in the app's Preview). Every file passes the X1C's machine limits and Bambu's profile limits for its
nozzle. Every file reordered by `gopt` was checked bead by bead against the slicer's output: same
material in the same places, and the nozzle never touches finished plastic.

| # | What changed | Changes | Time |
|---|---|---|---|
| 0 | Original Bambu slice: 0.2 nozzle, prime tower, 35% grid infill, 3 walls | 8 | **3h59m** (Bambu: 4h00m) |
| 1 | Prime tower off | 8 | 3h43m |
| 2 | Lean interior: 4 top / 3 bottom layers, 2 walls, 10% lightning infill | 8 | 2h39m |
| 3 | + **gopt** colour scheduler (same beads, re-ordered) | 6 | **2h32m** → `prints/boarding_pass_0.2nozzle_same_detail.gcode.3mf` |
| 3b | Extreme interior (3 top / 2 bottom, 1 wall, 5% lightning) + gopt | 6 | 2h01m (not packaged: a weak card) |
| 4 | **Stock 0.4 nozzle** (Bambu's own 0.4 profile), lean interior, thin-bead settings, 0.1 mm layers for the coloured top | 8 | 57m39s |
| 5 | + **gopt** | 6 | **54m19s** → `prints/boarding_pass_0.4nozzle_under_1h.gcode.3mf` |
| 5b | + untick *Bed levelling* and *Flow dynamics calibration* in the print dialog | 6 | 53m26s |

Packaged files (→) were rebuilt on 2026-12-18 with two fixes, so they run 16–80 s longer than first
reported:

- **Purging.** The project purged a flat 280 mm³ at every colour change, the CLI's placeholder. Bambu
  Studio's own rule gives 551 mm³ for red → white and 574 mm³ for black → white. `scripts/purge.py`
  now fills in those values. It matches a table the app calculated itself.
- **Packaging.** The files used to contain the model, so Bambu Studio opened them as ordinary projects
  and ignored the optimized G-code. They now open in Preview with *Print plate* active.

### With Polymaker PolySonic PLA

`scripts/polysonic.py` builds the filament profile from Polymaker's published data: 190–230 °C,
up to 300 mm/s, and **24 mm³/s maximum flow at 230 °C** on a 0.4 nozzle. It also builds the
setting variants below. The Bambu Studio presets are in `profiles/`.

Polymaker gives no 0.2 nozzle figure. Bambu caps every PLA on the X1C 0.2 nozzle at 2 mm³/s,
including its own high-speed PLA, so the 0.2 profile keeps that cap.

| Nozzle | What changed (on top of rows 2 / 4) | Changes | Time | Print-dialog toggles off |
|---|---|---|---|---|
| 0.4 | PolySonic 24 mm³/s @ 230 °C | 8 | 56m | |
| 0.4 | + coloured top as 2 × 0.15 mm layers instead of 3 × 0.1 | 6 | 49m | |
| 0.4 | + faster motion inside machine limits (see list) + 15% grid infill | 6 | 41m | |
| 0.4 | + bridges 150 mm/s, z-hop 0.2 mm, outer-wall acceleration 10000, + gopt | 5 | **37m42s** → `prints/polysonic/…0.4nozzle_polysonic_safe_first_layer` | 36m50s |
| 0.4 | + first layer 150 mm/s at 2000 mm/s² (Bambu: 105 at 500) | 5 | **35m48s** → `prints/polysonic/…0.4nozzle_polysonic_fastest` | 34m56s |
| 0.2 | PolySonic, faster motion, 15% grid, bridges 90, z-hop 0.2, first layer 90 mm/s @ 1000, + gopt | 6 | **2h24m10s** → `prints/polysonic/…0.2nozzle_polysonic_fastest` | 2h21m41s |

The "faster motion" settings are: top-surface acceleration 10000 (Bambu: 2000); top surface 250 mm/s;
solid infill, sparse infill and inner walls 300 mm/s. All stay under the X1C limits of 500 mm/s and
20000 mm/s².

**Why 20 minutes is out of reach on the 0.4 nozzle.** The fixed parts of this print add up to 14 minutes:

- the factory start sequence, 5m21s;
- 5 AMS filament swaps, 6m07s;
- purging, 1m47s;
- the end sequence, 0m44s.

The card's 14.4 cm³ takes another 10 minutes at 24 mm³/s even if every move ran at full flow.
That gives at least **24 minutes** before any acceleration, travel or z-hop. The remaining ~11
minutes are mostly the ~1,800 separate colour patches (QR modules and letters). Each patch needs its
own retract, lift and travel; z-hop is held to 20 mm/s by the factory Z limits. More moves would need settings beyond
Bambu's profile limits (layers over 0.28 mm, or the nozzle touching neighbouring colours).

### Why 1 hour is out of reach on the 0.2 mm nozzle

This print is limited by flow. Bambu caps every X1C 0.2-nozzle PLA profile at **2 mm³/s**, so time ≥
plastic volume ÷ 2 mm³/s:

- the lean card is 9.8 cm³, or **81.5 minutes of pure extrusion**, before start-up (~8 min) and filament changes;
- even the extreme interior is 7.0 cm³, or 58.6 minutes of extrusion alone.

Raising the flow cap does not help much either. A what-if slice at 10 mm³/s (5× the profile, *not*
recommended) still takes 2h07m: 0.22 mm lines at 0.1 mm layers cannot carry plastic fast enough at
the profile's speeds. The plain white card needs a wider nozzle; only the detail needs a fine one.

### What the 0.4 nozzle costs in detail

`scripts/look.py` draws the simulated top view, so the 0.2 and 0.4 nozzle can be compared side by side.

- Bambu's default 0.4 settings dropped the diagonal of small grey "N"s.
- An outer-wall/top line width of 0.38 brings them back. Use `min_bead_width` 85%: at 50% the PolySonic files lost
  strokes of the date, so both 0.4 mm ones were rebuilt on 2026-12-18 and are 6-8 s faster than the table says.
- Top-colour agreement with the 0.2 print is 99.7%.
- The QR code is intact but its edges are rougher. Scan a test print before relying on it.

## How the colour scheduler works (`gopt`)

Bambu prints strictly layer by layer, so every layer with several colours costs filament changes.
This card needed 8, each about 1.5 min of swapping plus 2.7 min of purging at the 0.2 nozzle's flow.

`gopt` drops the layer rule for the multi-colour layers:

1. It cuts the window (layers 19–24) into ~6,700 chunks, each a run of extrusion between travels.
2. It builds a dependency graph. Chunk *a* must come before chunk *b* if *a* is lower and either
   - *b* rests on *a*, or
   - printing *a* later would put the nozzle tip or its 45° cone into *b*.
3. Any order that respects the graph is printable. `gopt` searches it (iterative deepening) for the
   **fewest filament changes**: load a colour, print everything of that colour whose dependencies
   are met, sweeping up through the layers, then choose the next colour.
4. It never prints more than 2 mm above the lowest unfinished layer, so the toolhead (4.2 mm above the
   nozzle tip, 68 mm radius) always clears what is there. It also only uses a filament change that
   purges at least as much as that colour pair needs.
5. It reuses the slicer's own G-code wherever two chunks keep their original neighbour. At seams it
   writes its own retract / lift / travel / drop, lifting above everything printed so far. It
   reuses Bambu's change blocks, adds short cooling pauses so a small patch never gets a new layer
   within 4 s, and drops z-hops whose path crosses nothing at nozzle height.

On this card the result is 6 changes instead of 8, and the graph proves 6 is the minimum:

- the white initials sit on the red roundel, so white has to come back after red;
- red and grey run 0.42 mm apart near (170, 143), so those two must alternate there.

Allowing the nozzle to brush 0.1 or 0.2 mm into a neighbour (`--tol`) gives 5 or 4 changes and saves
another ~4 or ~8 minutes. `gbench` flags those files as collisions, and they are not packaged.

What did *not* pay off:

- Stacking islands within one colour, and dropping z-hops, saved under a minute.
- Layer grouping for the single-colour base gains nothing. Each base layer is one full sheet, and a
  flow-bound print only gets faster by laying down less plastic or laying it down faster.

## Tools

```
verifier/              Rust library + binaries (no dependencies beyond serde)
  gbench FILE [--ref REF] [--limits F] [--raster] [--png out.png] [--json out.json] [--m73 out.gcode]
         time to print (Bambu-calibrated planner), lower bound and efficiency, time by section/role,
         flow histogram, hard checks C1 to C10 (collisions, machine and profile limits, plastic in position;
         docs/SIMULATOR_SPEC.md), risks (stringing, sag, moisture and more; docs/CLI.md), deposition raster (nozzle collisions,
         re-heat times), bead-by-bead comparison with a reference, M73 progress rewrite
  gopt IN OUT [--tol MM] [--tip MM] [--smart-hop] [--keep-order] [--dry]
         dependency-graph colour scheduler described above
materials/             what moisture, travel and overhangs do to each filament, with the source of each value
printers/              what each type of printer can do, with the source of each value; the first one is the X1 Carbon
scripts/
  autoprint.py   model (.3mf/.stl) → best checked settings → ready-to-print file + report
  config.py      reads config.toml: what you own, what is loaded, default sliders; records swaps
  swaps.py       which parts to swap for a better print, and the question to ask
  anonymize.py   a copy of a model without names and texts, for ./dev job
  printer.py     what is loaded in the printer (one status request over the local network; read-only)
  examine.py     one version of a model → checks, speed, quality, strength and risks; ./dev examine runs it on GitHub
  filaments.py   presets per hot end, colours → slots, merging colours that share a slot
  tradeoff.py    the speed/quality/strength sliders: settings, scores, search
  models.py      STL/3MF readers
  overhangs.py   locate possible overhangs and check the sliced support paths beneath them
  make_print.py  slice → gopt → gbench check → printable .gcode.3mf (keeps the slicer's order if a check fails)
  represet.py    move a project to other system presets (e.g. 0.2 → 0.4 nozzle), keeping customisations
  purge.py       per-colour purge volumes, as Bambu Studio's Auto-calc computes them
  environment.py where Bambu Studio, the tools and the keychain entries are on this computer; environment variables change it
  printers.py    reads printers/: hot ends, bed, speeds, plates and profile names of the printer in config.toml
  bambu_hook.py  the same reordering, run by Bambu Studio itself after "Slice plate"
  look.py        two prints side by side from above, and how much detail is missing
  lock.py        saves the settings of a good fit (a lock), and puts regions with their own settings into a print
  shapes.py      the places of these regions: boxes, cylinders, meshes and ranges of heights
  measure.py     sizes of pins, walls and gaps in the G-code, to compare a part with its fit test
  algorithms.py  the algorithms that can make a print faster, each with a name and a version
  compare.py     which of them help a print: each alone, then together; writes a record
  simulation_page.html  the page that simulate.py --page fills with a simulation
  simulate.py    the accurate mode of the simulator: how warm the plastic stays, how it moves, pressure in the nozzle; estimate, time limit, record of run times
  testparts.py   write the small parts whose print shows if the simulator's risk checks are right (docs/TEST_PARTS.md)
  sweep.py, polysonic.py, calibrate.py   used for the experiments above
cad/             makes new models; the only part with Python packages (build123d, installed by uv)
  design.py      runs a model script, checks its geometry, draws it, writes a 3MF
  template.py    an example to copy to projects/
dev              ./dev new, ci, merge, clean: the worktree of a change to this tool, from start to merge; ./dev job: a command on GitHub; ./dev examine: a model on GitHub
tests/           python3 tests/run.py --quick; GitHub runs models in tests/samples/ through the whole tool (docs/CI.md)
config.toml      your inventory, what is on the printer, and default priorities
runs/            every slice and optimised file from the experiments
projects/        local working models, ignored by Git and excluded from sample discovery
prints/          the printable files (prints/polysonic/ for PolySonic) and the detail comparisons
profiles/        Bambu Studio user filament presets for PolySonic PLA (0.4 and 0.2 nozzle)
```

Build with `cargo build --release` in `verifier/`. rustup is keg-only in Homebrew, so put
`/opt/homebrew/opt/rustup/bin` on `PATH` first.

## Before printing the hand-tuned files

- They expect four colours (white, black, red, grey) and the Cool Plate. Check both against the printer.
- `boarding_pass_0.4nozzle_under_1h` needs the 0.4 mm nozzle fitted, and the printer's nozzle
  setting changed to match.
- The lean interior makes a lighter, slightly less stiff card than the original (35% grid infill,
  3 walls).
- PolySonic files: Polymaker measured 24 mm³/s on an E3D Volcano hotend, whose melt zone is longer
  than the X1C's. Run Bambu Studio's *Max flow rate* calibration with your spool first. If the
  result is lower, set it in the profile and re-slice. Run *Flow dynamics* once too, then you can
  untick it per print.
- `…0.4nozzle_polysonic_fastest` speeds up the first layer (150 mm/s at 2000 mm/s²) on a smooth
  Cool Plate. If the first layer lifts or skips, use `…safe_first_layer`; it is 2 minutes slower.
- None of these files has been printed yet. The times are model estimates. Real prints usually add a few
  minutes for heating; `gbench` puts that at 58 min and 2h35m.
