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
