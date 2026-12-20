# Test parts for the risk checks

Five small prints show if the risks of the simulator agree with reality. The limits of these risks are estimates until then.
Only a person can print them. The tools never start a print.

## Print

1. Write the parts:

   ```bash
   python3 scripts/testparts.py
   ```

2. Make a file for each part. Use the plastic that is loaded and that the plate permits:

   ```bash
   python3 scripts/autoprint.py prints/testparts/card.stl --material ABS --decline all --supports off --colours any
   ```

   If the report says `WRONG MATERIAL`, stop: the file is for another plastic.
3. Print the file. Keep the lid and the door closed for ABS. Stay near the `bar` in ABS: it can come loose.
4. Measure, and write the result in the table below. Note the plate, the hot end and the temperature of the room.

ABS needs the Engineering Plate here. Bambu's preset does not permit PLA on that plate.

## Measure

| Part | Risk | Measure |
|---|---|---|
| `card` | R8 | While the plate is hot: which corners are loose, and how high. A sheet of paper is 0.1 mm. |
| `tower` | R3 | The width at 2, 5 and 9 mm height. Take a photo of the top. |
| `sag` | R5, R8 | How far the bridges of 10, 20 and 40 mm hang down in the middle. Which overhangs (45, 55, 65, 75°) curl up or look rough. |
| `strings` | R1, R2 | The number of strings between the towers. Take a photo. |
| `bar` | R7, R2 | During the print: at which height a corner comes loose. When cold: the length, the holes and the pins, each in X and Y, and a photo of both ends. |

## Predictions and results

All predictions: 0.6 mm hot end, voxels of 0.4 mm, 2026-12-19. PLA is calculated for the High Temp Plate.

| Part | Predicted for ABS | Predicted for PLA | Measured |
|---|---|---|---|
| `card` | No lift. The plate holds it with 0.49 of 0.90 MPa. | No lift (0.20 of 1.35 MPa). | |
| `tower` | Soft: 157 °C below the nozzle (limit 116), from layer 5. | Soft: 125 °C (limit 70), from layer 4. | |
| `sag` | The bridge of 40 mm hangs 1.0 mm. A corner lifts 0.4 mm. | The bridge hangs 1.1 mm. No lift. Soft places: 87 °C (limit 70). | |
| `strings` | No strings. A wall goes out 0.07 mm. | No strings. A wall goes out 0.13 mm. Soft: 96 °C (limit 70). | |
| `bar` | **Comes loose at a height of 9.6 mm.** The ends lift 1.8 mm or more. | The ends lift 0.11 mm. Soft places: 103 °C (limit 70). | |

What each result can correct:

- `card` and `bar` in PLA: the limit of the lift (0.1 mm) and the bond to the plate.
- `bar` in ABS: if it stays on the plate, the bond of ABS is too low in the material file, or slow creep of the plastic removes tension.
- `tower`: if it keeps its shape, the limit of the soft layer is too strict.
- `sag`: the sag of a bridge, and at which angle an overhang curls.
- `strings`: the model has no moisture, so it predicts no strings. If there are strings, R1 of the `fast` mode must stay in front.
