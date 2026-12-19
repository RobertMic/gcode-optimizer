# Preparing functional parts (2026-12-18)

Back to [FINDINGS.md](../FINDINGS.md).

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

## Plates, bridges and removal (2026-12-19)

- The scan reads only the chosen plate, with the objects where Bambu Studio puts them. The same test body on
  plates 1, 2 and 3 of one project gave the same region in bed coordinates.
- A support setting of the object wins over the setting of the project. The scan reports it (`object_settings`) and
  warns if it turns off a support that the shape needs.
- `bridge_mm` and `removal` are estimates from 0.5 mm probes. They do not know the filament, the cooling or the
  strength of the support. No print has tested them, so they only inform and do not change the choice.
