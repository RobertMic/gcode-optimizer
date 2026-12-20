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

## Air in the chamber (2026-12-19)

- The G-code controls the chamber fan. Bambu's PLA profiles write `M106 P3 S200` for a plate above 55 °C, `S150` above 50, `S50` above 45,
  and then `M142 P1 R35 S40`. In the installed Bambu Studio, 22 X1C profiles have M142, 14 have only `M106 P3`, 50 (ABS, PETG, PA and others) have neither.
- Bambu does not document M142. Users think that the fan starts at R (35 °C) and is at 100% at S (40 °C)
  (https://forum.bambulab.com/t/m142-p1-r35-s40-gcode-explained-x1c-chamber-fan-behavior/130187). Nobody there tested it.
- Values that users measured, door closed: plate 55 °C: 35 to 40 °C (https://forum.bambulab.com/t/chamber-temp-for-printing-pla/126221);
  plate 100: 50 °C; plate 110: 50 to 55 °C (https://forum.bambulab.com/t/best-practices-for-thermal-insulation-maximum-chamber-temperature/3150).
- Our model: the final temperature is room + (0.3 · (plate − room) + 7) / (1 + 3 · fan). We fitted it to these values. The air goes to the mean of this
  temperature and the temperature of the walls, with a time constant of 600 s / (1 + 3 · fan). The walls and the frame follow in 3600 s. All start at the room temperature.
- **One print on our printer (2026-12-19).** ABS on the Engineering Plate, plate 90 °C, chamber fan 0, aux fan 40% for the first 4 minutes, 41 minutes. The status each minute
  (whole degrees):

  | Minute | 0 | 6 | 12 | 18 | 24 | 30 | 39 |
  |---|---|---|---|---|---|---|---|
  | Chamber (°C) | 28 | 33 | 36 | 38 | 39 | 40 | 41 |

  The first model had one time constant (1200 s) and gave 45 °C at 30 minutes and 47 °C at the end: up to 6 °C too warm during the print.
  One time constant cannot fit both this print (it seems to stop at 42 °C) and the users' 50 °C at a plate of 100 °C. A slow second mass, the walls and the frame, can.
  Now the calculation stays within 1.5 °C of this print, and the final temperatures did not change. `chamber_like_our_print` in `heat.rs` checks it.
- 28 minutes after the end the chamber was still at 34 °C, with the plate at 43 °C. The model does not calculate the cooling after a print.
- Uncertain: it is one print. We did not measure the room (we assumed 23 °C) or how warm the walls were at the start. Other times fit almost as well, such as
  400 s and 3600 s. Nothing here tests the chamber fan or a long print. `--chamber` replaces the calculation.
- Effect of the first model on five local slices: the mean air is 29 to 32 °C (before: 28, constant). No new risk R3. Not calculated again with the second model.
- Not in the model: the aux fan, an open door or lid.

## Movement of the plastic, step 7 of the `accurate` mode (2026-12-19)

`verifier/src/solid.rs` is the solver (blocks with 8 corners, elastic). `verifier/src/shape.rs` uses it for shrinkage, gravity and force.
All its results have low confidence: no print of ours has confirmed them.

- **Shrinkage.** The part is at most 8000 blocks in 24 groups by time. Each group shrinks from the glass temperature. The bond to the plate breaks
  where the tension is too high. Small blocks calculate the worst overhangs again.
- **Gravity.** A bead of a bridge is a beam that becomes stiff when it cools. Only real bridges count, not the free edge of an overhang.
- **Force.** The plastic in the height map goes up by the movement, and then C1 and C2 look again. A hit is a risk, not a `fail` (spec 7.2).
- The solver agrees with formulas: a bent beam, free shrinkage without stress, the curl of two layers.
- Data of PLA: Farh and Gribniak, Materials 18 (2025) 4537 (expansion, stiffness and strength by temperature). Bambu's data sheet of PLA Basic V2.0
  confirms a glass temperature of 60 °C. Its stiffness is higher (2680 MPa in X-Y), but after annealing.
- **Bond to the plate.** We calculated the cylinder test of Snapp and others (https://par.nsf.gov/servlets/purl/10291472) with our solver. The measured forces
  give 0.99 MPa at 30 °C, 0.79 at 40, 0.95 at 50, 1.81 at 60, 2.49 at 70 and 1.78 at 80. The files use 0.9 up to 50 °C and 1.8 from 60 to 80 °C.
  The first value was a hand estimate (0.5 MPa below 60 °C) and did not agree with that test. The plate there was polyimide, not Bambu's PEI.
- ABS: expansion and the curves of stiffness and bond are estimates. The measured blocks below agree with them.
- Five local slices (cards of about 180 × 65 mm, 2.4 mm high, plate 35 °C, voxels of 0.4 mm): lift 0.09 to 0.14 mm. The limit is 0.1 mm, and three of them get R8.
  Three bridges over sparse infill get R5 (sag 1.0 to 8.0 mm). No move touches plastic that moved up.
- **Do not raise `LIFT` to remove these findings.** We tried 0.2 mm and put 0.1 mm back, because nothing measured supports 0.2. A measured card can decide it.
- An ABS bar of 150 × 10 mm on a plate of 55 °C comes loose, as expected. The same bar in PLA stays (lift 0.09 mm).
- Run time of the movement: 2 to 8 s for the local slices, up to about 40 s when a part comes loose. An exact solve for each column of nodes made it 3 to 6 times faster.
- Limits of the model: no creep, no permanent bending, support counts as joined to the part, thin walls in large blocks are too stiff.
  We did not calculate the test part of Farh and Gribniak again (it moved 6.5 mm at its ends).

- **Correction (2026-12-19): the blocks stuck out of the part.** They went up to 3 mm past the right and back edges, plus a margin of 1 mm. Long blocks lift more,
  so the lift was too large: one card gave 0.40 mm before and 0.30 mm after. Now the blocks end where the plastic ends (a test in `tests/test_page.py`).
  The lift of the five local slices above is from before this correction.
- **The size of the blocks matters.** The same slices with at most 2000, 8000 (used) and 24000 blocks, only shrinkage, voxels of 0.4 mm:

  | Part (ABS) | 2000 | 8000 | 24000 |
  |---|---|---|---|
  | `card`: lift, tension (bond 0.90 MPa) | 0 mm, 0.23 MPa | 0 mm, 0.49 MPa | 0 mm, 0.79 MPa |
  | `sag`: lift | 0.72 mm | 0.42 mm | 0.43 mm |
  | `bar` | 0.58 mm, stays | comes loose at 9.6 mm | comes loose at 9.0 mm |
  | a multicolour card: lift | 0.14 mm | 0.30 mm | 0.41 mm |

  2000 is too coarse. The tension and the lift of thin cards still grow at 24000, so do not read them as exact. 24000 blocks need 4 to 5 times the time.

## Pressure in the nozzle, step 8 of the `accurate` mode (2026-12-19)

`verifier/src/pressure.rs`. Pressure holds K · v more filament in the nozzle (K: pressure factor in s, v: filament speed). The plastic comes out at
`held / K`. The printer adds its own K · v, so only the error of its K makes a wall uneven. All results have low confidence: no print has confirmed them.

- **K of the X1C.** Bambu's start G-code uses these values if its calibration fails: 0.08 (nozzle 0.2 mm), 0.02 (0.4), 0.015 (0.6), 0.01 (0.8). The profiles have
  no `pressure_advance`. The last `M900 K` before a move counts. Bambu does not document `M900 L` and `M`.
- **Error of K: 33%, an estimate.** Automatic calibration of one filament again and again gave 0.011 to 0.022. Other users got 0.020 to 0.028 for PLA+ and usually
  ±4% from spool to spool (https://forum.bambulab.com/t/flow-rate-and-pressure-advance-calibration-data-on-multiple-filaments/25065).
- **Check with a study.** Kazmer and Peterson (https://par.nsf.gov/servlets/purl/10341316) printed one wall of ABS without compensation: 0.26 mm wide at the start,
  1.27 mm at the end, planned 0.5 mm. The model gives this with K from 0.03 to 0.05 s (a Rust test). With compensation they still had 0.39 and 0.75 mm.
- Another study measured 0.07 to 0.32 s on other machines
  (https://utw10945.utweb.utexas.edu/sites/default/files/2023/070%20SystemIdentificationofFusedFilamentFabricationAdditiveManufacturingExtrusionandSpreadingD.pdf).
  So real plastic also has a slow part. The model does not have it.
- **A wait of 1 s or more takes the pressure away.** Without this rule, each filament change gave a false blob of 1 to 2 mm. Bambu's G-code waits 3 s there and
  adds 2 mm "for filament spillage during wait".
- Ten local slices: 0.04 to 0.18 mm out, less than 1% of the wall length is uneven. The worst places are ends of walls directly after a long, fast line.
- A line of 0.42 mm almost never gets `line_too_thin` from the error of K: at most 1/4 of the plastic is missing. It finds a push back that is smaller than the retraction.
- **R1.** A travel after a retraction leaks almost nothing in this model. This does not cancel a risk of the `fast` mode: moisture and gravity are not in the model,
  and we found no measured quantity for a leak.
- Not in the model: the form of the compensation in Bambu's firmware (not published; we use K · v, with jumps), limits of the extruder motor, a K for each filament (no data for ABS).

## Lift by plate and filament (2026-12-19)

- **Benchmark for ABS.** Ramian, Ramian and Dziob, Materials 14 (2021) 7070 (https://www.mdpi.com/1996-1944/14/22/7070) printed blocks of 30 mm
  width and height in an open printer: plate 90 °C (glass with an adhesive sheet), nozzle 255 °C, 20% infill. Lift of the edges in mm, measured with a caliper:

  | Length (mm) | Measured | Our model | No stop | No stop, bond 1.8 MPa | No stop, bond 3.6 MPa |
  |---|---|---|---|---|---|
  | 30 | 0.86 | 0.62 | 0.71 | 0.50 | – |
  | 60 | 1.57 | 0.92 | 2.49 | 1.51 | 0.89 |
  | 90 | 2.78 | 1.57 | 4.77 | 2.74 | – |
  | 120 | 4.27 | 1.75 | 8.35 | 4.02 | 1.70 |

  Our model uses 0.9 MPa at 90 °C and stops when half of the foot is loose. So it finds the failure, but its lift is too low after that. "No stop" was a
  temporary copy. With 1.8 MPa three of four blocks are within 6%; the 30 mm block is 40% too low. The paper does not give the layer height, the walls or the
  bond. So this is agreement, not proof, and we did not change the bond: 0.9 is the careful value. `tests/test_shape.py` has the blocks of 30 and 90 mm.
  The stop saves time (a long ABS bar took 37 s), and the print has failed by then. The text report says "at least" for such a lift. The check for hits of the nozzle
  uses the movement at the stop, so it can miss a hit higher up. But R7 is always there.
  We read the table in a summary of the page.
- **The plate matters as much as the filament.** In the model, two times the bond gives about half of the lift of a long ABS block.
- **No public force for Bambu's plates.** We searched and found only statements of sellers and users. Textured PEI "3.5 to 5.0 MPa" for ABS
  (theindustrialmaker.com) has no source or method: do not use it. The `plate_bond` curves stay the same for all plates until somebody measures them.
- PEI-coated steel, PETG: 53 N to pull a test part off, glass 55 N, aluminium 33 N (https://www.mdpi.com/2076-3417/14/2/945/html). It does not give the area, so MPa is unknown.
- ABS on glass and polyimide: the bond is almost zero at 50 °C, and much less than PLA. The authors want 120 °C or more (Spoerk and others, 2018,
  https://doi.org/10.1080/14658011.2017.1399531; we read only a search summary). So our 0.9 MPa for ABS on a cold plate is probably too high.
  That matters after the print, not during it.
- ABS with adhesive: at most 5.3 MPa (PVA, plate 120 °C), and higher with a warmer plate (Hirsch and others, 2025, https://doi.org/10.1002/masy.70120;
  search summary only). Glue can thus hold more than any value in our files.
- A large ABS part can also lift the steel plate from the magnets: users report it for the Engineering Plate
  (https://forum.bambulab.com/t/abs-actually-lifts-engineering-plate-from-bed-ideas/55883). The model has a fixed plate and cannot find this.
- **SuperTack Pro.** Sellers give it for PLA (plate 40 °C) and PETG (60 °C), and not for TPU, which damages it. It is not for ABS (the user confirmed this).
  Remove parts at 50 °C if they stick too much. Claim: less than 15% of the adhesion lost after 300 prints (PLA Basic, A1). No value in N or MPa.
  Bambu Studio had no preset for it when users wrote about it (https://forum.bambulab.com/t/supertack-pro-for-h2d/230257).
  `config.toml` knows "Supertack Plate", the first version with a plate of 45 and 70 °C. Our model would use the bond of polyimide at 40 °C (0.9 MPa) for it,
  which is probably too low.

## Printer data and environment, step 12 (2026-12-20)

- The values of the X1C were in 9 Python scripts and 5 Rust files. Now they are in `printers/x1c.json`, each group with its source. `gbench` and `gopt` have the
  file inside the program, so the cache keys in the workflows include `printers/` (and `materials/`, which they did not).
- Nothing changed for the X1C. 21 prints gave the same report of `gbench`, 3 the same `accurate` report, and 5 the same G-code from `gopt`, before and after the change
  (`gopt` refused the other 16, before and after).
- `tests/test_printers.py` compares the file with the profiles of Bambu Studio for each hot end, and it does a part of the work with a pretend printer that exists only in the test.
- The settings in a G-code file can make a limit stricter, never looser. Before this, a profile with 900 mm/s would have moved the limit of the check to 900 mm/s.
- What differs from one computer to the next is in `scripts/environment.py`: 7 environment variables.
- These places keep a fixed value, on purpose:
  - `compare.py` slices 1 or 3 at a time, because Bambu Studio uses all cores and the times must be reliable.
  - `./dev` takes the GitHub repository from the Git remote.
  - `polysonic.py` and `calibrate.py` are experiments with the X1C. Their numbers are of that printer.
  - `purge.py` uses set 0 of the purge volumes of Bambu Studio, the one for a printer with one nozzle like the X1C. Examine it before you add another printer.
- Not tested: a second real printer. Its G-code can have other commands at the start and at a change of filament, and `machine.rs` knows only those of the X1C.

## Page that shows the simulation, step 10 (2026-12-19)

`simulate.py --page FILE.html` fills `scripts/simulation_page.html` with the data of `gbench --view` (`verifier/src/view.rs`).

- **One file, no server.** A Mac app needs an installation, and a hosted page makes private models public. The page cannot load anything: its security policy is `default-src 'none'`.
- The data are columns of small numbers (gzip, base64). A print of 167,000 beads and 377 layers gives 2.0 MB. A new layer shows in about 17 ms.
- A bead that shares its voxel with the first layer has no temperature below it. With voxels of 0.4 mm this is all of layer 2. The page shows it as "No value".
- When the print comes loose, the calculation stops. The plastic above has no movement, and the page says so.
- **The first tests of the page compared only its data.** Nothing opened the page, so a page that shows nothing passed. Now Chrome opens it ([CI.md](../CI.md), "The test of the page").
- The browser test found two faults at once: in a window of 420 px the page was too wide, and the buttons covered the legend. Both are repaired.
- **Test the test.** We put 32 faults in copies of the page, such as mirrored colours or a layer too few. The first checks did not see two of them: a print drawn 10%
  too small, and one bead too few. Each got a new check, which calculates the place of a point on the screen from the data.

## Test parts, step 9 (2026-12-19)

`scripts/testparts.py` writes five parts. [TEST_PARTS.md](../TEST_PARTS.md) has the predictions and what to measure. No part is printed yet.

- **A file for PLA was a file for ABS.** Bambu's preset does not permit PLA on the Engineering Plate. The tool then used the loaded ABS, and only a weak note said so.
  Now the report says `WRONG MATERIAL` and gives the reason (`swaps.why_not_asked`). Always look at the plastic in the file before you use its result.
- `tests/run.py` finds its test files with a pattern now. Before, a new file did not run and nothing said so.
- Predictions, 0.6 mm hot end: ABS `bar` comes loose, PLA `bar` lifts 0.11 mm. The `tower` stays soft in both plastics (157 and 125 °C below the nozzle).
  The PLA files are for the High Temp Plate. The bond does not depend on the plate yet.
