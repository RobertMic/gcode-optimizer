# Designing models

Back to [FINDINGS.md](../FINDINGS.md).

## Our tool (2026-12-19)

- The LLM writes a build123d script. `cad/design.py` checks it. Two fit tests are printed: see below.
  The gaps of 0.2 mm (tight) and 0.4 mm (easy) in the skill are still first values. 0.5 mm for a cup is tested.
- `scripts/` stays without packages. `uv` keeps Python 3.12 and the packages in `cad/.venv` (452 MB).
- build123d 0.15 does not install VTK. The pictures come from our own numpy and Pillow code.
- Measured on the Mac: the first import of build123d took 36 s. After that a check takes about 2.7 s, or 4.1 s with pictures.
- The first real draft passed all its own requirements, but an opening touched the top edge of a wall. The
  automatic wall check found 0.09 mm. The requirement list alone did not find it.
- The wall check uses samples. It can miss a small thin spot. Nothing here calculates strength.
- A `guess()` marks a value that nobody measured. While one is left, the output is `NAME_draft.3mf`.

## Sizes from photos (2026-12-19)

- A tape that touches the part and lies in the same plane gives about 1 mm. A tape that bends, slants or stands in front of the
  part gives no safe value. Keep `guess()` for those.
- A calliper photo with a dark display gives only about 1 mm from the scale. For a tight fit, ask for the number on the display.
- Ask for hole spacing as two numbers: the width of one hole, and outer edge to outer edge across both holes. The spacing is the
  second minus the first.
- A pin that must grip: split it, and make it 0.1 mm thicker than the hole (9.7 mm in about 9.6 mm is right). Check the stand without the pins for overlap, and
  check that the pins do overlap the hole.
- A fit test can load the full model script and cut a piece from it. Then both always have the same sizes.
- A spoken tape size is rounded ("about 1 cm"). Compare it with a ratio in a photo: distance between two holes divided by
  the hole width does not need a scale. Here the photo showed an error of 2 mm in the spoken sizes.
- When a hole distance is not sure, make one pin round and one pin narrow. Do not cut the sides of a round pin flat: its corners
  stay on the circle and touch the hole almost immediately (9.2 mm pin, 1.5 mm cut from each side, 9.6 mm hole: only 0.3 mm of
  play). Use the area that two circles share, one moved `play` to the left and one to the right. It has the full `play`, and
  0.8 mm costs only 0.07 mm of height on each side. Check it: move the pin by `play` and look for overlap.
- Put gauge pins in the fit test, each 0.5 mm thicker (0.2 mm is better for a press fit: 0.5 left the size open). The user
  finds the hole width without a calliper. Make each pin loose, with its own grip: in a row on one bar, the other pins hit the
  wall and no pin goes in. Check a gauge in use too, with the machine around it, not only its shape.
- A split pin that prints on its side has a slot that is open on two sides. `--supports auto` gives support from the plate
  only, so the upper half of the pin had none. `--supports everywhere` gave support in the slot. Both
  test pieces were printed with it.
- Print the fit test in the same plastic as the final part. The preset for Bambu ABS has `filament_shrink` 100%, so the
  slicer does not correct shrinkage, and a size that fits in PLA can be different in ABS.

## Fit test of the first part (printed 2026-12-19)

Bambu ABS, 0.6 hot end, 0.42 mm layers, Engineering Plate. The user tried the pieces by hand. Nobody measured them.

- A round seat with 0.5 mm of gap on each side of a 70 to 74 mm cup: "perfect".
- The gauge pin of 9.5 mm went into the hole a little loose. The pin of 10 mm did not go in. So the hole is about 9.6 to 9.7 mm.
  The tape said 10, the calliper photo 9.
- Two pins 32.5 mm apart went in only with force: the holes are farther apart. The sharpest photo gives distance / hole width
  = 3.49, thus 33.5 to 34 mm. A blurred photo gave 3.61 to 3.67. Use the sharpest photo, and measure along the line through
  both holes. The new distance (33.8) is printed and right.
- A gauge pin gives the scale for such a ratio. Together they replace a calliper.
- The 12 mm gauge pin went in fully, so the holes are at least 12 mm deep. The user had guessed 10.
- The piece with the two pins sat 2.8 mm above the surface that the part must rest on. A tape had given the height of the holes.
  A photo of the printed piece in its place gave the error: the known width of the piece (64.6 mm = 657 px) is the scale.
  Compare heights at the same distance from the camera. The new height (32.4 in place of 29.5) is printed and right.
- That piece was too short to reach the surface, so the user could only estimate the height. A fit piece must touch each surface
  that sets a dimension. Then the user can feel if it rests or not.
- The second test piece (same day, same settings) lies flat on both surfaces. A split pin of 9.7 mm in a hole of about 9.6 mm
  goes in with a little force and "stays super well". Vibration over a long time is not tested.
- Two small test prints (about 30 minutes each, without heating) replaced the calliper.
- The pins lie flat, so the layers set their height. `scripts/measure.py` measured them in the G-code of the fit test (0.6 hot end, 0.42 mm
  layers) and of the full part at 0.6 / 0.18 and 0.4 / 0.12. Width and distance agree within 0.05 mm. The height differs by
  -0.18 to +0.24 mm. So another hot end or layer height changes this fit only a little. The full part is not tried yet:
  write here how it fits. The two halves of a split pin count as two bodies; `--gap 4` joined them.
- The LLM chose the sliders for the full part without a question, to keep the tested layer height. The user wanted strength, then
  quality, and could change the hot end. Ask for the priorities first. The G-code can show if the fit changes.
- For the full part, `--want strength,speed` chose 0.3 mm. `--speed 100 --quality 0 --strength 40 --body functional` gave the
  tested 0.42 with the same 4 walls and 40% infill.
- With strength first and quality second (`--strength 100 --quality 60 --speed 10 --body solid`), the 0.6 and 0.4 hot ends have the
  same strength score (81). The 0.4 gives quality 84 in place of 72, and 2h51m in place of 2h01m. The 0.2 needs 11 hours.
- `--keep layer_height` on our own `_project.3mf` (0.6 hot end) failed: "too large line width 0.570000". Probable cause: the tool
  also slices for the 0.2 hot end, and the 0.57 mm lines stay in that project.

## Flat hand tool with a long slot (2026-12-19)

- Solid PLA, 4 mm thick, flat on the plate, no support. With strength 100, quality 80, speed 5, the 0.4 (0.12 mm) and 0.6 (0.18 mm) hot ends
  have the same strength score (91). The 0.4 gives quality 84 in place of 74, and takes 30 minutes in place of 24.
- A 2.4 mm slot is 2.40 mm wide in the G-code of both hot ends. Nobody measured the printed width.
- Printed on 2026-12-20: three pieces, 0.4 hot end, 0.12 mm layers, 6 walls, 100% infill, outer brim, High Temp Plate. One in Bambu PLA Sparkle,
  then one in Bambu PLA Silk and one in PolySonic PLA on one plate. The user says that all three are "great". The 2.4 mm slot takes the flat end
  of a tube that also goes into a metal slot of about 2.2 mm. So 2.4 mm works for that end in these three plastics. Its thickness is not
  measured (the model uses 1.8 mm), so do not use this as a value for a gap on each side. How long the tool lasts is not known.
- Copies: a second script loads the first one with `design.load` and puts the bodies side by side, with one colour for each. The tool then reorders
  the plate: three colours on three parts needed 4 filament changes. Give each part its colour in both scripts, or the copies get random colours.
- Ask which dimension is wrong before you change one. "It does not fit" was the length of the slot, not its width.

## Other ways (read on the web, 2026-12-19; not tried)

- SOLIDWORKS: control by an LLM needs Windows and a license. Onshape has an official MCP server for FeatureScript in
  early access. It writes custom features, not full parts.
- [build123d-mcp](https://github.com/pzfreo/build123d-mcp) does a similar job to our tool. Its `verify_spec` does not check the
  absolute position of holes and leaves pockets, ribs and fillets unverified. We did not use it: an MCP server adds
  tokens to each session and works with fewer assistants.
- Its author reports that the same model made 100% valid parts with it and 88% without it (CADGenBench, June 2026).
- CADSmith (arXiv 2603.26512): a closed loop with measurements cut the mean shape error from 28.37 to 0.74. Pictures
  alone were not sufficient.
- P3D-Bench (arXiv 2606.11152): code can run and draw well, and still have the wrong geometry.
