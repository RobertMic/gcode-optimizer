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
- Gap on each side for parts that meet: 0.2 mm tight, 0.4 mm easy. These are first values. Correct them after the test fit.
- A pin under 5 mm, a snap hook and a screw thread in plastic are weak. Prefer a real screw where the object has a thread.
- Nothing here calculates strength. Say so if the part carries a load that can do harm.

## 7. Test fit

While a guess is left, the output is `NAME_draft.3mf`. Do not prepare the full print from it.
For a tight fit, first make a small model that holds only the area that must fit, and print that. Ask the user what they
measured on it, then put the value in `PARAMS`. Write a gap that worked, with filament and hot end, in `docs/findings/designing-models.md`.

## 8. Hand over

Tell the user what was checked, what was not, and which print direction the model has. Show the picture.
Then follow `.agents/skills/optimize-3d-print/SKILL.md` with `projects/NAME.3mf`. A functional part usually needs `--want strength`.

## Packages

Only `cad/` uses packages; `scripts/` has none. `uv` installs them by itself in `cad/.venv` (`brew install uv` gives uv).
Add one only if the model or the tool needs it: `uv add --project cad NAME`. Commit `cad/pyproject.toml` and `cad/uv.lock`.
