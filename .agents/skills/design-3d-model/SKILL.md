---
name: design-3d-model
description: Design a new 3D-printable part as a build123d script, check it with numbers and pictures, and write a 3MF. Use when asked to make, design, generate or change a model, such as a stand, bracket, holder, box, adapter or mount. Best for parts with exact dimensions. Not for slicing or printing an existing 3MF or STL; that is optimize-3d-print.
---

# Design a 3D model

You write a script. `cad/design.py` builds it, checks it and draws it. You repeat this until each requirement passes.
A script that runs and a picture that looks right do not show that the geometry is right. The numbers do.

## 1. Brief

Find out, from the text and photos, then ask the user one time for all that is missing:

- What the part does, and what must not happen (slides, tips, blocks a button).
- Each real object that it touches or goes around, and how it is put in and taken out.
- Loads, vibration, heat, water, food. These decide the material and the print direction.
- Measurements. Say for each one where to put the caliper. Ask only for those that a requirement needs.
  For two holes ask for the width of one hole, and outer edge to outer edge across both. No caliper is needed: a tape gives
  about 1 mm, and the test fit (step 8) finds the rest.

Never read a dimension from a photo and use it as a fact. Use `guess(value, 'what to measure')` for it.
Look for the traps in the photos: a button, a cable, a curved edge, a part that moves.

## 2. Requirements

Write the requirements as a short numbered list: one fact that a number can prove for each. Include the free space to
put the object in and take it out. Show the list to the user and get agreement before you finish the design.
A draft with guesses before that is good: a picture helps the user to answer.

## 3. Build

Copy `cad/template.py` to `projects/NAME.py`. Use `projects/` in the main checkout; Git ignores it, so nothing private is published.

- Put each dimension in `PARAMS`, by name. No bare numbers for anything that was measured.
- Build the part in the position of use. Write the axes and the origin in the first lines.
- Model the real objects in `others(p)`, simply, at their largest size. The checks need them.
- Add one feature at a time and run the tool after each. Do fillets and chamfers last: they fail most often.
- Give each colour its own part. Parts touch and do not overlap.

```bash
uv run --project cad cad/design.py projects/NAME.py
```

## 4. Check the numbers

Write one call in `checks(p, parts, others, c)` for each requirement:

| Call | Shows |
|---|---|
| `c.size(name, part, x, y, z)` | Outer size |
| `c.gap(name, a, b, at_least, at_most)` | Distance between two bodies; overlap fails |
| `c.moves(name, body, [fixed, ...], stops, at_least)` | The body goes along these offsets and hits nothing |
| `c.overlaps(name, a, b)` | Two bodies meet, such as a moved cup and the rim that holds it |
| `c.solid_at(name, part, point, ...)`, `c.empty_at(...)` | Material, or a hole, at exact positions |
| `c.that(name, condition, detail)` | Any other fact |

The tool itself checks: one valid solid for each part, no overlap between parts, closed mesh, at most 250 mm, and no wall thinner than
two lines of the loaded hot end. The wall check uses samples and can miss a small spot. It writes no 3MF if a check fails.
Correct the model, not the check. A requirement changes only if the user agrees.

For a limit that matters, also run the worst case: `--set cup_d=76.5`. Make sure that a check can fail: give a wrong value one time.

## 5. Check the pictures

Read `NAME.png`. It shows all sides, the part in use, the cuts in `SECTIONS` and the print position. Look for what the
numbers do not cover: a feature on the wrong side, a missing hole, a sharp edge to touch. Add a cut through each fit.
If you find a fault, add the check that finds it.

## 6. Make it printable

- `orient(p)` turns the part for the print. Layers are weakest when they are pulled apart: lay pins and hooks flat.
- The tool notes overhangs. Remove them with a 45° slope or another print direction. If one stays, say so: it needs support.
- Gap on each side for parts that meet: 0.2 mm tight, 0.4 mm easy (first values), 0.5 mm for a round object that goes in and out
  by hand (printed, good). Correct them after the test fit.
- A pin that must grip a hole: split it, and make it 0.1 mm thicker than the hole (printed, good). For two holes, make one pin round and
  one lens-shaped, so that a small error in the distance does not stop it. `docs/findings/designing-models.md` says how.
- A split pin that lies flat needs support in its slot: slice with `--supports everywhere`.
- A pin under 5 mm, a snap hook and a screw thread in plastic are weak. Prefer a real screw where the object has a thread.
- Nothing here calculates strength. Say so if the part carries a load that can do harm.

## 7. Examine the print

Slice each version that changes the print, on GitHub and not on the Mac, and read what is fast, strong and risky. Start it in the background, from
the main checkout:

```bash
./dev examine projects/NAME.3mf --accurate --private -- --want strength
```

- Without `--private` the model is public. Use `--private` for all that a person could connect with the user, and if you are not sure.
- It uses `[loaded]` of the last commit. Give the plastic if it matters: `-- --filament "Bambu ABS"`.
- For the next version add `--ref runs/jobs/ID` of the one before: it lists only what changed.
- Change the model for a hard check that fails (or the settings), for a risk, or for a lower score in what the part needs. Then examine it again.
- The risks with "accurate" come from a first version of the simulator that no test print has proved. Use them to compare two versions. Never
  tell the user that a part will or will not come loose, only that the simulator predicts it.
- It makes no file to print with. `docs/CLI.md` explains the fields of the report.

## 8. Test fit

While a guess is left, the output is `NAME_draft.3mf`. Do not prepare the full print from it.
For a tight fit, first make a small model that holds only the area that must fit, and print that:

- Load the full model's script and cut the piece from it. Then both always have the same sizes.
- The piece must touch each surface that sets a dimension. If not, the user can only estimate the error.
- For a hole of unsure width add gauge pins: loose, each with its own grip and its size on it, 0.2 mm apart.
- Use the plastic of the final part. Slice with `--want speed`, and tell the user how long it takes.

Ask the user what goes in, what is loose and what does not touch. A photo of the piece in its place also helps: its known width is the
scale. Put the result in `PARAMS` and print the piece again until it fits. Then remove the `guess()`.
Write a gap that worked, with filament and hot end, in `docs/findings/designing-models.md`.

## 9. Hand over

Tell the user what was checked, what was not, and which print direction the model has. Show the picture.
Before you slice the full part, agree with the user on the order of strength, quality and speed, and ask if they will change the hot end.
A functional part usually needs strength first. Do not choose a faster setting only because the test fit used it.
Then follow `.agents/skills/optimize-3d-print/SKILL.md` with `projects/NAME.3mf`.

If a test piece fits, give the region of the fit the same settings with a lock: `--region`, section 3 of the optimize-3d-print skill.
The rest of the part can then have other settings. Write the box around each fit surface (mm, in the coordinates
of the 3MF, 1 mm larger on each side) in your hand-over, for the test piece and for the part. If a box is not good, write the shape as its own closed
3MF or STL in the same coordinates: `--region FILE.3mf=SOURCE`. Keep the finished file of the test piece: the lock comes from it.

With or without a lock, compare the two in the G-code before the user prints:

```bash
python3 scripts/measure.py prints/TEST/TEST.gcode.3mf prints/NAME/NAME.gcode.3mf --box=X0,Y0,Z0,X1,Y1,Z1
```

A difference in the fit of more than about 0.2 mm is a reason to print the test again. After the print, ask how it fits and write it down.

## Packages

Only `cad/` uses packages; `scripts/` has none. `./dev setup` installs them in `cad/.venv` (`brew install uv` gives uv).
Add one only if the model or the tool needs it: `uv add --project cad NAME`. Commit `cad/pyproject.toml` and `cad/uv.lock`.
