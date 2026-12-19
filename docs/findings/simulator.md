# Simulator

Back to [FINDINGS.md](../FINDINGS.md).

## Hard checks (2026-12-19)

`gbench` does the hard checks C1 to C10 of [SIMULATOR_SPEC.md](../SIMULATOR_SPEC.md). The code is `verifier/src/checks.rs`.
`tests/faults.py` makes a small synthetic print and one fault for each check. It needs no slicer.

- Results with 40 local slices from Bambu Studio: no `fail`. Two had a `baseline`: six infill beads above the largest layer
  height (two infill layers in one bead), and one bead in the air. The same 40 files after `gopt`: no new finding.
- Old experiments with `gopt --tol 0.1` and `0.2` fail C1 4 to 12 times, 0.1 to 0.2 mm deep. The old check did not refuse
  them by exit code.
- Give a file from Bambu Studio as its own reference (`--ref FILE`, the same file). Then a defect that the slicer made in
  C7, C8 or C9 is `baseline`. A collision (C1 to C6) is always a `fail`.
- Three causes of false alarms, now corrected: the nozzle wipe in the start code touches the purge line (C1). Bambu's
  filament change and end code go out of the print volume (C5). After a filament change the `LAYER_HEIGHT` comment can be
  that of the previous feature (C10).
- A bead that Bambu lifts vertically ends its path. Without that rule, C9 did not find a lifted bead.
- C3 uses Bambu's rule for sequential objects: the rods cover the full plate width and 33 mm on each side of the nozzle.
- Cost: 0.9 s and 226 MB for 164,000 moves with a reference. The limits of the specification are 2 s and 500 MB.
- In fault files do not use `G90` or `G91`. `G90` after `M83` makes E absolute, so the fault changes the full print.

## Defects that the checks found in `gopt` (2026-12-19)

- **Too near to higher plastic.** `gopt` let the nozzle go as near as 0.3 mm to a bead path that was already higher. It did not
  count the width of the bead. On GitHub the sign sample failed C1 36 times. The distance is now the nozzle radius, half the bead
  width and 0.25 mm. `gbench` itself adds 0.2 mm, so do not make the 0.25 smaller.
- **Change block from a lower layer.** `gopt` can use a filament change block again at a different position. The block has its
  own `G1 Z`. From a lower layer, that Z was inside plastic that was already printed (0.8 mm deep in the test). `gopt` now
  lifts the nozzle above all plastic.
- **A bead in the air after a lift that was left out.** Bambu Studio can write a travel in two parts. `--smart-hop` left out the
  lift of the first part. When the second part had a lift, `gopt` also left out the move down, so the nozzle printed 0.4 mm too
  high. When the second part had no height of its own, the nozzle went across plastic without a lift. Both are corrected.
- `tests/test_reorder.py` prints two near parts with different filaments. The old `gopt` fails it at gaps of 1.0 to 2.5 mm.
- The time gain on 39 local slices did not change (one slice: 1 s less).

## Scores from the simulated plastic (2026-12-19)

- `quality` and `strength` come from the G-code only, not from slicer settings. [CLI.md](../CLI.md) gives the formulas.
- The order of the local slices is sensible: thin and fast settings have 0.38 strength, the standard settings 0.81.
- A file that `gopt` reordered has the same scores as its slice (6 slices, difference 0.0).
- `holes` is 1.2 to 1.7% on 21 slices. Bridges need their own class, or each bridge counts as a hole.
- Cost with a reference: 0.93 s and 244 MB for 164,000 moves.
- Not checked: a full grid of layer heights (`sweep.py`) with the new scores. It slices on the Mac.
