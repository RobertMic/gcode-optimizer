# What we found out

**Add new entries to the right topic file in `docs/findings/`** (and update this index if you add a topic or change `To do next`): what, how you know (measured, read in Bambu's files, seen in the app), the date. Include what did not work. Correct entries that turn out wrong. No names, addresses, serial numbers or codes. Entries are from 2026-12-13 to 2026-12-18 unless dated.
The first experiments are in README.md; the specification of the simulator is docs/SIMULATOR_SPEC.md. What protects the simulator from errors: [CI.md](CI.md), "What protects what".

## To do next (2026-12-20)

- Different settings for parts of a model: [REGIONS_SPEC.md](REGIONS_SPEC.md) has the agreed plan. Section 10 shows the stages and what is built.
  Stage 1 (the lock) is in `main` and looked at in the G-code. It needs one real test: print a part with `--lock`, and compare the fit.
- Simulator: version 1 is complete (steps 1 to 5 of the spec). Not done yet:
  - Slice a full grid with `sweep.py` and look at a print with the new scores. Both slice on the Mac, so ask the user first.
  - Print one part with a risk R1 or R5 to see if the limits agree with reality.
  - **The `accurate` mode is a first iteration. Experiments on the printer must prove it or correct it.** All steps of the spec are done except step 9.
    Until then its limits are estimates: use it to compare versions of a model, not as a proof that a part is good.
    Step 9: the parts and the predictions are ready in [TEST_PARTS.md](TEST_PARTS.md), but only the user can print them. The user will not print ABS for a while (2026-12-20), and PLA waits
    for a new plate. Put the measurements in its table, then correct the limits.
  - Do not change a limit (`LIFT`, the soft layer, the sag) without a measurement of a test part.
  - The lift of thin cards still changes with the size of the blocks ([Simulator](findings/simulator.md)). Find a better block for thin parts.
  - The chamber model agrees with one ABS print without the chamber fan. Compare a PLA print with the chamber fan and a print of more than two hours, and measure the room.
  - Pressure: step 9 needs a part that shows blobs and strings, with a photo. The limits (0.05 mm) and the error of the factor (33%) are estimates.
  - Lift by plate: print the same thin PLA card on two plates and measure the corners. Then the bond can be a value of the plate and the filament, not only of the filament.
- **Idea of the user, parked (2026-12-19): the final shape as a 3D model.** Shrinkage matters for parts that must fit, such as a 10 mm pin in ABS. `accurate` should
  write the part in its final state, after cooling, as a 3D model (for example STL or 3MF) and give it to the LLM. The LLM then measures what it needs. Do not write
  fixed checks for pins or holes. A warning about shrinkage can come from the same result. What we know now:
  - The solver already moves the plastic in all directions, but the report has only the movement up. It stops when the print is complete, so cooling to the room
    and the release from the plate are missing. The voxels (0.4 mm) are coarse: move the walls of the G-code with the solution, do not make the model from the voxels.
  - First estimate, free shrinkage from the glass temperature to 23 °C: ABS 0.75%, PLA 0.3%. On 10 mm, the line width, the flow (step 8) and the first layer can matter as much.
  - Bambu Studio has `filament_shrink` for each filament. The installed profiles leave it at 100%, so nothing corrects for ABS.
  - It needs one measured ABS part: a bar of 100 mm, pins and holes.
- Make the optimizer choose speeds from the flow limit of the filament. `settings()` in `scripts/tradeoff.py` uses fixed
  speeds (300 mm/s for inner walls and infill) and knows only the machine limit. Limit each speed to
  `filament_max_volumetric_speed` / bead area (layer height and line width), for the slowest filament that prints. Then:
  report the real speeds, do not slice candidates that differ only above the limit, and calculate the `finish` part of
  `quality()` from the real outer wall speed. Details: [Limits](findings/limits.md).
- One entry point for slicing (the user agreed on 2026-12-20, to do later). `autoprint.py` is that entry point: the caller gives a model and
  the priorities, and must not need to know about Bambu's slicer, the search or `gopt`. In one session the LLM still had to do
  these by hand. Do them in this order:
  1. Spools (the user's rules, 2026-12-20). Trust the printer only for a Bambu spool with an RFID tag, because only the tag proves what is in the slot.
     Each other report is a setting that a person selected: treat the slot as unknown, also if it has a name such as PolyLite or Generic PLA.
     `[loaded]` in config.toml is an overlay that says what the unknown spools are:

     | The slot | config.toml says | Use |
     |---|---|---|
     | Has a Bambu tag | Something else | The printer. config.toml is wrong: say so. |
     | No tag (unknown) | A spool of another brand | config.toml, without `--use`. Example: A4 reports PolyLite, clear, and holds `polysonic-white`. |
     | No tag (unknown) | A Bambu spool | Nothing. config.toml is wrong, because a Bambu spool has a tag: say so. |

     - Not built. Now `printer.loaded` trusts each slot that has a name, and believes config.toml in row 3.
     - How to see the tag: `tag_uid` is not all zeros ([printer](findings/printer.md)). `slots()` must pass on yes or no, never the number, which is private.
     - To decide: what to do for an unknown slot without an entry in config.toml (proposal: ask the user), and what `[loaded]` does when the
       printer is off (now it is the fallback).
     - Silk Gold has a tag and reports #FFC600, not #E5B03D. That is an error in the match with the inventory, not a job for the overlay.

     Find spools with a special look by colour: gray gave olive ABS, not the gray Sparkle
     ([choosing](findings/choosing.md)).
  2. Copies: an option such as `--copies 4`, or one copy for each colour. Now it needs a second model script.
     Each copy must be its own object. `fresh_project` makes one object of all parts, so Bambu Studio printed all five brims in one colour
     (2026-12-20). A project with one object for each copy gave each brim its own colour. `gopt` and `gbench` accept it.
     `--colours any` does not keep the number for each colour: 1 gray and 2 gold became 2 gray and 1 gold. Name the colours with
     `--colours '#E5B03D,#FFFFFF'`: gold and white then went to Silk Gold and PolySonic. Gray with Sparkle in one list is not tested.
  3. Plate: when the filament may not go on the loaded plate, stop with a clear warning that names the plate to put on. The LLM must tell the user,
     who changes it by hand. Now the slicer fails with "Engineering Plate does not support filament 1". Never change the plate
     silently. Do not store damaged areas of a plate in config.toml: the user does not want it, because damage is not common.
  4. Opening: `--open` reports which Bambu Studio process and window title has the file ([Bambu Studio](findings/bambu-studio.md)).
     Also give the filaments in the file the numbers of their AMS slots. The file had gold as 1 and white as 2, the user read "2" as slot A2, but the white
     spool was in A4 ([Bambu Studio](findings/bambu-studio.md)).
  5. Name: a clearer command, such as `./slice`. Describe `gopt` in the docs as an internal step: it only reorders the colours of finished G-code.
- Keep new working models in `projects/`. Promote only cases worth repeating to `tests/samples/`.
- Print a part with a bridge and a part with support on the model. The bridge span and the removal estimate come
  from the shape only. Physical fit also remains unverified.
- Designing models: both fit tests are printed and good. The full part is sliced. Record how it prints, and if vibration loosens the pins.
- Make `--keep layer_height` work on a `_project.3mf` that the tool wrote for the 0.6 hot end
  ([designing models](findings/designing-models.md)).
- CI ideas are in [CI.md](CI.md).

## Topics

- [Bambu Studio (02.08)](findings/bambu-studio.md) — Slicer quirks, CLI limits, and project files.
- [Choosing](findings/choosing.md) — Colour rules, spool selection, and score ranking.
- [Preparing functional parts](findings/functional-parts.md) — Support scans, solid presets, and detail checks.
- [Designing models](findings/designing-models.md) — Scripts in build123d, checks, and other CAD tools.
- [Joints](findings/joints.md) — Strength of joints between two parts of one print, from published studies.
- [Limits](findings/limits.md) — Machine speeds, flow limits, and nozzle rules.
- [Printer](findings/printer.md) — Local network hints, MQTT status, and keychain access.
- [Private data](findings/private-data.md) — Git-ignored folders, sample redaction, and keychain storage.
- [Remote jobs](findings/remote-jobs.md) — Heavy work on GitHub: options, measurements, and what is not tried.
- [Simulator](findings/simulator.md) — Hard checks, scores, false alarms, and fault files.
- [Small details on a wider hot end](findings/small-details.md) — Line widths, minimum bead width, and legibility.
- [Test time](findings/test-time.md) — Suite timings, tool speedups, and slicer variance.
- [Time and reordering](findings/time-and-reordering.md) — Flow limits, colour change costs, and collisions.
- [Workflow](findings/workflow.md) — Two-model delegation and local project handling.
- [CI](CI.md) — GitHub test runs and Linux slicer results.

## Old files

`tools/` and `result.json` are leftovers of the first attempts. Nothing uses them.

## CI (2026-12-18)

Everything about CI, also the Linux results, is in [CI.md](CI.md).
