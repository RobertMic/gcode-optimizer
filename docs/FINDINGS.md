# What we found out

**Add new entries to the right topic file in `docs/findings/`** (and update this index if you add a topic or change `To do next`): what, how you know (measured, read in Bambu's files, seen in the app), the date. Include what did not work. Correct entries that turn out wrong. No names, addresses, serial numbers or codes. Entries are from 2026-12-13 to 2026-12-18 unless dated.
The first experiments are in README.md; the planned simulator is in docs/SIMULATOR_SPEC.md.

## To do next (2026-12-19)

- Simulator: version 1 is complete (steps 1 to 5 of the spec). Not done yet:
  - Slice a full grid with `sweep.py` and look at a print with the new scores. Both slice on the Mac, so ask the user first.
  - Print one part with a risk R1 or R5 to see if the limits agree with reality.
  - Decide if the `accurate` mode (steps 6 to 10) is worth the work.
- `gopt --smart-hop` can make a travel 0.015 s slower when only its second part needs the lift ([Simulator](findings/simulator.md)).

- Keep new working models in `projects/`. Promote only cases worth repeating to `tests/samples/`.
- Test plate names and temperature mappings against the installed Bambu slicer. The config parser
  already validates plate names against its own list and requires the loaded plate to be in inventory.
  Sample slices use test fixtures. A small X1C slice with distinct plate temperatures could verify
  that the slicer uses the requested plate and selects its temperature.
- `detail_kept` now localizes changed outlines and boundaries. It can still miss lost strokes. Compare
  contiguous strokes as `look.py` does before treating the score as a legibility test.
- Extend the scan to individual plates and object-level support overrides. A straight vertical path is
  only a first estimate. Test bridge spans and removal access separately. Physical fit remains unverified.
- CI ideas are in [CI.md](CI.md).
- Optional: the three levels of a sample slice the same stock, reference and filament-share files again (5 of 24
  slicer runs per level). Sharing them would save slicer time, which is now the largest part.

## Topics

- [Bambu Studio (02.08)](findings/bambu-studio.md) — Slicer quirks, CLI limits, and project files.
- [Choosing](findings/choosing.md) — Colour rules, spool selection, and score ranking.
- [Preparing functional parts](findings/functional-parts.md) — Support scans, solid presets, and detail checks.
- [Limits](findings/limits.md) — Machine speeds, flow limits, and nozzle rules.
- [Printer](findings/printer.md) — Local network hints, MQTT status, and keychain access.
- [Private data](findings/private-data.md) — Git-ignored folders, sample redaction, and keychain storage.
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
