# Small details on a wider hot end

Back to [FINDINGS.md](../FINDINGS.md).

- `min_bead_width` 50% makes the slicer drop whole strokes. On the boarding pass sample small lettering broke on both 0.4 and 0.6 mm: 0.88% and 1.27% missing. At 85% it is 0.13% and 0.16%
  (measured 2026-12-18).
  Line width stays at 0.38 and 0.57 mm. Found by looking at pictures; the scores had not shown it. `tests/test_look.py` guards it.
- Even so, 0.6 mm makes the smallest grey text hard to read. The QR code looks intact on both; nobody has scanned one.
- Score detail on the worst areas, not overall: a mostly white card hides lost text. Pure speed once chose a blank card.
