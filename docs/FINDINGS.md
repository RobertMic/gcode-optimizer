# What we found out

**Add to this file whenever you learn something**: what, how you know (measured, read in Bambu's files, seen in the app), the date. Include what
did not work. Correct entries that turn out wrong. No names, addresses, serial numbers or codes. Entries are from 2026-12-13 to 2026-12-18 unless dated.
The first experiments are in README.md; the planned simulator is in docs/SIMULATOR_SPEC.md.

## To do next (2026-12-18)

- Keep new working models in `projects/`. Promote only cases worth repeating to `tests/samples/`.
- Test plate names and temperature mappings against the installed Bambu slicer. The config parser
  already validates plate names against its own list and requires the loaded plate to be in inventory.
  Sample slices use test fixtures. A small X1C slice with distinct plate temperatures could verify
  that the slicer uses the requested plate and selects its temperature.
- `detail_kept` now localizes changed outlines and boundaries. It can still miss lost strokes. Compare
  contiguous strokes as `look.py` does before treating the score as a legibility test.
- Extend the scan to individual plates and object-level support overrides. A straight vertical path is
  only a first estimate. Test bridge spans and removal access separately. Physical fit remains unverified.

- Run the full suite on GitHub with the faster tools, and compare its time with "Test time" (not done yet).
- Optional: the three levels of a sample slice the same stock, reference and filament-share files again (5 of 24
  slicer runs per level). Sharing them would save slicer time, which is now the largest part.

## Test time (measured 2026-12-18)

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

## Working with two models (2026-12-18)

- `.agents/skills/delegate-work/` has the rules for all assistants. `.claude/agents/plan-follower.md` sets the cheaper
  model and medium thinking for Claude Code only.
- A session that was open before `plan-follower.md` existed did not find it ("Agent type not found"). Start a new
  session. The agent has not done a task yet.

## Preparing functional parts (2026-12-18)

- Used isolated CLI slices, simulated inventory and temporary outputs. The active app, printer and
  working handle files were left alone. The fixtures below were generated independently.
- The 0.5 mm mesh probes look for connected areas of at least 1 mm², downward up to 40° above horizontal,
  with a gap over 0.2 mm. Looking at upward faces from every part avoids supporting lettering that sits
  on a separate base. The cup, sign and boarding pass needed no added support in this scan.
  A blocked path triggers advice about support starting on the model. Automatic placement stays on the bed.
  High intersection counts and large projected triangle boxes stop the scan with an explicit warning.
- With a simulated 0.6 mm hot end and Bambu ABS, the 40 × 10 × 10 mm test body had a 9 × 4 × 4 mm
  projection on each end, starting at Z3. The slicer put support under both at Z2.74 (199.385 mm³
  total). Replacing the projections with horizontal Ø4 mm pins gave two separate 27 mm² regions,
  nearby paths at Z2.98 and 213.652 mm³ of support. These are observations in the sliced files.
  An extrusion can cross an entire patch without either endpoint inside. Clip line segments against the
  reported bounds and account for the X1C's `0x2` nozzle offset when matching G-code to bed coordinates.
  The largest eight boxes are checked within 1 mm of the lowest sampled underside. This cannot show
  that every point is supported. Curved moves are checked at their endpoints.
- The solid preset gave six walls, 100% aligned rectilinear infill, a 5 mm outer brim and a 50 mm/s
  outer wall on the rectangular test. The search picked 0.24 mm after 35 trials. With finish and
  body fixed at 10, a separate `sweep.slice_one` grid of 0.18, 0.24, 0.30, 0.36 and 0.42 mm
  agreed. The respective strength-priority totals were 1.2125, 1.2466, 1.2005, 1.1427 and 1.0786.
  Every height passed the stock limits. These are relative scores, not mechanical measurements.
- Bambu's generic failure in `result.json` can omit the parameter. A real project set to cubic at
  100% produced the useful `sparse_infill_pattern` explanation in the CLI log, sometimes with a doubled
  percent sign. Read it before temporary files disappear. Aligned rectilinear sliced successfully.
- The two-ended test scored about 1% in the worst areas when removable material was included.
  With a separate model surface it scored 81.3%, and the most changed squares were on the projections.
  Keep the full extrusion raster for collisions and reordering. `GRID3` caches the extra surface only
  where necessary. Rebuild both Rust tools when updating.
- On the boarding pass with the simulated 0.6 mm setup, `--want quality,speed` chose 0.30 mm.
  The grey labels merged with black and the edges of the small glyphs and QR modules looked thicker.
  The whole view and five crops still showed the title, passenger, route, date, flight, times, class,
  gate and seat. `look.py` measured 0.19% missing coloured detail. macOS Vision decoded matching QR
  payloads in both renders. The 26% worst-area score measures edge changes, including wider strokes.

## Local projects (2026-12-18)

- `prints/` already holds generated output. A working model moved to `projects/` after the first
  test run picked it up in `tests/samples/` and ran all three presets. Its archive passed `unzip -t`.
- With a temporary Git directory, `git check-ignore -vn` matched only the working model, leaving
  output and sample paths visible. `tests/test_samples.py` scans only `tests/samples/` for STL and 3MF files.
  After the move, `python3 tests/run.py` with its name found no matching sample. No runner change was needed.
- Printer status was unreachable during setup. The reported slots came from local configuration.
- The first full suite passed. After the move all three remaining samples passed, but the cache timing
  test failed (19 seconds against a threshold of 10). It passed alone in 4.45 seconds. Investigate
  timing variability under concurrent slicing if it recurs. The isolated run also showed unclosed-file
  warnings in `filaments.py` and `make_print.py`.

## Bambu Studio (02.08)

- Engineering Plate reslice (2026-12-18). The High Temp Plate was reported gouged. Engineering Plate
  is now the loaded plate. The 0.6 mm ABS handle print under `prints/`
  uses `M140 S90` and `M190 S90`. Live status confirmed A3 olive ABS. The G-code checksum matched.
  Both pin regions had support paths at Z2.50 mm. Studio Preview showed the Engineering Plate,
  7.05 g with 0.19 g support, 19m54s and Print plate enabled. The 0.30 mm process preset in
  the sidebar differs from the packaged slice's 0.24 mm layers and 0.30 mm first layer.

- A handle (2026-12-18), X1C 0.6 mm ABS. At 100% infill the CLI reported cubic even though
  the project stored `rectilinear`. Reapplying the ABS preset did not fix it. `alignedrectilinear`
  worked. Six walls, 0.24 mm layers, 5 mm brim, normal automatic build-plate-only supports at 40°
  with small overhang removal off. Both pins had support from Z 0.30 to 2.50 and outer walls to both
  tips by Z 2.94. Worst-area detail retention was 19% vs 0.2 mm. Physical fit remains untested.
  Bambu Studio extracted byte-identical G-code (`cmp`). Live printer status was unavailable.

- No plugins. The only hook is a post-processing script; it runs in the app, not in the command line, and the displayed time is not updated.
- A `.gcode.3mf` prints our G-code only if it holds no geometry (`--min-save`). With geometry it opens as a project and is sliced again.
- The command line cannot query a printer and fills in a flat purge of 280 mm³. The app's rule gives white to black 134, black to white 574 (`purge.py`).
- It refuses a process preset not made for the printer: set `print_compatible_printers`. The purge table must be N x N for N filaments.
- A binary STL without an early byte above 127 is read as text and fails. Preset names may contain "/".
- Its own slices sometimes break the layer height limit (bridges, tower), so candidates are judged against the slicer's own baseline.
- `gbench` against Bambu's estimate on 40 slices: without heating waits: mean -2.4%, worst -6.8%; with them: mean +1.8%, worst +5.1%. Bambu's figure includes heating.

## Small details on a wider hot end

- `min_bead_width` 50% makes the slicer drop whole strokes. On the boarding pass sample small lettering broke on both 0.4 and 0.6 mm: 0.88% and 1.27% missing. At 85% it is 0.13% and 0.16%
  (measured 2026-12-18).
  Line width stays at 0.38 and 0.57 mm. Found by looking at pictures; the scores had not shown it. `tests/test_look.py` guards it.
- Even so, 0.6 mm makes the smallest grey text hard to read. The QR code looks intact on both; nobody has scanned one.
- Score detail on the worst areas, not overall: a mostly white card hides lost text. Pure speed once chose a blank card.

## Time

- Prints are limited by flow: travel is about 5%. A colour change costs about 1.5 min plus purging; no prime tower saves about 7%.
- On 0.2 mm, 1 h is impossible for the card (81.5 min of pure extrusion at 2 mm³/s); on 0.4 mm, 20 min is (14 min are fixed).
- Time jumps with layer height because the number of layers with colour changes does. The search must try every layer height; stepping one at a time stopped at 0.16 mm and missed 0.24 mm.
- Grouping layers of one colour gains nothing. Letting the nozzle touch neighbours saves 4 to 8 min but counts as collisions.

## Reordering

- Without `--max-rise`, `gbench` found 4,056 toolhead collisions. Restore state comments (`LAYER_HEIGHT`, `LINE_WIDTH`) at seams. Reuse a change block only if it purges enough. The final unload is not a colour change.

## Choosing

- Colour is scored apart from the sliders; tied to quality, gold was printed in red. Grey next to black takes an off colour rather than vanish.
- Colour wishes (`--colours`, `[defaults] colours`): a spool passes for a colour up to a CIEDE2000-based mismatch of 25 (`filaments.WRONG_COLOUR`). Clear
  passes only for clear, though it is the "nearest" thing to white by the numbers (13), so it is ruled out by name in `suits`. A new spool in a wrong colour
  is never suggested; wrong loaded parts are penalised, and among results, lost detail ranks below wrong colour, which ranks below the score (`winner`).
- Only spools that can be printed count as "owned" for a colour: the support spool is white and once passed as white filament.
- Named colours are mid-tones picked against the real spools: brown is #8B5A2B so the wood spool passes (a redder brown let bronze pass and not wood).
  Nothing owned passes for orange, navy, purple or pink.
- The colours a plain STL or 3MF gets for telling parts apart are not wishes: only colours from the model or the user are.
- With "Engineering Plate" under `[loaded]`, none of the loaded PLA may be printed (Bambu's profiles), so a print with every swap declined comes out entirely
  in the olive ABS. The boarding pass then loses all its colours; the report says so in one line per problem.
- `look.py` counts detail that is missing, not letters that fill in. On the 0.6 mm hot end the boarding pass reads 0.16% missing while its smallest text is
  hard to read ("BOARDING" looks like "BOAPDING"). Look at the picture, not only the percentage.

## Printer

- 2026-12-18. After the last connection retry, `printer.connect` now adds a Local Network hint for
  macOS `EHOSTUNREACH`. The warning flows through `loaded` to printer.py and autoprint.py. The regression
  test simulates that error, a refused connection, and a non-macOS host without contacting a printer.

- 2026-12-18, handle follow-up. Bambu Studio showed the printer online and idle while all four
  TCP attempts from Codex immediately returned macOS error 65 (No route to host). The address matched
  Studio's established local connection. Enabling Local Network for ChatGPT, the app hosting Codex,
  restored live status in 1.2 s (olive ABS in A3, 85% left). No evidence that longer retries were needed.
  Reopening the sliced package through Studio's File > Open restored a blank preview with a disabled
  Print plate button. Confirmed smooth plate, 0.6 mm, 7.05 g total including 0.19 g support, 19m54s,
  and Print plate enabled. The physical plate still needs checking.

- MQTT over TLS, port 8883, user `bblp`, password = access code; one `pushall` request. The certificate is checked against Bambu's own. Status works in normal mode.
- Its Wi-Fi sleeps, so the first connection may fail. It cannot report the plate or the real hot end. Other brands show as plain "PLA".
- The code is in the keychain and worked on 2026-12-18 (docs/CLI.md).

## Limits

- X1C: 500/500/20/30 mm/s, 20000 mm/s² in XY; toolhead radius 68 mm, 4.2 mm above the nozzle tip. Every PLA on 0.2 mm: 2 mm³/s.
- PolySonic's 24 mm³/s is Polymaker's figure from a longer hot end. TPU is not allowed in the AMS. Carbon fibre needs a hardened hot end; the 0.2 mm is stainless.

## Private data (2026-12-18)

- The repository is meant to become public. `projects/`, `prints/` and `runs/` are Git-ignored: they hold private models, their G-code and pictures of them.
  G-code and thumbnails show a model's text even where a text search finds nothing.
- The boarding pass sample is now fictional: text, initials, QR code (an example.com link), names inside the 3MF and thumbnails. The untouched originals
  are in `projects/private_boarding_pass/`; never copy them out. Its lettering is a 5×7 dot font with one box per horizontal run of dots, so it was
  rewritten by decoding the boxes and building new ones at the same size.
- On 0.4 mm the smallest grey "N"s (0.27 mm dots) print close to "M" at 85% too. Only looking at a crop shows it.
- The printer's address is in the macOS keychain (account `printer-address`), no longer in `runs/`. `[printer] address` in config.toml is refused.
  Tests stand in for `security`; they never touch the real keychain.
- Before each push: the repository is public. Commit nothing from `projects/`, and name no private model in the docs. The user is fine with their
  e-mail address on commits.

## Old files

`tools/` and `result.json` are leftovers of the first attempts. Nothing uses them.

## CI (2026-12-18)

- `.github/workflows/tests.yml` runs on demand on one `macos-26` machine. Four parallel jobs did not work well:
  two waited more than 10 minutes for a machine. The two sample jobs that ran passed in about 6 minutes each.
  The full run on one machine is not yet confirmed.
- Linux is possible (Bambu Studio has Ubuntu builds of 02.08.02.61) but not tried. The app path is fixed in the code,
  and the tests skip when it is absent.

## Linux CI (2026-12-18, branch `linux-ci`)

- `tests-linux.yml` passed on the first run (ubuntu-24.04, Bambu Studio 02.08.02.61, `xvfb-run`).
  `BAMBU_STUDIO` and `BAMBU_RESOURCES` set the app location (`scripts/bambu.py`).
- One run each: test step 559 s on Linux, 636 s on macos-26. One run is not enough to compare speed.
- 6 of 9 sample results were identical. Boarding pass quality and speed: 1 quality point, 1 s. Cup quality:
  Linux chose 0.12 mm layers (1h46m, quality 85), Mac 0.16 mm (1h20m, quality 82). Cause not known. Run each
  system twice to separate a platform difference from a search that is not deterministic.
- Once on the Mac, a `stock_0.6` slice stopped with no CPU use for 30 minutes and the tests waited. The slice
  calls appear to have no time limit. After `kill`, the tests passed.
- Second pair of runs, on `main` after the merge: both passed. Test step 451 s on Linux, 571 s on the Mac. Cup quality was
  the same on both (1h20m, 0.16 mm, 82). So the earlier 1h46m Linux result does not repeat: the search can change between runs.
