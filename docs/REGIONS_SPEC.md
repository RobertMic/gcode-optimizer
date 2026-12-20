# Different settings for different parts of a model: Specification

Version 0.3, 2026-12-20. Agreed with the user. Section 10 shows what is built.
The language is ASD-STE100 Simplified Technical English.

## 1. Purpose

A test piece must fit like the final part, but the rest of it only has to be fast. Until now one set of settings applied to the
whole print. This specification makes these things possible:

- A part of the model (a **region**) gets its own settings. The rest of the print follows the sliders.
- The settings of a sensitive part stay the same from one print to the next (the **lock**).
- The print uses methods that Bambu Studio does not have: two layer heights at one Z, and mixed priming.

A region is geometry: a box, a cylinder, any closed mesh, or a range of Z. It never depends on a type of model. An LLM can suggest
regions. The user decides.

## 2. Why equal sliders do not give an equal fit

The sliders are goals, not settings. The search slices many variants of one model and takes the best one. The best one is different for
each shape, and the search also stops at a time limit. Thus a test piece and the final part get different layer heights, speeds and
accelerations with the same sliders. A lock copies the settings, and does not search for them again.

## 3. The lock

| No. | Decision |
|---|---|
| L1 | A lock is one small JSON file. It holds the full value of each setting that has an effect on the fit, not only the changed ones. |
| L2 | It also holds the hot end, the filament, the plate and the version of the slicer. |
| L3 | The region is not in the lock, because the fit surface is at a different place in each model. |
| L4 | It works in both directions: from the final part to a test piece, and from a good test piece to the final part. |
| L5 | A value never changes silently. A different hot end or filament stops the run with the reason. |
| L6 | After slicing, the tool measures both prints in the G-code and reports each difference (the **fit match**). |
| L7 | A lock file of a private model stays in `projects/` or `prints/`, which Git ignores. |

The slicer keeps settings at three levels, and the lock follows them:

| Level in Bambu Studio | Examples | What the lock does |
|---|---|---|
| Region | speeds, line widths, number of walls, infill; also the layer height | Sets them only in the region |
| Print: acceleration | outer wall, inner wall, top surface, infill | Sets them only in the region, in the G-code after slicing |
| Object and print: other | type of wall generator, hole and contour compensation, seam, first layer | Sets them in the full print, because the slicer has one value |

Bambu Studio makes a joint in the walls where two regions with different wall speeds touch in one layer. A range of Z has no such joint,
because each layer is completely in one region. A shape has this joint where its side goes through the model, if the walls on the two sides are
different. The report says so. Accelerations change in the G-code and make no joint.

The time of a layer depends on the full layer. If a layer is too quick, the slicer decreases the speed to let it cool. Thus a small test
piece can be slower than the final part with the same settings. The fit match shows this.

## 4. Layer heights

Each height between the limits of the hot end is permitted. These are the heights that you should use (from Bambu's profiles):

| Hot end | Limits | Usual heights |
|---|---|---|
| 0.2 mm | 0.04 to 0.14 | 0.06, 0.08, 0.10, 0.12, 0.14 |
| 0.4 mm | 0.08 to 0.28 | 0.08, 0.12, 0.16, 0.20, 0.24, 0.28 |
| 0.6 mm | 0.12 to 0.42 | 0.18, 0.24, 0.30, 0.36, 0.42 |
| 0.8 mm | 0.16 to 0.56 | 0.24, 0.32, 0.40, 0.48, 0.56 |

Use a different height only for a good reason. The usual reason is to meet the edge of a region: the slicer does not end a layer at that
edge by itself. Then divide the distance evenly. For 0.28 mm, use 2 × 0.14 mm and not 0.12 + 0.12 + 0.04 mm. The report gives the reason.
Two heights do not need a whole ratio. They only have to meet where plastic lies on plastic.

## 5. Two layer heights at one Z

The rule for the order is **lowest top first**: of all the layers that can come next, print the one with the lowest top. The nozzle then
never goes below plastic that is already there. Heights must meet at the bottom and the top of a region, and at each interlocked edge.

| Method | How | Cost |
|---|---|---|
| A, flat joint | Cut the model into two objects that touch. Each has its own layer height. Bambu Studio slices it. | The joint is weak. A region in the air needs a column down to the plate. |
| A, with fingers | The same, with teeth at the joint that alternate by height: one layer group goes in, the next one out. | More walls. The strength must be shown. |
| C | `gopt` joins a fine slice and a coarse slice in one part, with an interlocked edge. | New path cutting. The most work. |
| B | Outer walls from a 0.12 mm slice, the rest from a 0.24 mm slice. No regions. | Slopes need care. The flow limit can remove the gain. |

Decisions: build A first. Then try to get the advantages of C with the fingers. If that is not sufficient, build C. **Do not leave this
out.** B is a good feature and comes later.

- Bambu's own `interlocking_beam` ignores parts of the same filament and works only in one object. Thus we cut the teeth.
- The gain is mostly in the outer walls: 0.24 mm at 100 mm/s puts down twice the plastic per second of 0.12 mm. Fine infill at 300 mm/s
  is already at the flow limit of 12 to 16 mm³/s.
- `gbench` needs a new check for the quantity of plastic at a joint: gaps and too much plastic.
- `gopt` finds what is directly below a piece only in the layer before it (`la + 1 == lb`). With different heights per object this can miss
  plastic. Correct this before method A.

Strength: use published studies first. They are in [findings/joints.md](findings/joints.md). For a flat joint `gbench` uses 60% of solid
plastic, marked as an estimate. A pull test by the user is only necessary if a joint carries a real load, or if fingers and C look equal.

## 6. Priming after a filament change

No method is the best one for a full print. `gopt` must know them all and mix them. For each change it takes the cheapest safe one:

1. **Hidden plastic**: infill and inner walls that nobody sees, if there is enough and the colour does not show through. It can collect the
   infill of several layers.
2. **Flat pad** at the back of the plate. 45 mm³ is about 13 × 13 mm at 0.28 mm.
3. **Short tower** that grows only when it is needed.
4. **Normal tower** beside the model, as Bambu Studio makes it.
5. **No priming**, with a warning.

An example: pads for the first layers, then infill, then a short tower, because the pads are too low for the lid, then a normal tower.

- A pad can be much lower than the model if it is more than 68 mm away in Y: it is clear of the toolhead and the rods. Nearer, plastic
  within 68 mm may be at most about 3 mm higher. The model may then be about 175 mm deep.
- **The lid is a hard limit** (C4, 90 mm). A pad or tower can be at most 90 mm below the top of the print. A print below 90 mm needs only
  pads. `gbench` checks this today and a test proves it. `gopt` must also plan with it.
- A tower cannot start in the air. Thus `gopt` plans backward from the last change. A print of 250 mm needs about 160 mm of tower.
- Different types of plastic need separate towers.

## 7. Several regions, each with its own settings

A print can have any number of regions, also side by side at the same height: `--region PLACE=SOURCE`, one time for each region. PLACE is a box, a
cylinder, a closed mesh or a range of Z.

| No. | Decision |
|---|---|
| R1 | The source of the settings is a lock (an earlier print) or sliders (a goal). Both use the same mechanism, so they can be mixed in one print. |
| R2 | For sliders, the tool searches as if the full model had this goal. It takes the settings of the best result for the region. Then it searches the settings of the rest with all regions in place. |
| R3 | The scores of a region are those of the full model with its settings. `gbench` does not score a part of a print. |
| R4 | If shapes overlap, the last one wins. A shape wins over a range. Ranges must not overlap. Each lock or range starts exactly where the user asks, if the layers before it can be made to fit. If not, the report says where it starts. |
| R5 | Between two regions the print has the settings of the rest. |
| R6 | Bambu Studio has one value for some settings (section 3). If two locks need different values, the run stops and says which. Sliders never change these settings. |
| R7 | Each region is stored in the G-code as a full lock. Thus `lock.py save` can copy any region of a finished print. |
| R8 | A shape goes into the project as a modifier mesh of Bambu Studio. `lock.py` then writes its accelerations into the G-code. |
| R9 | A layer has one height over the full plate. A lock sets it for its full layers, also outside its shape. A shape with sliders takes the height around it. An own layer height in a shape is stage 2. |
| R10 | The tool looks if the slicer used the shape (the width of the outer walls in the G-code), and if a shape ends just inside a surface of the model. |

## 8. Limits that never change

Bambu's limits for the machine and the filament apply in each region. No check becomes weaker for a region.

## 9. Risks

| Risk | What we do |
|---|---|
| The layers below the fit surface also have an effect on it | Start the region about 1 mm below the surface |
| More walls start on top of infill | The same 1 mm. The risk checks of `gbench` also look at it |
| The layer time is different, thus also the heat and the shrinkage | The fit match reports real speeds and layer times |
| A colour or an old spool of the same filament shrinks differently | The lock cannot see this. Use the same spool |

## 10. Order of the work

| Stage | Content | State |
|---|---|---|
| 1 | Lock file, ranges of Z, local speed and acceleration, fit match | Built (2026-12-19): `scripts/lock.py`, now used with `--region`. A real part is sliced with it and looked at (2026-12-20), but not printed yet |
| 2 | Method A: flat joint, then fingers. Measure the time. Correct `gopt` as in section 5 | |
| 3 | Method C, only if the fingers are not good enough | |
| 4 | Mixed priming: infill and pads first, then towers | |
| 5 | Method B | |
| 6 | Several regions, each with a lock or its own sliders (section 7) | Built (2026-12-20): `--region`. Done before stage 2, because stage 2 needs several regions |
| 7 | Regions of any shape, side by side at the same height, with one layer height for each layer | Built (2026-12-20): `scripts/shapes.py`. Not printed yet |
