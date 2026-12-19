# Test time (measured 2026-12-18)

Back to [FINDINGS.md](../FINDINGS.md).

- The full suite took about 4.5 minutes with 4 jobs at once. Slowest: sample sign 273 s, boarding pass 238 s,
  cup 171 s, swapping parts 71 s, unusual input 66 s. All other files took 15 s or less.
- One boarding pass run alone (quality, 18 settings) took 49 s: the Bambu slicer 24 runs of 2.1 s, `gbench` 61 runs
  of 1.0 s, `gopt` 19 runs with 2 s in total. Runs overlap.
- Why 61 `gbench` runs: 19 reordered files × 2 (before and after `gopt`), 18 look comparisons, 3 stock files,
  1 reference, 1 filament share. Each run has its own purpose. But the run after `gopt` drew the slicer's
  print again, which the run before it had already drawn. Now `--save-grid` keeps that drawing and `--ref-cache`
  reads it. All checks stay.
- `gopt` spent its time on the sign in the search for nearby beads. Dense cells with runs of points replaced the hash
  map: 1.46 s to 0.32 s for one file. `gbench` calculated a logarithm for each drawn cell. It now remembers the last
  histogram bin: 1.24 s to 0.88 s for one file.
- Proof: old and new tools ran on 36 sliced settings of the sign and the boarding pass (0.2, 0.4 and 0.6 mm). The
  G-code, the reports and the comparison text are the same, byte for byte.
- One quality run alone, before and after: sign 59.8 s to 21.2 s, boarding pass 53.3 s to 40.7 s. The cup took
  37.6 s; its 43.8 s before was measured with another run active, so do not compare them directly.
- Did not help: a `cells_within` without branches (0.2 mm files became slower, 1.22 s to 1.60 s or more), and
  link-time optimization (no useful gain). Python uses only 0.5 to 1.5 s of processor time per run, so nothing there is
  worth a move to Rust.
- The Bambu slicer does not give the same G-code each time for the boarding pass. The same settings gave 4083, 4085
  and 4092 s. Compare the tools on one saved sliced file, not on two full runs.
