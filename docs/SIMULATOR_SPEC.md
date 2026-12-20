# Print Simulator: Specification

Version 0.5, draft, 2026-12-20. **The `accurate` mode is a first iteration. No measurement of a printed part has confirmed its limits: experiments on the printer (step 9) must do that.** Steps 1 to 5 of section 15 (version 1, the `fast` mode) are done: the hard checks, the scores, the risks and the material files (`gbench`), the comparison of algorithms (`scripts/compare.py`), and the record of scores in CI (`tests/test_scores.py`). Step 6 (the estimate and the heat calculation, `scripts/simulate.py`) is done too. Steps 7 (movement of the plastic) and 8 (pressure in the nozzle) are done, but no real print has confirmed their limits. Step 10 (the page, `simulate.py --page`) is done. The parts of step 9 are ready ([TEST_PARTS.md](TEST_PARTS.md)), but they are not printed. Step 11 (`./dev examine`) and step 12 (`printers/`, `scripts/environment.py`) are done. Results: [FINDINGS.md](FINDINGS.md).
The language is ASD-STE100 Simplified Technical English.

## 1. Purpose

The simulator helps an LLM and a person to make a new model that prints correctly and quickly.
It reads a G-code file and calculates what the printer does with it. It does not use the printer.

The simulator has four functions:

- It finds errors in the G-code before a print.
- It gives scores for speed, quality and strength.
- It shows which activities use the most print time.
- It lets an LLM compare algorithms without the help of a person.

The simulator decreases the number of test prints. It does not replace the last test print.
The simulator is an extension of `gbench`.

## 2. Decisions

| No. | Decision |
|---|---|
| D1 | The limits from Bambu Lab are hard limits. This includes the toolhead radius of 68 mm. |
| D2 | A G-code file that comes directly from Bambu Studio must not have a `fail` result. |
| D3 | Version 1 is the `fast` mode. The `accurate` mode is an extension that comes later. |
| D4 | The `accurate` mode usually runs in CI, to keep the load on the Mac low. |
| D5 | The time estimate from Bambu Studio is the reference for speed. Real print times come later. |
| D6 | The humidity in the AMS is a sufficient estimate of the filament condition. A person can give a different value. |
| D7 | A person can turn off each estimated effect, or use the data of a different material. |
| D8 | All ideas for algorithms are permitted. Each algorithm is optional for each print. |
| D9 | The repository is public. It must not contain personal data. |

## 3. Terms

| Term | Meaning |
|---|---|
| Bead | A line of plastic that the nozzle puts down |
| Slice | A G-code file that comes directly from Bambu Studio |
| Candidate | The G-code file that the simulator examines |
| Reference | The slice of the same model |
| Fault file | A G-code file that contains one known error |
| Height map | A grid that keeps the height of the plastic at each point |
| Voxel | A small cube of plastic or air in the simulator |
| RH | The relative humidity of the air |
| Stringing | Thin lines of unwanted plastic between two areas |
| Curl | The movement of an edge up and away from the layer below |
| Sag | The movement of a bead down, because there is no plastic below it |
| Effect | One estimated property of the plastic that the simulator can turn on or off |

## 4. Modes

| | `fast` (version 1) | `accurate` (extension) |
|---|---|---|
| Location | Mac and CI | CI. The Mac is optional. |
| Use | Each candidate | The best candidates for a new model |
| Shape of the plastic | Height map with 0.1 mm cells | Height map and voxels |
| Heat | One temperature for each bead | Heat flow between voxels |
| Plastic that moves | No | Yes. Refer to section 7. |
| Maximum time | 2 s for 200,000 moves | The limit in the configuration. CI stops at 6 hours. |
| Maximum memory | 500 MB | 6 GB |

The `gbench` program is the base of the `fast` mode. Today it examines 163,349 moves in 0.36 s on the Mac.

- **4.1** The `accurate` mode must do all the checks of the `fast` mode. It must give the same results for them.
- **4.2** On the Mac, the `accurate` mode must use a maximum of 2 cores. A person must give a special option to start it.

### Time estimate for the `accurate` mode

- **4.3** The simulator must have an `estimate` command. It gives the run time for each voxel size. It does not start the simulation.
- **4.4** The LLM compares the estimate with the time limit in the configuration. If the estimate is in the limit, the LLM can start the run.
- **4.5** The simulator must record the real run time. It must use this data to make the subsequent estimates better.
- **4.6** The report must show the voxel size.

These are the results for the heat calculation on the Mac with 2 cores (2026-12-19). One run was measured: the small print with
0.2 mm, 34 s. The other values are estimates from its speed.

| Voxel | Large print: time | Large print: memory |
|---|---|---|
| 0.1 mm | 68 minutes | 1242 MB |
| 0.2 mm | 2.2 minutes | 173 MB |
| 0.3 mm | 18 s | 62 MB |
| 0.4 mm | 4 s | 27 MB |

Only the top 3.2 mm of the print use small voxels. The part below uses blocks of 4 × 4 × 4 voxels.

## 5. Results

| Result | Meaning |
|---|---|
| `fail` | The candidate breaks a hard limit or a rule of geometry. Do not print it. |
| `baseline` | The candidate is outside a limit, but the reference is outside the same limit by the same quantity. |
| `risk` | The simulator estimates that a problem can occur. The confidence is high, medium or low. |
| `score` | A number for speed, quality or strength |

- **5.1** A `risk` must not change to a `fail`. It is an estimate.
- **5.2** A good score must not cancel a `fail`.
- **5.3** The simulator must not give a `baseline` result for a collision.

## 6. Checks

### 6.1 Hard checks

These checks give a `fail` result. The two modes do all of them. No option can turn them off.

| No. | The check finds | Limit | Before version 1 |
|---|---|---|---|
| C1 | The nozzle touches plastic | 0.02 mm | Print moves only |
| C2 | The toolhead touches plastic | 68 mm radius, from 3.2 mm above the nozzle tip | Print moves only |
| C3 | The rods touch plastic | 34 mm above the nozzle tip, 33 mm from the nozzle | No |
| C4 | The lid touches plastic | 90 mm above the nozzle tip | No |
| C5 | A move goes out of the print volume | X and Y: 0 to 256 mm. Z: 0 to 250 mm | No |
| C6 | Plastic is in the front left corner | X: 0 to 18 mm. Y: 0 to 28 mm | No |
| C7 | The nozzle is too cold when it pushes plastic | Minimum temperature of the filament | No |
| C8 | Flow, temperature, speed or layer height is out of limits | Bambu profile | Yes |
| C9 | A bead does not touch the plate or other plastic | No contact | No |
| C10 | Plastic is not in its position | Comparison with the reference or the model | Only with a reference |

- **6.1.1** C1 to C4 must examine all moves. This includes the start, the end and each filament change.
- **6.1.2** The start, end and filament change code from Bambu goes out of the print volume. C5 must accept this code only if it is the same as in the reference.
- **6.1.3** The limits must come from the reference, not from the candidate.

### 6.2 Accuracy of the collision checks

The hard collision checks are accurate for the planned shape of the print.
They do not include plastic that moves. The `accurate` mode estimates that movement. Refer to section 7.

| Cause of error | Size | Action |
|---|---|---|
| Cells of the height map | 0.1 mm | Add it to the nozzle radius |
| Distance between the points on a path | 0.1 mm | Add it to the nozzle radius |
| Shape of the toolhead | None, if the 68 mm radius is correct | Use the value from Bambu |
| Real position of the nozzle | Not known | Measure it on a test print |
| Curl, sag, blobs and loose parts | Not known | Give a `risk` result |

- **6.2.1** The simulator must find each collision in the fault files that is deeper than 0.1 mm.
- **6.2.2** The simulator must find no collision in the slices.
- **6.2.3** If it finds a collision in a slice, the simulator is incorrect. Find the cause. Do not hide the result.

### 6.3 Risk checks

| No. | Risk | `fast` mode | `accurate` mode | Confidence |
|---|---|---|---|---|
| R1 | Stringing | Time in open air, retraction, temperature and moisture | Pressure in the nozzle, and plastic that leaks out | Medium for the position, low for the quantity |
| R2 | Blobs and thin starts | No | Pressure in the nozzle | Low |
| R3 | Small areas that stay too hot | Time between layers | Temperature of the voxels | Medium |
| R4 | Weak bonds between layers | Contact area and time between layers | Temperature at the bond | Low |
| R5 | Curl and sag | Overhang angle, bridge length and fan speed | Movement of the plastic | Low |
| R6 | Incorrect fan speed | Comparison with the reference | Effect on the temperature | High |
| R7 | Print becomes loose from the plate | Contact area and height | Force on the print | Low |
| R8 | Warping | No | Movement of the plastic | Low |
| R9 | Effect of moisture on the strength | Data from the material file | Data from the material file | Medium for PLA and ABS |

We did not find a published formula that predicts stringing. Thus R1 must have data from a test print.
One study of PLA found that layer time had no effect on the bond strength. Thus R4 must have data from a test print before it changes a score.

- **6.3.1** If the `accurate` mode finds a risk that the `fast` mode did not find, the report must show the difference.

## 7. Plastic that moves (`accurate` mode)

This section is for the extension. It is not part of version 1.

Plastic moves because it becomes smaller when it cools. It also moves because of gravity.
In one study of PLA bridges from 60 to 140 mm, shrinkage had the largest effect. Gravity had a small effect.
Thus the simulator must calculate shrinkage first.

| Step | Calculation | Method |
|---|---|---|
| 1 | Temperature of the plastic with time | Heat flow between voxels, the plate, the air and the fan |
| 2 | Movement from shrinkage | Large blocks for the full part, and small blocks near a problem |
| 3 | Sag from gravity | Each bead without support is a thin beam that becomes stiff when it cools |
| 4 | Force of the nozzle on plastic that moved up | The moved shape and the path of the nozzle |
| 5 | Print that becomes loose | Comparison of the force with the bond to the plate |

- **7.1** After steps 2 and 3, the simulator must move the plastic in the height map. Then it must do C1 and C2 again.
- **7.2** A collision that occurs only with the moved plastic is a `risk`, not a `fail`.
- **7.3** A person must be able to turn off each step.
- **7.4** The simulator does not calculate the flow of liquid plastic near the nozzle. That calculation is too slow for a full print.

The accuracy of these methods is different in each study:

| Study of PLA | Result |
|---|---|
| Part with a thickness of 0.4 mm | The mean difference from the real part was 10.6%. |
| Bridge part | The model predicted a movement of 3.88 mm. The real movement was 0.06 mm. |

In the first study, the recommended calculation used 2,220 s of computer time. It used one block for each bead.
The time increases with the number of blocks. Thus a full print must have larger blocks.

## 8. Materials and moisture

### 8.1 Material files

The G-code gives the plastic type, the temperatures, the flow limit, the density and the retraction.
It does not give the viscosity, the heat data or the effect of moisture.

- **8.1.1** Each material must have one file. The file must give the source of each value.
- **8.1.2** For each effect, the file must contain one of these values:

| Value | Meaning |
|---|---|
| `on` | Use the data in this file |
| `off` | Do not calculate this effect |
| `like` and a material name | Use the data of the other material |

- **8.1.3** The effects are moisture, stringing, layer bond, shrinkage, sag and heat.
- **8.1.4** An option in the command can change each value for one run.
- **8.1.5** The report must show each effect that is `off` or `like`. The confidence of a `like` effect must be low.

These are the proposed start values for the moisture effect:

| Filament in `config.toml` | Moisture effect |
|---|---|
| Bambu PLA Basic | `on`, with the PLA data from section 8.2 |
| PolyLite PLA, PolySonic PLA | `like` PLA |
| PLA Silk, PLA Marble, PLA Sparkle, PLA-CF | `like` PLA |
| Bambu ABS | `on`, with the ABS data from section 8.2 |
| PLA Wood, TPU 95A HF, Support For PLA | `off`. We have no applicable data. |

### 8.2 Moisture

The AMS measures the humidity of its air. The simulator uses this value as the storage humidity of the filament.
This is an approximation (D6). A person can give a better value, for example after they dry a spool.

- **8.2.1** The command must have an option that sets the RH for one slot or for all slots.
- **8.2.2** The option must also accept the words `dry` (10% RH), `normal` (50% RH) and `wet` (90% RH).
- **8.2.3** The simulator must use the first value that is available: the option, then the AMS, then 50% RH with a warning.
- **8.2.4** The external spool is not in the AMS. The simulator must not use the AMS value for it.
- **8.2.5** The report must show the RH of each filament and its source.
- **8.2.6** Between two measured points, the simulator must use a straight line. Below 10% RH and above 90% RH, it must use the nearest point.

These are the measured effects when the storage humidity increases from 10% RH to 90% RH:

| Property | PLA (Lendvai, 2024) | ABS (Lendvai, 2025) |
|---|---|---|
| Melt flow rate | 10.9 to 19.2 g/10 min | No data |
| Volume of holes in the part | 0.84% to 4.42% | No data |
| Strength | 103.0 to 99.6 MPa (flexural) | 40.5 to 36.7 MPa (tensile, along the beads) |
| Impact strength | 18.2 to 16.2 kJ/m² | 61.7 to 49.4 kJ/m² |
| Storage time | 24 hours or more, at 35 °C | 7 days or more, at 30 °C |

Wet PLA flows more easily. We think that this increases stringing, but the study did not measure stringing.
The two studies used a different printer and different brands.
One study of TPU changed the humidity of the printed parts, not of the filament. Thus we cannot use its data.

## 9. Scores

| Score | Source | Today |
|---|---|---|
| Speed | Time from `gbench` | The same |
| Quality | Difference in shape, holes, R1 and R5 | Detail from the G-code, and the slicer settings |
| Strength | Stiffness of the simulated part, its weakest layer, and R9 | Slicer settings only |

- **9.1** The scores must come from the G-code and the simulated plastic. They must not come from the slicer settings.
- **9.2** For a slice, the time must agree with Bambu Studio. The maximum difference is 60 s plus 2%.
- **9.3** The strength score compares candidates of the same model. It does not give a safe load.
- **9.4** If an effect is `off`, it must not change a score.

## 10. Slices from Bambu Studio

On 2026-12-18, `gbench` examined 41 slices from this project. It found no collisions, and 40 slices were in the limits.
One slice was out of the layer height limit. Bambu Studio put two layers of infill into one bead of 0.2 mm.
The limit for the 0.2 mm nozzle is 0.14 mm. The simulator must give this slice a `baseline` result.

All 41 slices are of the same flat card. This is not sufficient.

- **10.1** The slices must also include a tall part, overhangs and supports. They must include objects that print one after the other, and each hot end.

## 11. Algorithms

We do not know which algorithm is best for a print before we try it. An algorithm can help one print and not help a different print.
Thus the simulator must make it easy to try many algorithms on many prints.

### 11.1 Where the time goes

We examined the three sample models. The sliders were equal and the hot end was 0.4 mm.
The numbers include the time to heat the nozzle and the plate.

| Activity | Sign, 144 min | Boarding pass, 60 min | Cup, 60 min |
|---|---|---|---|
| Filament changes and purge | **70%** | 14% | 0% |
| Beads | 15% | **62%** | **83%** |
| Travel and retraction | 3% | 11% | 5% |
| Start and end | 5% | 12% | 11% |
| Other waits | 7% | 0% | 0% |
| Mean flow, and the filament limit | 8.6 of 17.1 mm³/s | 9.1 of 15.1 mm³/s | 12.4 of 21.0 mm³/s |

The sign has 52 filament changes, although `gopt` changed the sequence. The cup and the card use only 60% of the permitted flow.
Thus each print must have a different algorithm first.

### 11.2 Rules for algorithms

- **11.2.1** Each algorithm must be a separate part with a name. A command option must turn it on or off.
- **11.2.2** An algorithm can change the model, the slicer settings or the G-code.
- **11.2.3** Its description must give the activity in section 11.1 that it makes shorter.
- **11.2.4** If an algorithm cannot help a print, it must make no change and tell the reason.
- **11.2.5** An algorithm is good if it helps one or more prints and causes no `fail` result. It is not necessary that it helps all prints.
- **11.2.6** If an algorithm changes the shape of the model, the report must show the change to the person.

### 11.3 Comparison of algorithms

- **11.3.1** One command must try all the algorithms on one print, or one algorithm on all the prints.
- **11.3.2** The command tries each algorithm alone. Then it adds the good algorithms one at a time, and keeps each one that makes the score better.
- **11.3.3** The command must record each result: the print, the algorithm, its version, the time, the scores and the `fail` results.
- **11.3.4** The record must include the percentages in section 11.1. These show which type of print an algorithm helps.

### 11.4 First ideas

| No. | Idea | Changes | Activity that becomes shorter |
|---|---|---|---|
| A1 | Print all possible beads of one color before the next change (`gopt` does this today) | G-code | Filament changes |
| A2 | Put the colors in fewer layers | Model | Filament changes |
| A3 | Change from light to dark colors when possible | G-code | Purge |
| A4 | Use wide, thick beads where no person can see them | Settings | Beads |
| A5 | Increase the speed of each bead to the flow limit, if it can cool | G-code | Beads |
| A6 | Make the corners of the infill round, to keep the speed | G-code | Beads |
| A7 | Use less plastic in the part where the strength is sufficient | Settings | Beads |
| A8 | Find a shorter path between the small areas | G-code | Travel |
| A9 | Remove lifts and retractions that are not necessary | G-code | Travel |
| A10 | Print a different area while a small area cools | G-code | Beads that go slowly to cool |

All beads and limits stay in the Bambu profile (D1).

## 12. Use with an LLM

### Sequence for a new print

1. The LLM makes or changes the model.
2. Bambu Studio makes the reference.
3. The `fast` mode gives the errors, the risks, the scores and the percentages in section 11.1.
4. The LLM tries the algorithms.
5. The LLM asks for the time estimate of the `accurate` mode.
6. If the estimate is in the limit, the LLM starts the `accurate` mode.
7. The LLM reads the report, changes the model or the algorithms, and starts again.

Version 1 does steps 1 to 4 and step 7.

### Report

The simulator writes one JSON report.

| Exit code | Meaning |
|---|---|
| 0 | No `fail` result |
| 1 | One or more `fail` results |
| 2 | The simulator did not complete its work |

Each `fail` and `risk` result must contain:

- the number of the check
- the line in the G-code, the layer and the time
- the position in the coordinates of the model, and the name of the object
- the calculated value and the limit
- the line that put down the plastic, if the result is a collision
- the confidence, if the result is a risk

**12.1** The same inputs must always give the same report.

## 13. Protection against incorrect algorithms

An LLM can find an error in the simulator and use it to increase its score. These rules prevent this problem:

- **13.1** Each hard check must have a minimum of one fault file. The check must give that file a `fail` result.
- **13.2** One change must not include an algorithm and also a check, a limit, a material file or a fault file.
- **13.3** CI must use some models that the instructions for the LLM do not show.
- **13.4** A prediction of the `accurate` mode must not change by more than 2% without a new record and a reason. Done: `tests/test_accurate.py`.
- **13.5** Each check of the page must have a minimum of one copy of the page with a fault. The check must find it. Done: `tests/page_faults.py`.

We made seven fault files and examined them with `gbench`, without a reference:

| Fault | Result today | Check |
|---|---|---|
| Too much plastic | Found | C8 |
| Bead in the air | Found, but only because the nozzle touched it later | C9 |
| Nozzle moves to X400 | Not found | C5 |
| There is no plastic in part of an internal layer | Not found | C10 |
| There is no plastic in part of a color layer | Not found | C10 |
| Nozzle heater is off | Not found | C7 |
| Fan is off | Not found | R6 |

## 14. CI

| GitHub repository | Cores | Memory | Cost |
|---|---|---|---|
| Public | 4 | 16 GB | Free |
| Private | 2 | 8 GB | Uses the monthly quantity of the account |

- **14.1** CI must use slices that are in the repository. Then Bambu Studio is not necessary in CI.
- **14.2** A job must stop with an error if a score becomes worse by more than 2%. Done: `tests/test_scores.py`, with synthetic prints (see 14.1 and [CI.md](CI.md)).
- **14.3** Before the repository becomes public, remove all personal data. Examine each file that Git will contain. Do not put `projects/`, `prints/` or `runs/` in Git.

**CAUTION:** Do not send a private model to public CI. All persons can see the files and the results of a public repository.

- **14.4** For a private model, use the `accurate` mode on the Mac with 2 cores, or a private repository.
  Only the user can decide that a model is not private (section 19).

## 15. Work sequence

Version 1, the `fast` mode:

1. Make the fault files and the hard checks C1 to C10.
2. Calculate quality and strength from the simulated plastic.
3. Make the command that compares algorithms, and its record.
4. Make the material files, the moisture option and the risk checks.
5. Remove the personal data. Then make the repository and the CI job.

Extension, the `accurate` mode:

6. Make the `estimate` command and the heat calculation.
7. Add shrinkage, then gravity, then the force of the nozzle.
8. Add the pressure in the nozzle.
9. Print small test parts. Use the results to correct the risk checks.
10. Make a page that shows the simulation to a person.

Follow-up, use in project work:

11. Make the command that examines a candidate model on GitHub (section 19).
12. Examine the scripts and make their environment configurable. Make the printer data (section 20).

We can try algorithms after step 3.

## 16. Open questions

| No. | Question | Proposal |
|---|---|---|
| Q1 | Which humidity value does this printer send? | Answer (2026-12-19): only `humidity`, a level from 1 to 5. It does not send `humidity_raw` (%). So a person must give the value, or we use 50%. |
| Q2 | What is the time limit for an `accurate` run? | 30 minutes. A person can change it in `config.toml`. |
| Q3 | Where does the `accurate` mode examine private models? | On the Mac with 2 cores |
| Q4 | Are the start values in section 8.1 correct? | Yes, until there is data from a test print |
| Q5 | Is `baseline` the correct result for the infill in section 10? | Yes. `make_print.py` does a similar comparison today. |
| Q6 | Is 2% the correct limit for a worse score? | Start with 2%. Change it when there is data. |
| Q7 | Must the command of section 19 also start the full search (`autoprint.py`) on GitHub? | Not at first. Examine one slice for each run. Then look at the run times. |
| Q8 | Which printer data can a person change in `config.toml`? | Only the type of the printer. The limits of Bambu Lab stay in the printer data. |

## 17. Sources

- Moisture in PLA: [Lendvai and others, Results in Engineering 24 (2024) 103013](https://real.mtak.hu/206271/)
- Moisture in ABS: [Lendvai and others, Emergent Materials 8 (2025) 6791](https://doi.org/10.1007/s42247-025-01108-6)
- Humidity and printed TPU parts: [Sun and others, Polymers 17 (2025) 2938](https://pmc.ncbi.nlm.nih.gov/articles/PMC12608748/)
- Bridges, shrinkage and gravity: [Polymers 18 (2026) 261](https://doi.org/10.3390/polym18020261). We read only part of the text.
- Movement of a thin PLA part, and the heat data of PLA: [Farh and Gribniak, Materials 18 (2025) 4537](https://pmc.ncbi.nlm.nih.gov/articles/PMC12525860/)
- Incorrect prediction of a bridge part: [University of Limerick](https://pure.ul.ie/en/publications/finite-element-prediction-of-distortion-during-the-fused-filament/). We read only a summary.
- Bond strength and layer time: [Rapid Prototyping Journal, RPJ-04-2021-0101](https://www.doi.org/10.1108/RPJ-04-2021-0101). We read only a summary.
- Humidity in the AMS: [Bambu Lab wiki](https://wiki.bambulab.com/en/ams/manual/humidity-detection-function). We read only a summary.
- Firmware without a humidity value: [Bambu Lab forum](https://forum.bambulab.com/t/x1c-firmware-01-05-02-00-ams-humidity-missing-in-mqtt/16897). We read only a summary.
- CI computers: [GitHub, hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
- CI time limit: [GitHub, limits](https://docs.github.com/en/actions/reference/limits)
- Clearances in section 6.1: the settings in the G-code from Bambu Studio

- Temperature of ABS during the print: [Seppala and Migler, Additive Manufacturing 12 (2016) 71](https://pmc.ncbi.nlm.nih.gov/articles/PMC5695713)
- Heat data of ABS: [Li, 2002](https://utw10945.utweb.utexas.edu/Manuscripts/2002/2002-45-Li.pdf). We read only a summary.

## 18. Changes

| Version | Change |
|---|---|
| 0.1 | First draft |
| 0.2 | Version 1 is the `fast` mode. New sections for plastic that moves, materials and algorithms. The AMS humidity is an input that a person can change. |
| 0.3 | Step 6: the heat calculation exists. Section 4 has measured run times. The material files have heat data. |
| 0.4 | Step 6 calculates the air temperature in the printer. New sections 19 and 20, and steps 11 and 12. |
| 0.5 | New rules 13.4 and 13.5: a record of the `accurate` predictions, and faults for the page. |

## 19. Examination of a candidate on GitHub

This section is for step 11. It exists: `./dev examine` and `scripts/examine.py` (2026-12-20).

The simulator must also examine the models that a person makes now, not only the samples in the repository.
A full examination is too much work for the Mac. GitHub can do it at no cost, but then the model is public or encrypted.

The sequence for a new model:

1. An LLM or a person makes a candidate, a 3MF file (the design-3d-model skill).
2. `./dev examine` sends the candidate to GitHub. A machine slices it, does the hard checks and, if necessary, the `accurate` mode.
3. The command shows the result for strength, speed and quality, and the risks.
4. The LLM or the person changes the model and starts again, with `--ref` and the result before.

Example: `./dev examine projects/part.3mf --accurate --ref runs/jobs/20261220-160000`

- **19.1** The input is a model (`.3mf`, `.stl`) or a slice (`.gcode.3mf`, `.gcode`). The machine slices a model with `autoprint.py`.
- **19.2** The command uses `./dev job` (the run-remote-job skill). The decision of the user (2026-12-19) applies: a model goes there without names,
  or encrypted with `--private`. So the command does not ask for each upload.
- **19.3** `./dev job` removes personal data: the author, the description, the path and the name. The branch and the job have neutral names.
  Nothing can clean a slice, so a slice needs `--private`. Without it, the command stops and sends nothing.
- **19.4** `./dev job` makes a temporary branch with one more commit. It removes the branch after it gets the results.
- **19.5** The job is a different workflow from the tests. It has a time limit. `gate` does not know it.
- **19.6** The depth is an option: the `fast` mode, or also the `accurate` mode. More options of `autoprint.py` can go after `--`, for example `--tries 45`.
- **19.7** The result is one JSON report and a short text: checks, scores, risks with the worst place of each, and the heat, movement and pressure.
  With `--ref`, the command also shows the differences from an older examination. The computer of the user makes this comparison; the old report is not sent.
- **19.8** The search must not depend on the speed of the machine. So the number of tries sets its length, not the time.
- **19.9** A removed branch is not a secret. Other persons can have a copy. Use `--private` for a model that must stay private.
- **19.10** With `--here`, the same command does the same work on this computer and sends nothing. The `accurate` mode uses 2 cores at most.
- **19.11** The tests with the samples stay. They protect the tool. This command examines a model.

## 20. Printer data

This section is for step 12. It is done (2026-12-20): `printers/x1c.json`, read by `scripts/printers.py` and `verifier/src/printers.rs`.

The printer is the Bambu Lab X1 Carbon. If a calculation needs a value of the printer, use the value of the X1C.
The user can get a different printer later. Thus the values must not be in many places in the code.

- **20.1** `printers/` has one JSON file for each type of printer, like `materials/`. At first it has only the X1C.
- **20.2** Each value has a source: the data of Bambu Lab, a measurement or an estimate (compare 8.1.1).
- **20.3** The file has: the print volume, the largest speed and acceleration of each axis, the hot ends, the largest temperatures, the fans,
  the clearances for the checks C1 to C6, the enclosure (the air temperature in section 7), the heating rates, the plates, the slots of
  the AMS, the names of the profiles, and the flags of the start code.
- **20.4** `config.toml` selects the printer (`[printer] model`). An unknown printer is an error. The tool must not use the X1C data for it.
- **20.5** The limits in the G-code or the profile and the limits in the printer data can be different. Then the smaller one applies. The report shows the difference.
- **20.6** Examine each script for its environment: the paths of Bambu Studio, the profiles, the folders, the operating system, the keychain, the
  number of cores, and the GitHub repository. Each value must have one place, a default and a way to change it.
- **20.7** The results for the X1C must not change. The tests must show this.

The stricter value applies (20.5) also for clearances and layer heights: for some of them the larger value is the stricter one. Each difference
is in `warnings` of the report. What differs from one computer to the next is in `scripts/environment.py`
([CLI.md](CLI.md), "Environment variables"). The result of the examination: [findings/simulator.md](findings/simulator.md).
