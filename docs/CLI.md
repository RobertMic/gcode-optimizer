# Every command

Run from the project folder. Scripts need Python 3.11+ and no packages, except `cad/` (see [design.py](#designpy-script-to-checked-3mf)); each answers `--help`. Keep this page in step with them.

## autoprint.py: model to ready-to-print file

`python3 scripts/autoprint.py MODEL [MODEL ...] [options]`, one to three minutes. Progress goes to the screen; the last line of output is the report as JSON.
MODEL is a .3mf, or .stl files. A colour after an STL says what to print it in: `box.stl:white`, or
`base.stl:#FFFFFF text.stl:#000000` for two parts of one print.

Use `projects/MODEL.3mf` for local work. Git ignores `projects/` and automated test, CI and verification
sample discovery skips it. Move a model into `tests/samples/` to preserve an interesting regression case.
The default output stays in `prints/<model>/`.

| Option | Meaning |
|---|---|
| `--speed N --quality N --strength N` | Sliders, 0 to 100; only the balance counts |
| `--want quality,speed` | The one or two that matter most |
| `--body auto` / `standard` / `functional` / `solid` | Set wall, infill, outer speed and brim rules. Auto uses the priorities below |
| `--supports auto` / `project` / `off` / `plate` / `everywhere` | Detect overhangs and choose how to handle support. Default is auto |
| `--use hotend=0.4,A4=ID,plate="NAME"` | Prepare as if swapped (the user agreed) |
| `--colours match` / `any` / `white,black` | Whether colours matter, or which: see below. Also spelled `--colors` |
| `--copies 4` / `gold,white` | That many copies on one plate, or one copy for each colour: see “Copies” below |
| `--decline all` | Suggest no swap; or `hotend`, `plate`, `filament`, a slot, a filament id, a size |
| `--material TPU` | Print in this kind of plastic. If the loaded hot end or plate does not permit it, the file is for what is loaded, and the report says `WRONG MATERIAL` and why |
| `--filaments printer` / `project` | What is loaded (default), or the project's own |
| `--filament "NAME"` | One preset for everything |
| `--humidity wet` / `A4=60` | Humidity (%) of the air where the spools were: 0 to 100, `dry` (10), `normal` (50) or `wet` (90), for all or per slot. Default: what the AMS measured in %. An AMS that sends only a level from 1 to 5 gives 50% and a warning |
| `--keep wall_loops,layer_height` | Leave these project settings alone |
| `--region PLACE=SOURCE` | A part of the model gets its own settings. Use it one time for each region. PLACE is a box, a cylinder, a closed mesh (`FILE.stl`, `FILE.3mf`) or a range of heights `LOW:HIGH`. SOURCE is a lock (`FILE.json`), `quality` or `quality=100,strength=40`. See “Own settings for a region” below |
| `--plate N` `--out DIR` | Plate (1); output folder (`prints/<model>`) |
| `--tries N` `--time-limit SEC` | Search effort (45 settings, 90 s). Each `--region` with sliders adds as much |
| `--open` | Open the result in Bambu Studio, unless there is a question |

Exit 0: done. Exit 1: the last line is `{"error": ..., "warnings": [...]}`. Exit 2: wrong options.
An error that starts with `ask the user which filament is in` means: a spool without a Bambu tag has no valid entry in `[loaded]`. Ask, note the answer, run again.

An error that starts with `WRONG PLATE` means: the filament that was named must not be printed on the loaded plate. The text names the plate to put on.
The user changes it by hand. Then run again with the `--use` from the text. The tool never changes the plate itself.

### Copies

- `--copies 4` makes four copies with the colours of the model. `--copies gold,white` makes one copy for each colour, all of it in that colour.
  Repeat a colour for more: `--copies gold,gold,white` makes two in gold and one in white. This number does not change.
- Colours in `--copies` are for a model of one colour. They replace `--colours`.
- Each copy is an object of its own, so its brim has its colour. The copies are 12 mm apart.
- The run stops if the copies do not fit on the plate, and says how many fit.
- A shape in `--region` does not work with more than one copy: the run stops. A `LOW:HIGH` region applies to all copies.
- It works with .stl and plain .3mf files. Make the copies of a Bambu Studio project in Bambu Studio.
- A slot that holds the nearest colour can serve two of the named colours. `wrong_colours` and `warnings` say so.

### Own settings for a region: `--region`

The sliders of the print decide everything outside the regions. Each region has a place and a source:

```bash
python3 scripts/autoprint.py projects/PART.3mf --speed 100 --quality 0 --strength 0 --region box:10,40,20,22,52,26=projects/TEST.lock.json --region cylinder:60,20,8,0,15=speed=0,strength=100 --region 40:48=quality
```

| PLACE | The region is |
|---|---|
| `box:X0,Y0,Z0,X1,Y1,Z1` | A box, from its low corner to its high corner |
| `cylinder:X,Y,RADIUS,Z0,Z1` | A cylinder that stands up |
| `FILE.stl`, `FILE.3mf` | Any closed mesh, in the same coordinates as the model. Draw it in CAD together with the model |
| `LOW:HIGH` | All of the model from LOW to HIGH mm above the plate. `3:` is all above 3 mm |

All values are mm, in the coordinates of the model file. In a project from Bambu Studio they are mm on the plate, from its front left corner.
A region can go through air and past the model.

| SOURCE | The region gets |
|---|---|
| `FILE.json` | The exact settings of an earlier print, so that it fits the same. See “The same fit again” below |
| `quality`, `quality,strength` | The best settings for these sliders, as for `--want` |
| `quality=100,strength=40` | The best settings for these sliders. A slider that you do not name is the same as for the rest of the print |

- Shapes can be side by side at the same height. If shapes overlap, the last one wins. A shape wins over a range of heights. Two ranges cannot overlap.
- A region gets its own line widths, speeds, walls, infill, shells and accelerations.
- **A layer has one height over the full plate.** A lock needs its own layer height, thus all of the print has that height where the shape of
  the lock is, also outside the shape. Two locks at the same height must have the same layer height, or the run stops. A shape with sliders
  takes the layer height around it. For thinner layers there, add a range at the same heights.
- Let a shape end at least 0.5 mm outside a surface that must be in it. If it ends just inside, the strip between them prints with the settings
  of the rest. The report warns about strips up to 1.5 mm thick, at the sides of the shape. It does not look above and below it.
- `border` in the report says if the slicer makes a joint where the side of a shape goes through the model. It closes the walls on each side if
  the walls are different (number, speed, width). You can see a line there, and the part is weaker across it. Put the side where this does no
  harm. If only the infill, shells or accelerations are different, the walls go through.
- Where a lock or a range starts at LOW exactly, the layers directly below it become thinner if necessary.
  If no layers fit in the space below, the region starts lower, and the report warns. A range ends with a full layer, at or above HIGH.
- A shape must be on an object that is one time on the plate, because Bambu Studio gives all copies the same settings.
- If the project has your own modifiers from Bambu Studio, a lock or a `LOW:HIGH` can make Bambu Studio ignore the small ones, because of an error
  in it. The report warns. Shapes with sliders alone do not cause this, and the shapes of `--region` themselves are not ignored.
- Bambu Studio has only one value per print for some settings (wall generator, wall order, hole and contour compensation, seam and others).
  Only a lock changes these, and then for the full print. `regions.whole_print` in the report lists the changed ones.
- For a region with sliders, the tool first searches as if the full model had these sliders, and takes the best result. Thus the run takes longer.
  The scores of the region in the report are those of the full model with its settings, not of the region alone.
- The run stops if a region does not go with the print: a raft, layer heights that the project sets for some parts, no walls in the region,
  or two locks that need different values for the full print. The regions win over `--keep`, but a search for a region uses the kept values.
- Print the G-code file. The project file does not have the accelerations of the regions.
- Not proved: no part with regions is printed yet. Shapes on several objects or plates, and supports or top surfaces in a shape, are not examined.

### The same fit again: a lock

Print a small test piece first. When it fits, save its settings, and use them in the full part:

```bash
python3 scripts/lock.py save prints/TEST/TEST.gcode.3mf projects/TEST.lock.json --region 2:8
```

```bash
python3 scripts/autoprint.py projects/PART.3mf --speed 100 --quality 0 --strength 0 --region box:10,40,20,22,52,26=projects/TEST.lock.json
```

- `save --region` is where the fit surface is in the test piece, in mm on the plate. `--region` of `autoprint.py` is where it is in the part. They can be
  different. Both take each PLACE of the table above.
- The run stops for another hot end, another filament or other filament values than in the lock.
- Read `differences` of the region in the report. A part with longer layers cools for a different time, and no setting can make that equal.
- A lock does not add a brim, because a test piece and a part can need different ones. The report warns if only the earlier print had one.
  For a brim use `--body functional` (ABS, ASA) or `--body solid`.
- A lock can be saved from a region of a print, also from a region that sliders made: give `save` a `--region` inside it. `--z` is an old name of this option.

[REGIONS_SPEC.md](REGIONS_SPEC.md) says why it works this way.

### Body and support settings

Auto chooses `solid` when strength is positive and at least twice the larger of the other two sliders.
Otherwise, strength in first place or tied for first selects `functional`, except a three-way tie.
All other cases use `standard`. The [workflow](WORKFLOW.md#body-presets-and-supports) lists the preset values.
`--keep` takes precedence over these process settings. Machine and filament limits still apply.

Support mode `auto` keeps enabled or manual support settings. Otherwise, if the scan finds an overhang
with a clear path to the bed, it uses `plate`. An object with its own support setting keeps it, in each
mode. Mode `project` only reports what it found. Mode `off` disables support. Both `plate` and `everywhere` request normal automatic support at 40° with small
overhang removal off. Only `everywhere` allows this support to start on the model.

On a slice failure, `autoprint.py`, `make_print.py` and `sweep.py` include relevant parameter errors
from Bambu's log when available. If `sparse_infill_pattern` is incompatible with 100% density,
use `alignedrectilinear` or lower the density. Check the input project and any `--keep` options
if even the initial stock slice fails.

### Colours

| Value | What happens |
|---|---|
| `match` (default) | The model's colours matter. A spool in a wrong colour is never suggested; if what is loaded has no right one, the file is still made, flagged in `wrong_colours`, and `--open` does not open it |
| `any` | They do not matter. Spools are chosen by speed, quality and strength; parts drawn in different colours still get different ones if possible |
| `white` or `white,black,any` | These colours, one for each colour of the model in the order of its filaments. Words or codes (`F7F7F5`) |

Without the option, `colours` under `[defaults]` in `config.toml` decides between `match` and `any`; a colour written after an STL
counts either way. Words: white, black, grey, silver, red, burgundy, orange, yellow, gold, green, olive, blue, navy, purple, pink,
brown, bronze, beige, clear (and gray, transparent, natural, cream, dark blue, violet, maroon). A spool passes for a colour when
it looks close enough to it; clear passes only for clear. An STL without a colour, or a plain 3MF without one, asks for none.

### Report fields

| Field | Meaning |
|---|---|
| `print_file`, `project_file` | The file to print; the editable project |
| `question` | null, or swaps to put to the user: `ask`, `required` (cannot print without), `swaps` (`part`, `from`, `to`, `use`, `minutes`, `why`), `minutes`, `as_loaded`, `as_loaded_problem`, `with_swaps`, `still_to_know`, and what to do: `if_yes`, `if_only_some`, `if_no`, `after_swapping` |
| `setup` | null, or the steps for the user when the access code is missing or refused |
| `before_printing`, `warnings` | Tell the user all of these |
| `estimated`, `estimated_seconds` | Time without heating |
| `with_heating`, `with_heating_seconds` | Time with heating; closest to what Bambu Studio shows |
| `stock`, `stock_means`, `saved_percent` | The time to compare with, what it stands for, and the saving |
| `colour_matching`, `wrong_colours` | `match` or `any`; the parts that come out wrong: `filament`, `wanted`, `slot`, `printed_in`, `owned` (a spool that would do it, or null) |
| `quality_score`, `strength_score`, `colour_score` | 0 to 100, to compare settings of one model only |
| `detail_kept`, `detail_compared_with` | Detail left in the worst areas, 0 to 1, and against which slice. It scores edges and can miss lost strokes: see `lost_strokes` |
| `lost_strokes` | Fine strokes of that slice that this file does not have: `lost_count`, `lost_mm2`, `lost_share` (of `detail_mm2`) and the five `largest` with bed `bounds_mm` and `area_mm2`. Only a warning, not part of the score. It does not find gaps that wider lines fill: use `look.py` |
| `detail_regions` | Up to five 5 mm squares with the most changed edge samples. Each gives bed `bounds_mm`, a `description` and counts for `missing`, `extra`, `height` and `colour` |
| `regions` | null, or: `regions` (for each one `name`, `place`, `border` (shapes only: the settings that make a joint in the walls there, or an empty list), `source` (`lock` or `sliders`), `sliders`, `asked_z`, the real `z`, its main `settings`, `quality_score` and `strength_score` (sliders only), `measured` values, and `differences` from the print that the lock came from, null if unknown), `layer_height` outside the regions, `bands` of layer heights (`region` is the number in the list, from 0; `shape` is true if a lock in a shape sets this height), and `whole_print` (settings that a lock changed for the full print) |
| `copies` | How many copies `--copies` put on the plate (1 without it) |
| `body`, `brim_type`, `brim_width` | Resolved preset and brim settings. Width is in mm and only applies when a brim is printed |
| `support` | Requested `mode`, scan `recommendation` (none, plate, everywhere or unknown), `reason` if unavailable, project `enabled`, `type`, `plate_only`, sliced `volume_mm3` and `regions` |
| `hotend`, `plate_type`, `layer_height`, `walls`, `infill`, `sliders`, `settings_changed` | What was chosen |
| `printer`, `filament_source`, `filaments`, `filament_changes` | The printer, where the filament list came from, slots, the spool's colour, `model_colour` and `wanted`, `humidity` (%) and `humidity_from` (`option`, `ams`, or `assumed` = 50% because nothing is known), and the number of changes |
| `risks` | Possible problems that the simulator found in the G-code of the print. They do not stop the print. See "The risks of `gbench`" below |
| `reordered`, `reorder_note` | Whether `gopt`'s order is used, and why not |
| `alternatives`, `other_hotends`, `tried`, `rejected`, `seconds_taken` | Other results, and the search itself |

Region bounds are `[min_x, min_y, max_x, max_y]` in bed millimetres. Each support region includes
`path` (plate or model), projected `area_mm2` and lowest `underside_z_mm`. For the largest eight,
`support_z_mm` is the highest detected support extrusion within 1 mm below that underside in the
bounding box, or null if unconfirmed. Smaller regions omit this field. Check coverage in Preview.
`bridge_mm` is the longest straight span of a flat underside that has material at both ends of each line,
or null if it is not such a bridge. `removal` tells how support can come out: `below` (it stands on the bed),
`side` (at least half of one side is open), `narrow` (less than half) or `closed` (no straight way out).
`object_settings` holds the support settings of the object itself, which win over the project's.

Rebuild the Rust tools with `cargo build --release` in `verifier/` after updating. With `--ref`,
`gbench` puts the separate model comparison under `compare.equivalence.model`. Its bounds use
G-code coordinates. The print report applies the nozzle offset. Verification still uses all paths.

### The hard checks of `gbench`

`gbench` simulates the print and puts the result of ten checks under `checks` in its JSON. No option turns a check off.
`docs/SIMULATOR_SPEC.md` gives the limits.

| Check | Fails when |
|---|---|
| C1, C2, C3, C4 | The nozzle, the toolhead, the rods or the lid touches plastic |
| C5, C6 | The nozzle goes out of the print volume, or puts plastic in the front left corner |
| C7 | The nozzle is too cold when it pushes plastic |
| C8 | Flow, temperature, speed or layer height is out of the Bambu profile |
| C9 | A bead touches neither the plate nor plastic |
| C10 | Plastic is not where the reference has it. Without `--ref` the result is `not_checked` |

`checks.result` and the `result` of each check are `ok`, `not_checked`, `baseline` or `fail`. `baseline` means that the reference
breaks the same limit by the same quantity. C1 to C6 never get `baseline`. `checks.compared` is `same_slice`, `shape` (a different
slice of the same model) or `none`. Each check has `fails`, `baselines`, `worst` and the first 20 `findings`: `kind`, `line`, `layer`,
`time_s`, `position`, `model_position`, `object`, `value`, `limit`, `unit`, and for a collision `plastic_line`, the line that put
down the plastic.

Give a file directly from Bambu Studio as its own reference: `gbench plate.gcode --ref plate.gcode`. Then a thin or cold place that
Bambu Studio made is `baseline`, and a collision is still `fail`. `autoprint.py` does not package a file that fails C1 to C6. It
puts each other failed check in `warnings`.

### The scores of `gbench`

With `--raster` or `--ref`, `gbench` calculates quality and strength from the simulated plastic and puts them under `scores`. It does not
use the slicer settings. All values go from 0 to 1 and compare prints of the same model only. `autoprint.py` uses them for its search.

| Field | Meaning |
|---|---|
| `quality.score` | Detail, layer lines and finish together, multiplied by 1 − `holes` |
| `quality.detail`, `lines`, `finish` | 1 is best: small shapes that remain, layer lines that nobody sees, slow visible surfaces |
| `quality.relief` | Part of the surface on which layer lines show |
| `quality.holes` | Part of the solid areas that has no plastic |
| `strength.score` | 0.7 · `bond` · `stiffness` + 0.3 · `weakest` |
| `strength.stiffness`, `stiffness_xyz` | Stiffness against bending, compared with a solid part of the same shape |
| `strength.bond` | Bond between layers: thick layers are pressed together less |
| `strength.weakest`, `weakest_z` | Plastic in the weakest layer, and its height |

`scores.losses` shows what the risks below take from the scores: `strings`, `sag` and `holes` (0 is best) and `strength` (a factor, 1 is best).

### The risks of `gbench`

A risk is a possible problem. It never becomes a `fail` and never changes the exit code. `risks` is always in the JSON.

| Risk | Finds | Confidence |
|---|---|---|
| R1 stringing | The nozzle moves through open air without a retraction, or for a long time | medium or low |
| R3 time between layers | A layer is shorter than the cooling time of its filament | medium |
| R4 weak bonds | A layer touches the layer below on less than half of the solid area. It never changes a score | low |
| R5 curl and sag | A long bridge, or a free overhang | low |
| R6 incorrect fan speed | The fan speed is not that of the reference, or it is slower than the filament profile permits | high or medium |
| R7 print becomes loose | A tall object on a small foot | low |
| R9 moisture | A filament that was in air of more than 50% humidity. Wet plastic makes a weaker part | medium or low |

R2 (blobs) and R8 (warping) are only in the `accurate` mode. Each risk has `risk`, `name`, `count`, `new` and the
first 20 `findings`. A finding has `kind`, `confidence`, `line`, `layer`, `to_layer`, `time_s`, `position`, `model_position`, `object`,
`filament`, `value`, `limit`, `unit` and `in_reference`: true if the reference has the same problem, false if it does not, null if
nothing was compared. `new` counts the ones that the reference does not have.

`materials/` has one file for each material with its effects (`moisture`, `stringing`, `layer_bond`, `shrinkage`, `sag`, `heat`) and their sources.
An effect is `on`, `off` or `like <material>`. `off` does not change a score. `like` uses the data of the other material, with low
confidence. `materials` in the JSON shows for each filament the file, the `humidity`, its source, and the state of each effect.

`printers/` has one file for each type of printer: print volume, clearances, speeds, hot ends, heating, enclosure, plates and the names
of its profiles, each group with its source. `gbench` and `gopt` take the printer from the G-code (`printer_model`), the Python scripts
take it from `[printer] model` in `config.toml`. A printer without a file is an error.
The settings in the G-code can make a limit of the printer stricter, never looser; `warnings` in the report names each difference. To add a printer, write its file and add the
file to `FILES` in `verifier/src/printers.rs`.

| Option | Meaning |
|---|---|
| `--rh [N=]VALUE` | Humidity (%) for filament N (from 1) or for all; also `dry`, `normal` or `wet` |
| `--ams-rh [N=]VALUE` | The same, as the AMS measured it. `--rh` comes first |
| `--effect [N=]NAME=STATE` | Changes one effect for this run: `--effect 2=moisture=off`, `--effect "sag=like Bambu ABS"` |

### The `accurate` mode

`python3 scripts/simulate.py FILE [options]` calculates the heat flow in a sliced print (.gcode or .gcode.3mf) with small cubes
(voxels). It finds small areas that stay too soft. Then it calculates how the plastic moves, and the pressure in the nozzle. Everything else in the report is the same as without it. It changes no score and
no exit code. First it shows the estimated run time for each voxel size. Then it uses voxels of 0.2 mm, or the smallest larger ones
that are fast enough. The estimate is for the heat only: the movement usually adds 2 to 40 s.

| Option | Meaning |
|---|---|
| `--estimate` | Only the estimate. It does not start the calculation |
| `--here` | A person permits it on this computer, with 2 cores at most. Without it, the mode runs only in CI |
| `--minutes N` | Time limit. Default: `minutes` in the section `[simulator]` of `config.toml`, or 30 |
| `--voxel MM` | Voxel size, 0.1 to 0.5 |
| `--chamber C` | Air temperature in the printer. Default: calculated from the plate, the room and the chamber fan, with a warning |
| `--room C` | Temperature around the printer. Default 23 |
| `--without STEPS` | Do not calculate `shrinkage`, `gravity`, `force` or `pressure` (with commas between them) |
| `--plate N` | The plate of a .3mf file |
| `--ref FILE`, `--rh`, `--effect` | As for `gbench` |
| `--json FILE` | Writes the full report |
| `--page FILE.html` | Writes one HTML file that shows the simulation to a person: refer to "The page" below |

Exit: 0 done, 1 a hard check failed, 2 it could not start or it stopped at the limit. Each real run time goes to
`runs/simulator/times.jsonl` and makes the next estimates better. Never run a private model in the public CI: use `--here`.

`gbench` has the same options, and `--accurate` to start the calculation, `--cores N`, and `--speed N` (million voxels for each second
and core, for the estimate). `--estimate` writes `estimate` to the JSON, `--accurate` writes `heat`:

| Field of `heat` | Meaning |
|---|---|
| `voxel_mm`, `step_s`, `steps`, `work` | How fine the calculation was; `work` in million voxels |
| `chamber_c`, `chamber_range_c`, `chamber_source` | Air temperature: mean, lowest and highest; `option` or `calculated` |
| `filament`, `data` | The filament with the most plastic. Its heat data is used for all the plastic |
| `below_mean_c`, `below_hottest_c` | Temperature of the plastic when the next layer goes on it: mean, and the hottest layer |
| `soft_c` | The limit: the glass temperature or the plate temperature, the higher one, plus 10 °C |
| `bond` | Time that the bond between two layers stays above the glass temperature: `median_s`, `p10_s`, and the shortest layer. Only a value, not a risk. It is not reliable if the plate is almost as hot as the glass temperature |
| `risks`, `count` | R3 `soft_layer`, medium confidence. `in_fast`: the `fast` mode found a short layer there too |
| `only_fast` | Short layers of the `fast` mode that the heat calculation does not confirm (first and last layer) |

`--accurate` also writes `shape`, the movement of the plastic. It is null if the effect `shrinkage` is off for the filament. All its
risks have low confidence, and they never make a check fail.

| Field of `shape` | Meaning |
|---|---|
| `filament`, `without`, `work`, `warnings` | The filament of the data, the steps that were off, million blocks of work |
| `warp` | Shrinkage of the full part: tension at the plate and bond (MPa), loose area and area on the plate (mm²), `lift_mm`, and `lost_at_mm`: the height of the plastic when more than half of the area was loose. The calculation stops there, so `lift_mm` is then a lower limit |
| `curl` | The worst overhangs: how much the edge goes up, and the limit (half of the layer height) |
| `sag` | Beads without support: length, temperature and sag |
| `force` | `hits`: moves that touch plastic that moved up. `most_n`: largest force. `feet`: the side force that each foot holds |
| `risks`, `count` | R5 `curl`, `sag`; R7 `nozzle_pushes_print_loose`, `shrinkage_pulls_print_loose`; R8 `lifts_from_plate`, `nozzle_hits_moved_plastic`, `toolhead_hits_moved_plastic` |

`--accurate` also writes `pressure`: how uneven the visible walls can be if the pressure factor (K of `M900`) of the printer is wrong by 33%.
Nobody knows the real error, so it shows where to look, not that there is a defect. All its risks have low confidence.

| Field of `pressure` | Meaning |
|---|---|
| `factor_s`, `factor_source`, `error` | The pressure factor (s), from the G-code (`gcode`) or Bambu's value for the `nozzle`, and its error |
| `wall_mm`, `uneven` | Length of the visible walls, and the part of it (0 to 1) that moves more than the limit of 0.05 mm |
| `most_out_mm`, `most_in_mm` | How far the surface of a wall moves at most |
| `leak_mm3` | Plastic that comes out in open air between visible walls. 0 if the effect `stringing` is off |
| `risks`, `count` | R2 `line_too_wide` (a blob), `line_too_thin`; R1 `leak_in_open_air` (thickness of the string). `in_fast`: the `fast` mode gives R1 there too |

#### The page

`python3 scripts/simulate.py FILE --here --page prints/NAME/simulation.html` writes one file. Open it in a browser. It needs no server, no
internet and no installation. It shows:

- The print in 3D, in four colour modes: temperature, movement (true size, or 10 or 50 times), uneven walls, and filament.
- A slider for the layer, a slider for the moment in the layer, and Play.
- The list of checks and risks. A button goes to the place of each risk.
- A chart of the largest value in each layer, with the limit.

**The page contains the form of the model.** Keep the page of a private model in `prints/`, and do not send it to a public place.

`gbench --accurate --view FILE` writes the data of the page: one line of JSON, then one block of binary data for each column.

## “No route to host” on macOS

Check **System Settings > Privacy & Security > Local Network** for the app running the command
(for example, ChatGPT or Terminal). Bambu Studio has its own permission. Run `python3 scripts/printer.py --json`
again and check that `source` says `printer`. A value of `config.toml` means the slots came from saved settings.
If access is already enabled, check the printer's network connection, and whether its saved address is still right (below).

## The printer's access code (macOS keychain)

Stored as service `gcode-optimizer`, account `printer-access-code`. Is it set? This does not show the code (exit 0 = set, 44 = missing):

```bash
security find-generic-password -s gcode-optimizer -a printer-access-code >/dev/null 2>&1; echo $?
```

If it is missing or the printer refuses it, ask the user to run this in their own Terminal. It asks for the code, which is on the printer's
screen under Settings > WLAN. `-U` replaces an old code.

```bash
security add-generic-password -U -s gcode-optimizer -a printer-access-code -w
```

LLMs: never ask for the code in chat, type it, print it or write it to a file. Without it the tool still works, from `[loaded]` in `config.toml`.

## The printer's address (macOS keychain)

Stored as service `gcode-optimizer`, account `printer-address`, so it is in no file. `scripts/printer.py` saves it by itself
when it finds the printer. If the printer is not found and nothing is saved, running `scripts/printer.py` in a terminal asks
for it, and the report's `setup` gives the user this command. It also replaces an address that has changed:

```bash
security add-generic-password -U -s gcode-optimizer -a printer-address -w
```

## design.py: script to checked 3MF

`uv run --project cad cad/design.py MODEL.py [options]`. `uv` (`brew install uv`) installs Python 3.12 and the packages in
`cad/.venv` (about 450 MB). `./dev new` and `./dev setup` do this too. Add a package with `uv add --project cad NAME`.
MODEL.py is a build123d script. Copy `cad/template.py` to `projects/` and see `.agents/skills/design-3d-model/SKILL.md`.

| Option | Meaning |
|---|---|
| `--set NAME=VALUE` | Another value for a parameter; more than one is possible |
| `--out DIR` | Output folder (the folder of MODEL.py) |
| `--hotend MM` | Hot end for the thinnest wall. Default: the loaded one |
| `--no-pictures` | Checks and 3MF only |

It writes `NAME.3mf` and `NAME.png`. The file is `NAME_draft.3mf` while a parameter is a `guess()`.
Exit 0: all checks passed. 1: a check failed, no 3MF. 2: wrong options or a broken script.

## Other commands

| Command | What it does |
|---|---|
| `scripts/printer.py [--json] [--save]` | What is loaded; `unknown` lists the slots that only the user can name. `--save` writes the Bambu spools and empty slots to `[loaded]`. Only reads the printer |
| `scripts/config.py` | Shows `[loaded]` and the inventory with its ids |
| `scripts/config.py loaded hotend=0.4 A4=pla-jade-white` | Records a swap the user made |
| `scripts/look.py LEFT [RIGHT] [--out DIR] [--crop X,Y,W,H] [--spots N] [--plate N]` | Draws one print or compares two; says how much detail is missing |
| `scripts/measure.py PRINT... [--box=X0,Y0,Z0,X1,Y1,Z1] [--gap MM] [--plate N]` | Measures pins, walls and gaps in the G-code; compares a full part with a fit test that was good |
| `scripts/lock.py save PRINT LOCK.json [--region PLACE] [--plate N]` | Saves the settings that decide a fit, for `--region`. If PRINT has regions, `--region` picks one. `show LOCK.json` prints them. `compare PRINT PRINT --region PLACE [--region PLACE]` shows what is different in a region |
| `scripts/make_print.py PROJECT.3mf OUT.gcode.3mf [--plate N] [--gopt "ARGS"] [--tip MM] [--strict]` | Slice, reorder, check, package with the project's own settings |
| `scripts/represet.py PROJECT.3mf MACHINE PROCESS FILAMENT` | Prints the overrides that move a project to other presets |
| `scripts/sweep.py PROJECT.3mf OUTDIR VARIANTS.json --limits REF [--ref NAME] [--flag k=v]` | Slices and times many variants; `--limits self` uses each one's own |
| `scripts/compare.py PRINT ... [--only NAMES] [--skip NAMES] [--want …] [--plate N] [--record FILE] [--list]` | Finds which algorithms make a print better: each alone, then the good ones together, all with the hard checks. PRINT is a project (it is sliced, without a prime tower) or sliced G-code (nothing is sliced; only the G-code algorithms). `--list` shows the algorithms. Adds each result to `runs/algorithms.jsonl`. Exit 0 all compared, 2 one print could not be |
| `scripts/testparts.py [--out DIR] [--only NAME]` | Writes the test parts for the risk checks as STL: see [TEST_PARTS.md](TEST_PARTS.md) |
| `scripts/simulate.py FILE [--estimate] [--here]` | The `accurate` mode: refer to the section above |
| `scripts/calibrate.py DIR ...` | `gbench` against Bambu's times. `scripts/polysonic.py` writes the PolySonic presets |
| `scripts/bambu_hook.py FILE.gcode` | Reorders in place; Bambu Studio calls it (docs/WORKFLOW.md) |
| `verifier/target/release/gbench FILE.gcode [--ref F] [--limits F] [--model M] [--flag NAME=V] [--ref-cache F] [--save-grid F] [--raster] [--cell MM] [--tip MM] [--rh V] [--ams-rh V] [--effect E] [--png F] [--json F] [--brief] [--m73 OUT]` | Times and checks (see above). `--save-grid` keeps the drawn print for a later `--ref-cache`. Exit 0 no check failed, 1 a check failed, 2 the file could not be examined |
| `verifier/target/release/gopt IN.gcode OUT.gcode [--first N] [--tol MM] [--tip MM] [--max-rise MM] [--smart-hop] [--keep-order] [--dry]` | Reorders. `--keep-order` keeps the slicer's order and filament changes: with `--smart-hop`, only unnecessary lifts go. Exit 0 written, 1 no schedule, 2 not supported, 3 nothing to gain |
| `python3 tests/run.py --quick` | The cheap tests. Nothing is sliced |
| `python3 tests/run.py [NAME]` | All tests, or only matching samples. On GitHub only; exit 2 elsewhere, unless the user allows `--yes-the-meat-bag-said-its-ok` |
| `./dev new NAME`, `./dev setup [NAME]` | For a change to this tool: makes a worktree and branch from the latest `main` and runs `setup`. `setup` installs what a worktree needs: the Rust tools and the packages of `cad/` (needs `cargo` and `uv`) |
| `./dev list` | Each worktree: commits, uncommitted files, result on GitHub |
| `./dev test [NAME]` | `setup`, then the cheap tests of a worktree |
| `./dev ci [NAME] [--only quick\|SAMPLE] [--again]` | Pushes the branch and waits for the full suite, or for one part of it. `--again` repeats a run that has a result |
| `./dev merge [NAME] [--keep]` | Rebases if necessary, waits for the tests, merges into `main`, updates the main checkout and cleans. `--keep` does not clean |
| `./dev clean NAME [--force]`, `./dev update` | Removes a merged worktree and its branch. It stops if files that Git ignores, such as `runs/`, are in the worktree: `--force` deletes them too. It never deletes a commit that is not in `main`, or a change that is in no commit. `update` brings the main checkout to the latest `main`. All `./dev` commands: exit 0 done, 1 stopped (the last line says why), 2 wrong use |
| `./dev job [NAME] [--send FILE ...] [--private] [--machines N] [--minutes N] [--no-wait] -- COMMAND` | Runs a command on GitHub's machines and gets its results into `runs/jobs/`. Not a test. Everything is public, except with `--private`: `.agents/skills/run-remote-job/SKILL.md` |
| `./dev job --get RUN` | Waits for a job that is started, gets its results and removes its branch |
| `./dev examine [NAME] FILE [--accurate] [--private] [--here] [--ref OLD] [--plate N] [--minutes N] [--no-wait] [-- OPTIONS]` | Says what is fast, good, strong and risky in one version of a model: one slice, on GitHub. See below |
| `scripts/examine.py FILE --out FOLDER [--accurate] [--here] [--voxel MM] [--plate N] [-- OPTIONS]` | The same work without GitHub; `./dev examine` starts it there. `--compare OLD NEW` shows what changed between two examinations |
| `./dev key [--new\|--replace]` | Says if the key for `--private` is in the keychain and on GitHub, makes it, or replaces it. Never shows it |
| `scripts/anonymize.py IN.3mf\|IN.stl OUT` | A copy of a model without names, texts, pictures and dates. `./dev job --send` does this by itself |
| `gh workflow run tests.yml --ref BRANCH [-f only=all\|quick\|NAME]` | The tests on GitHub, by hand. A push starts them by itself (docs/CI.md) |
| `gh run watch RUN_ID --exit-status`, `gh run view RUN_ID --log-failed` | Waits for a run; shows what failed |

### Examine a model while you design it

```bash
./dev examine projects/MODEL.3mf --accurate --private
```

This is a test of the design. It makes no file to print with. It slices the model one time, with the settings that `autoprint.py` finds in 15 tries for what
`[loaded]` of `config.toml` says **in the last commit**, and not in your changed file. Options after `--` go to `autoprint.py`; they can also choose other parts:
`-- --want strength --use 'hotend=0.4,plate="Engineering Plate"' --filament "Bambu ABS"`. These options are public, also with `--private`. The last one of two equal options applies, so `-- --tries 45` searches longer.

| Option | Effect |
|---|---|
| `--accurate` | Also the `accurate` mode: heat, shrinkage, pressure, and `page.html`. No test print has proved its numbers: compare two versions with it |
| `--private` | Encrypts the model and the results. Necessary for a file that is already sliced, as nothing can clean it |
| `--here` | Does the work on this computer, slowly, and sends nothing. The results go to `runs/examinations/ID` |
| `--ref OLD` | Also says what changed since an older examination. OLD is its folder, such as `runs/jobs/ID`. It is not sent |
| `--plate`, `--minutes`, `--no-wait` | The plate of the project (1); the time limit (60); only start it, then get it with `./dev job --get RUN` |

The results are in `runs/jobs/ID/out-0`: `examination.md` (also shown at the end of the command), `examination.json`, and the slice in `print/`.
With `--accurate` there is also `page.html`: open it in a browser to see the simulation. The command shows its path.
`examine.py` ends with 0 (done), 1 (a hard check failed) or 2 (it could not examine all of it). `./dev examine` then ends with 1.

| Field of `examination.json` | Content |
|---|---|
| `checks` | `result` (`ok` or `fail`) and `failed`: each hard check or limit that failed, with the first place |
| `speed` | `seconds`, `with_heating_seconds`, `layers`, `filament_changes`, `parts_of_the_time` |
| `quality`, `strength`, `colour` | `score` from 0 to 100, as in `report.json`. A slice has no `colour` |
| `setup` | Hot end, layer height, plate, filaments, support |
| `risks` | One entry for each kind: `risk`, `kind`, `from`, `count`, and `worst` (value, limit, unit, confidence, layer, position; `to_layer` if the risk goes on for more layers) |
| `accurate` | Temperatures, tension on the plate, lift of the corners, force on the nozzle, uneven walls, and its own `risks` |
| `error`, `incomplete` | Why there is no result, or why a part of it is missing |

## Environment variables

These values change from one computer to the next. `scripts/environment.py` has the default of each one, for a Mac with Homebrew.

| Variable | Meaning |
|---|---|
| `BAMBU_STUDIO` | The program of Bambu Studio |
| `BAMBU_RESOURCES` | Its folder with profiles and data |
| `BAMBU_CONF` | Its own settings file (`BambuStudio.conf`) |
| `OPTIMIZER_PYTHON` | A Python 3.11 or newer, if the one that starts the script is older |
| `OPTIMIZER_TOOLS` | Folders with `cargo`, `uv` and `gh`, with `:` between them. They come before `PATH` |
| `OPTIMIZER_KEYCHAIN` | The name of our entries in the keychain of the Mac |
| `OPTIMIZER_WORKERS` | How many slicers run at the same time |
