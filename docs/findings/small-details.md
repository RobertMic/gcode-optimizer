# Small details on a wider hot end

Back to [FINDINGS.md](../FINDINGS.md).

- `min_bead_width` 50% makes the slicer drop whole strokes. On the boarding pass sample small lettering broke on both 0.4 and 0.6 mm: 0.88% and 1.27% missing. At 85% it is 0.13% and 0.16%
  (measured 2026-12-18).
  Line width stays at 0.38 and 0.57 mm. Found by looking at pictures; the scores had not shown it. `tests/test_look.py` guards it.
- Even so, 0.6 mm makes the smallest grey text hard to read. The QR code looks intact on both; nobody has scanned one.
- `detail_kept` scores edges, so it can prefer the print that lost strokes. `lost_strokes` counts connected strokes
  that are fully absent, as `look.py` does. Boarding pass on 0.4 mm against 0.2 mm (measured 2026-12-19):

  | Slice | `detail_kept` (worst) | Lost strokes | `look.py` missing |
  |---|---|---|---|
  | `min_bead_width` 50%, fast | 0.95 (0.88) | 21, 7.70 mm², 0.49% | 0.61% |
  | `min_bead_width` 85%, standard | 0.93 (0.81) | 3, 0.37 mm², 0.02% | 0.09% |
  | `min_bead_width` 50%, lean, 0.38 mm lines | 0.96 (0.93) | 0 | 0.05% |

  Twelve slices compared with the same nozzle gave no false alarm. The count only warns. It does not change the choice,
  and it does not find gaps that wider lines fill.
- Score detail on the worst areas, not overall: a mostly white card hides lost text. Pure speed once chose a blank card.
