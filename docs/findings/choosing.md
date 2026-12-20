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
