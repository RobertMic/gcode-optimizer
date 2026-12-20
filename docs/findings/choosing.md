# Choosing

Back to [FINDINGS.md](../FINDINGS.md).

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
- 2026-12-19. A gray model with `--colours` gray was planned in olive ABS, although the user owns a gray Sparkle spool. For a spool with a special look, give
  its name: `--filament "Bambu PLA Sparkle"`. For a plate with more colours, use one `--use` for each slot and name
  the colours: `--colours '#E5B03D,#FFFFFF'` (2026-12-20). Do not use `--colours any` there: it can exchange the spools of two groups.
- `--copies` (2026-12-20). Bambu Studio prints a brim in the filament of the object, not of the part. With all copies in one object, all five brims had one
  colour. So each copy is an object of its own, and `gopt` and `gbench` accept that. Each colour in the list is one filament of the project, also
  "any" and "clear", so the number of copies for each colour stays. With `--colours any`, 1 gray and 2 gold became 2 gray and 1 gold.
- The copies are 12 mm apart: two brims of 5 mm and some air. The 18 x 28 mm in the front left corner stay free, so the grid moves if necessary: four
  copies of 100 x 100 mm fit only when it moves to the right or to the back. An auto brim wider than 5 mm is not tested.
- `--filament` and `--filaments project` did not check the plate, so the slicer failed with "Engineering Plate does not support filament 1". Now the run stops
  with `WRONG PLATE` before it slices. When the tool chooses between the loaded spools, it uses one that may go on the plate and warns with the same words.
  The plates that a filament permits come from its Bambu preset: a bed temperature of 0 means no.
- `--copies` with a shape in `--region` stops the run (2026-12-23). `read_model` moves a shape by the distance that the model moved on the plate,
  and with copies there is one distance for each copy. A shape would then cover one copy or none. A `LOW:HIGH` region works: `lock.py` writes the
  layer ranges for each object. Not sliced with copies yet.
