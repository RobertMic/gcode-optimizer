# Limits

Back to [FINDINGS.md](../FINDINGS.md).

- X1C: 500/500/20/30 mm/s, 20000 mm/s² in XY; toolhead radius 68 mm, 4.2 mm above the nozzle tip. Every PLA on 0.2 mm: 2 mm³/s.
- PolySonic's 24 mm³/s is Polymaker's figure from a longer hot end. TPU is not allowed in the AMS. Carbon fibre needs a hardened hot end; the 0.2 mm is stainless.
- The chosen speeds can be above the flow limit of the filament (measured 2026-12-19: ABS, 16 mm³/s, 0.6 mm hot end, 0.42 mm
  layers). The file asked for 300 mm/s for inner walls and infill. The G-code has about 70 mm/s, because the slicer applies
  the limit. The print is safe and the time is correct, but the reported speed is not real.
- In the same print the outer wall was set to 83 mm/s and the limit is about 79 mm/s (bead 0.57 × 0.42 mm, 0.20 mm²). Thus each
  faster outer wall setting gives the same speed, and only the acceleration changes. `quality()` uses the `finish` setting and
  not the real speed, so its scores can show a difference in speed that does not exist. To do: see [FINDINGS.md](../FINDINGS.md).
