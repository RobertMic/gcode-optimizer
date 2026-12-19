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
  Now `gopt` looks at all parts of the travel first, and keeps the lift if a later part needs it.
- `tests/test_reorder.py` prints two near parts with different filaments. The old `gopt` fails it at gaps of 1.0 to 2.5 mm.
- The time gain on 39 local slices did not change (one slice: 1 s less).

## Scores from the simulated plastic (2026-12-19)

- `quality` and `strength` come from the G-code only, not from slicer settings. [CLI.md](../CLI.md) gives the formulas.
- The order of the local slices is sensible: thin and fast settings have 0.38 strength, the standard settings 0.81.
- A file that `gopt` reordered has the same scores as its slice (6 slices, difference 0.0).
- `holes` is 1.2 to 1.7% on 21 slices. Bridges need their own class, or each bridge counts as a hole.
- Cost with a reference: 0.93 s and 244 MB for 164,000 moves.
- Not checked: a full grid of layer heights (`sweep.py`) with the new scores. It slices on the Mac.

## Comparison of algorithms (2026-12-19)

`scripts/compare.py` does sections 11.2 and 11.3 of the specification; `scripts/algorithms.py` holds the algorithms.

- Measured with `gbench` on three slices of one flat four-colour card, equal sliders, no failed check, scores for quality and strength unchanged:

  | Slice | Before | `colour-order` | `no-lift` | both |
  |---|---|---|---|---|
  | 0.4 mm hot end, standard settings | 1h02m19s | −186 s | −36 s | −218 s |
  | 0.4 mm hot end, lean settings | 56m13s | −186 s | −36 s | −218 s |
  | 0.2 mm hot end, PolySonic, flow limit 2 mm³/s | 2h36m25s | −464 s | −79 s | −515 s |

- `no-lift` alone (`gopt --keep-order --smart-hop`) saved 14 to 81 s on about 40 slices. Each result passed all checks.
- The two do not add up fully: with fewer filament changes there are fewer lifts to remove.
- `sections_s` of `gbench` already includes the time to heat. Do not add `heating_wait_s` to it. `travel_s` and `retract_wipe_s` count only
  the print section, so section 11.1's activities are: changes + flush, beads, travel + retract, start + end, and the rest.
- Not an algorithm: combined infill (`infill_combination`). Bambu Studio joins layers up to the nozzle diameter: two layers of 0.2 mm
  become one bead of 0.4 mm. The profile permits 0.28 mm (`max_layer_height`), so C8 fails for nearly each layer height (calculated, not sliced).
- The prime tower is off in the unchanged print, because `gopt` cannot move a tower.
- A G-code file can only try the G-code algorithms. The settings algorithms need the project, because Bambu Studio must slice again.
- No algorithm changes the model yet (A2). One that does must show the change to the user (11.2.6).

## Risks and material files (2026-12-19)

`verifier/src/risks.rs` finds R1, R3, R4, R5, R6, R7 and R9. `materials/*.json` has the effects of 11 materials and their sources.

- Only moisture has measured data: PLA and ABS from two studies with another printer and other brands. All other effects are our
  estimates. A test print must confirm them, above all stringing (R1) and sag (R5).
- The moisture of the other materials is `like Bambu PLA Basic` with low confidence. For TPU and PLA-CF this can be wrong.
- 12 local slices from Bambu Studio: R3 one time in each, R4 0 to 1, R5 1 to 3, no R1, R6, R7 or R9. At 50% humidity the strength
  factor is 0.983. `strings` takes 0 to 0.7% of the quality, `sag` 0 to 0.2%, `holes` 1.8%.
- 6 of them after `gopt --smart-hop`, against the slicer's file: no new R1, R3, R5, R6 or R7.
- Synthetic prints: without retraction `strings` goes from 0.003 to 0.033. A bridge of 5 mm gives no R5, one of 20 mm does.
- The AMS of this printer sends only `humidity`, a level from 1 to 5, and no `humidity_raw` (%). We do not change a level into a
  percentage, because we have no source for it. So without `--humidity`, this printer always gets 50% and a warning.
- R4 compares the contact with the solid area between two layers. So it finds sparse infill, not a narrow neck of the model.
- R4 does not change a score: one study of PLA found no effect of the layer time on the bond.
- R6 needs a reference with the same settings for high confidence. Without one it only knows the lowest speed of the profile.
- Cost with risks and a reference: 1.03 to 1.08 s and 262 MB for 160,000 moves.
- Not checked: how Bambu Studio labels a brim for R7, and `autoprint.py` with a wet spool on a real slice.

## Record of scores (2026-12-19)

- `tests/test_scores.py` compares nine synthetic prints with `tests/scores.json`. How to update it: [CI.md](../CI.md).
- Measured: with a `gopt` that does not reorder and does not remove lifts, the test fails for the two prints with two filaments
  and for the separate walls (time). So the test finds a lost gain.
- The start section takes 98 s in each print. It hides a change in a short print (30 to 70 s), so the record leaves it out.
- The limit of 2% is for each value alone. Many small losses in sequence can pass. Read the diff of the record for that.
- **`--smart-hop` lost time (corrected).** Bambu Studio writes one lift during the travel. If only the second part of the travel
  needed the lift, `gopt` left it out of the first part and then added a separate vertical move. The print "lifts" became 0.15 s
  slower for 10 travels. `gopt` now keeps the slicer's lift if a later part of the travel needs it. Three slices of real prints
  give the same time and the same number of removed lifts as before, so this travel is rare.
- **`--smart-hop` can lose time.** Bambu Studio writes one lift during the travel. If only the second part of the travel needs the
  lift, `gopt` leaves it out of the first part and then adds a separate vertical move. The print "lifts" became 0.15 s slower for 10
  travels (measured). The plastic is the same. Possible solution: keep the slicer's lift if a later part of the travel needs it.

## Heat calculation, step 6 of the `accurate` mode (2026-12-19)

`verifier/src/heat.rs` puts each bead into voxels with the nozzle temperature and calculates the heat flow. `scripts/simulate.py` starts it.

- The numbers agree with formulas: a cooling body, a slab (Fourier series, also the energy balance), and blocks against small voxels.
- **Comparison with a measurement.** Seppala and Migler (https://pmc.ncbi.nlm.nih.gov/articles/PMC5695713) measured an ABS wall with
  one bead. The bond at the top stays above the glass temperature for 1 to 2 s, and two layers below stay under 100 °C. Our wall with 10 s
  between two layers: 1.4 s and a mean of 71 °C. The comparison is loose: the text does not give the time between layers, the air temperature or a fan.
- Heat flow to still air: 10 W/(m²·K) does not agree with that wall (4 to 11 s). 30 to 60 does. We use 35 near the top and 20 below, because a
  hand calculation gives about 25 for the air along a 2 mm wall and 12 for radiation. With the fan: 72, from a study of PLA.
- A PLA tower of 5 × 5 mm stays at 153 to 160 °C below the nozzle, for voxels of 0.1 to 0.4 mm. A tower of 12 mm: 89 °C. A normal part: 55 °C.
- The limit for `soft_layer` is the glass temperature or the plate temperature, the higher one, plus 10 °C. The 10 °C is our estimate. Without the
  plate temperature, the first layers on a warm plate would always be a finding.
- Local slices: the mean below is 32 to 37 °C, the hottest layer 41 to 51 °C. No soft layers. The `fast` finding for the small last layers
  (1.8 to 2.0 s) is never confirmed: the limit of 4 s is the cooling time of the filament profile, and a few short layers do not heat the part.
- The time above the glass temperature is not stable if the plate is almost that hot (PLA on 55 °C, ABS on 110 °C). So it is only a value.
- Mistake that we corrected: the voxel "below" also had plastic of the new layer, and the result changed with the voxel size. Now we read the
  highest voxel that the new bead does not touch.
- Speed: about 730 million voxels for each second and core on the Mac. 0.2 mm is the usual size. 0.1 mm takes about 30 times longer.
- Limits of the model: all plastic has the heat data of the filament with the most plastic. Flow, shrinkage, the heat of the nozzle itself and the
  real air flow of the fan are not in it.
