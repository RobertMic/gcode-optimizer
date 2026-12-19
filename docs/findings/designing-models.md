# Designing models

Back to [FINDINGS.md](../FINDINGS.md).

## Our tool (2026-12-19)

- The LLM writes a build123d script. `cad/design.py` checks it. No part from it has been printed yet, so the gaps in the
  skill (0.2 mm tight, 0.4 mm easy) are first values, not results.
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
- A pin that must grip: split it, and make it 0.2 mm thicker than the hole. Check the stand without the pins for overlap, and
  check that the pins do overlap the hole. Not printed yet.
- A fit test can load the full model script and cut a piece from it. Then both always have the same sizes.
- A spoken tape size is rounded ("about 1 cm"). Compare it with a ratio in a photo: distance between two holes divided by
  the hole width does not need a scale. Here the photo showed an error of 2 mm in the spoken sizes.
- When a hole distance is not sure, make one pin round and one pin flat on its sides. The flat pin still holds the height.
- Put gauge pins in the fit test, each 0.5 mm thicker. The user finds the hole width without a calliper. Make each pin loose,
  with its own grip: in a row on one bar, the other pins hit the wall and no pin goes in. Check a gauge in use too, with
  the machine around it, not only its shape.
- A split pin that prints on its side has a slot that is open on two sides. `--supports auto` gives support from the plate
  only, so the upper half of the pin had none. `--supports everywhere` gave support in the slot. Not printed yet.
- Print the fit test in the same plastic as the final part. The preset for Bambu ABS has `filament_shrink` 100%, so the
  slicer does not correct shrinkage, and a size that fits in PLA can be different in ABS.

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
