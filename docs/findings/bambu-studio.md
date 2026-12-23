# Bambu Studio (02.08)

Back to [FINDINGS.md](../FINDINGS.md).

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
- 2026-12-20, seen on the Mac: `open -a BambuStudio FILE` starts a second process when Bambu Studio already runs. The first window kept its old
  file, so it looked as if the open had failed, and a second try made a duplicate. Computer use listed only the windows of the first process.
  Proof without a picture: `lsof -p PID` shows the unpacked G-code in `bamboo_model/.../TIME#PID#.../Metadata/plate_1.gcode`, and
  `cmp` showed that it is the same as ours. The steps are in the optimize-3d-print skill.
- A `.gcode.3mf` prints our G-code only if it holds no geometry (`--min-save`). With geometry it opens as a project and is sliced again.
- The command line cannot query a printer and fills in a flat purge of 280 mm³. The app's rule gives white to black 134, black to white 574 (`purge.py`).
- It refuses a process preset not made for the printer: set `print_compatible_printers`. The purge table must be N x N for N filaments.
- A binary STL without an early byte above 127 is read as text and fails. Preset names may contain "/".
- Its own slices sometimes break the layer height limit (bridges, tower), so candidates are judged against the slicer's own baseline.
- `gbench` against Bambu's estimate on 40 slices: without heating waits: mean -2.4%, worst -6.8%; with them: mean +1.8%, worst +5.1%. Bambu's figure includes heating.
- Each plate of a project gets the temperature of its own plate type, and the G-code names that type. Proved by a slice in CI (2026-12-19).
- A project puts its plates on a grid: `ceil(sqrt(n))` columns, 1.2 bed widths apart, with the next rows toward -Y. An object is on the plate
  that lists it. A support setting of the object wins over the project's: `enable_support=0` on one object gave no support there. Both proved in CI
  with a project of three plates (2026-12-19).
- **Two slices of one model are not exactly equal.** On 2026-12-19 three GitHub machines sliced `boarding_pass.3mf` with the same settings:
  3h44m14s, 3h44m15s and 3h44m18s, with the same quality and strength. The gain of one variant differed by up to 12 s. Do not trust a smaller gain from one slice.
- A copy from `scripts/anonymize.py` slices the same as its original, within this difference (`boarding_pass.3mf`, the first two times above).
- 2026-12-20. The number of a filament in a sliced file is not an AMS slot. The print window matches each filament to a slot: the type must be equal, then the same
  filament id wins, then the nearest colour (`DevMapping.cpp`, version 02.08.02.61, read in the public source, not tested in the window). It ignores that a
  spool is clear, so opaque white should match a clear spool with the colour #FFFFFF.

## Settings for a part of the height (source of 02.08, read 2026-12-19)

For boxes, cylinders and meshes, see “Regions of any shape” below.

- `Metadata/layer_config_ranges.xml` gives a range of Z its own settings: `<object id="N">` with N = position of the object in the
  model from 1, then `<range min_z max_z>` with `<option opt_key="...">`. It accepts `layer_height` and each setting that Bambu keeps per
  region (walls, speeds, infill, shells). It ignores settings of the object or the print, such as wall generator, wall order and accelerations.
- A part with its own value wins over a range. A range wins over the object.
- The slicer gives a layer the height of the range at its middle. A layer does not stop at the edge of a range. Thus `lock.py` calculates
  thinner layers below the region, so that a layer ends exactly there.
- Accelerations are in the G-code as `M204 S`, only when the value changes. First layer, outer wall (also overhang wall), inner wall, top
  surface and sparse infill have their own; all other lines use `default_acceleration`. A value of 0 means the default. Short travel has its own value.
  `lock.py` writes these lines again in the region. Tried on a cached slice: no other line changed, checks C1 to C10 passed.
- First look at a sliced part with a lock (2026-12-20, a private ABS part 36 mm tall with two lying pins on supports, 0.4 mm hot end; not printed):
  the lock came from a print of 2h46m (0.12 mm layers, 6 walls, 100% infill) and applied from 20.5 to 32 mm.

  | | Time | Pin 1, width x height | Pin 2, width x height |
  |---|---|---|---|
  | earlier print, which fits | 2h46m | 9.70 x 8.88 | 7.60 x 9.48 |
  | fast, with the lock, `--body functional` | 1h49m | 9.70 x 8.88 | 7.61 x 9.48 |
  | fast, without a lock, `--body functional` | 1h16m | 9.70 x 8.68 | 7.54 x 9.52 |

  Sizes are from `measure.py` on the G-code. The distance between the pins was 33.80 mm in all three. Speed, acceleration, fan and layer time
  of the walls in the region were equal to the earlier print. Part of the time saved comes from less infill and fewer walls below the region.
- Several regions (2026-12-20): `layer_config_ranges.xml` takes any number of ranges for each object. `--region` writes all of them, and one
  `; fit_lock = ` line for each region into the G-code. A region from sliders gets all settings that a range accepts, not only the ones that the
  search changed. If not, values of the rest, such as the infill pattern, would apply in it.
- Look at a print with three regions (2026-12-20): the same part, 0.4 mm hot end, ABS, 36 mm tall. The rest had speed 100, strength 40 and
  `--body functional`. Regions: `0:6=speed=0,strength=100`, `20.5:32=` the lock, `34:=quality`. The result takes 2h18m.
  The two regions with sliders cost 29 minutes more than the lock alone (1h49m).
  Layer height, walls, infill and acceleration changed at each border, and nowhere else. The lock region was equal to the earlier print
  (`lock.py compare`), and the pins were equal to 0.01 mm (`measure.py`). The search with 5 tries took 37 seconds on the Mac.
  `look.py` said that 2.44% of the detail was missing. The pictures show that only lines of the brim and the support differ.
  So this number is not useful for a part with one colour and supports.
  Above the first region, Bambu Studio adds solid lines ("Floating vertical shell") from 6.28 mm. The print with only the lock has them from 8.6 mm.
  The cause is not examined.
- Not examined: what a region with 100% infill does directly above sparse infill (its first layer has gaps below it), and how visible the
  line is where the layer height changes.
- The same look found a gap: the earlier print had a brim and the new one had none, and nothing said so. `lock.py` now stores `brim`, and the
  report warns. It does not force a brim, because a test piece and a part can need different ones.

## Regions of any shape (2026-12-20)

From Bambu's source code, and from slices with version 02.08.02.61.

- A shape goes in as a modifier: a mesh object, a `<component>` in the object of the model, and a `<part subtype="modifier_part">` with its settings in
  `model_settings.config`. It carries walls, infill, widths, speeds and shells. It does not carry layer height or accelerations.
- A modifier wins over a range of heights and over the own values of a part. Where two overlap, the later one wins.
- **Bambu Studio ignores some modifiers when the object also has ranges of heights.** `trafo_for_bbox` in `PrintApply.cpp` moves the box of each part to
  X0 Y0 before it looks if a modifier touches the model. The boxes are then not in the same place. A small modifier away from the middle
  has no effect, and nothing says so. Seen with boxes around a pin in a range from 20.5 to 32 mm: without the range they worked. `shapes.wide` adds two needles of
  0.01 mm beside the model, so that the box of the shape is larger than the model. Then all shapes worked. The user's own modifiers do not get this; the report warns.
  A lock in a shape also writes ranges, because it sets the height of full layers. The warning first forgot this (corrected 2026-12-23).
- The slicer cuts each layer at its middle. If a shape starts exactly there, rounding decides. `shapes.TIE` moves each shape down by 0.001 mm,
  so that Bambu Studio and `lock.py` agree.
- The walls of two regions are printed without a cut only if number of walls, wall speeds, widths, gap fill, bridge speed and some more are equal
  (`Layer::has_compatible_layer_regions`, the list is `shapes.JOINED`). If not, each side gets its own closed walls along the border.
- X and Y of the G-code are not those of the plate: add `extruder_offset` (2 mm in Y).
- With `independent_support_layer_height`, the first `; LAYER_HEIGHT:` after `; CHANGE_LAYER` can be the distance to a layer of support. The height of the model's
  layer comes in a second one after `; FEATURE:`.
- **A shape that ends just inside a surface makes a bad strip.** Found in a picture of a layer: a box was 0.75 mm too narrow for a pin. The sides of the pin got their own
  thin walls with the fast settings, and all numbers of the region still looked right. `shapes.missed` now finds this before slicing, and the report warns.
  It looks at the sides only, not above and below the shape.
- **Look at a sliced part with shapes** (2026-12-20, the same private ABS part with lying pins; not printed): a box with the lock around each pin, a box with strength 100
  in the base, a range with quality at the top, the rest for speed. 1h42m. The same lock over the full width took 1h49m, the print that the lock came from 2h46m.
  `measure.py`: depth and full width of the pins are within 0.01 mm of that print, and so are the distances. Between two heights, the round sides differ by up to 0.04 mm,
  because the layers do not start at the same Z. The pictures show each region in its place.
  Limit: all layers at the height of the pins are 0.12 mm over the full width, so most of the time saved is outside these heights.
