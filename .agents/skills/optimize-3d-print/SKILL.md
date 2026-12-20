---
name: optimize-3d-print
description: Turn a 3D model (3MF or STL) into a checked, fast, ready-to-print Bambu Studio file for the user's Bambu Lab X1 Carbon, using what is loaded in the printer, and suggest swapping the hot end, filament or plate when something else they own would print it better. Use when asked to print, slice, speed up, strengthen or prepare a model, or after generating one to be printed, also when a part must fit the same as an earlier print while the rest prints fast. Not for other printers, and not for designing a model.
---

# Optimize a 3D print

One command slices the model with many settings, checks and times each, and writes a file the user opens in
Bambu Studio. The user reviews it and presses Print. You never do.

Run everything from the project's root folder (the one that holds `config.toml`). The commands start Bambu
Studio's command line and talk to the printer on the local network, so in a sandbox they need permission to
run outside it.

Every command, option and report field: `docs/CLI.md`, or `--help`. If the report's `setup` is not null, the printer cannot
be read until the user does something (its access code is missing or refused, or it was not found and no address is saved):
show the user that text. They run the command themselves; never take the code.

## 1. Find out what matters

There are three sliders, 0 to 100. Only the balance between them counts: 100/100/100 equals 50/50/50.
Turn what the user said into one of these. Ask only if you cannot tell.

| The user wants | Use |
|---|---|
| Nothing in particular | no option (defaults in `config.toml`) |
| Looks good, does not take forever, strength does not matter (cards, signs, decoration) | `--want quality,speed` |
| A part that holds load | `--want strength`, or `--want strength,speed` |
| A quick test fit or draft | `--want speed` |
| The best it can look, time does not matter | `--quality 100 --speed 10 --strength 20` |
| Something in between | `--speed N --quality N --strength N` |

If the part must be a certain plastic (bends: TPU; heat or outdoors: ABS), add `--material TPU`. Only do this when
the user said so or the use demands it, and tell them.

`--want strength` selects a solid body with at least six walls and 100% infill. Combining strength
with speed or quality selects at least four walls and 40% infill. Check `body`, `walls`, `infill` and
`brim_type` for the actual choices. Use `--body standard` for the unrestricted search or `--keep`
for project settings the user wants preserved.

If `risks` has `short_layer_time` (R3) and the user wants to know more, offer `python3 scripts/simulate.py FILE --estimate`. Then, only
if they agree, the same with `--here`: it uses 2 cores for up to 30 minutes and shows if the small area really stays soft. It also calculates if the part comes off the plate, sags or moves into the path of the
nozzle. Tell the user that these movement results have low confidence: this mode is a first version and no real print has confirmed it (docs/TEST_PARTS.md).
If the user wants to see the result, add `--page prints/NAME/simulation.html` and give them the file. It contains the form of the model: do not publish the page of a private model.

To compare versions of a model that is not finished, use `./dev examine` (the design-3d-model skill, step 7): it slices on GitHub and makes no file to print with.

If the report says `WRONG MATERIAL`, say this first: the file is not for the plastic that the user asked for. Give the reason from the report, and
what they can change (plate, spool or hot end). Do not present that file as the result they asked for.

If the user says that a spool was in a humid room or in a dry box, add `--humidity wet`, `dry` or a percentage, also for
one slot (`A4=60`). Do not ask: without the option, the AMS value or 50% is used.

Default `--supports auto` scans for overhangs and can add plate-only support. Use `--supports project`
to preserve project settings, `off` to disable support, or `plate` for normal automatic supports from
the bed. Consider `everywhere` only where supports starting on the model can be removed: `removal` is `side`,
or `narrow` and the user agrees. Never for `closed`. A short `bridge_mm` can print without support.

### Colours

Colours are matched unless the user says otherwise, and are not traded for speed or strength.

| The user says | Add |
|---|---|
| Nothing about colour, and the model has colours | nothing |
| "A white box" | `--colours white` (STL: `box.stl:white`) |
| "Red lid, black base" | `--colours` with one per colour of the model, in the model's order |
| "Colour doesn't matter", "I just need it strong" | `--colours any` |
| "Four of them" | `--copies 4` |
| "One in gold and one in white" | `--copies gold,white`, with one colour for each copy; `gold,gold,white` for two in gold |

Use `--copies`, not a second model with the parts side by side: only then does each brim get the colour of its copy. If the run stops
because the copies do not fit, tell the user how many fit, and ask how to divide them. For a spool with a special look (Silk, Sparkle),
check in `filaments` that the report chose it.

Someone who asks only for strength may still want a colour: use `any` only when they say colour does not matter, or
ask. If the model has no colour and it is plainly something they will look at, ask which colour.

## 2. If you are making the model

Follow `.agents/skills/design-3d-model/SKILL.md`. For a model from another tool, these rules apply:

- 3MF or STL, millimetres, watertight, at most 250 mm on each side.
- One object per colour, touching but not overlapping. In a 3MF give each `<object>` a `pid`/`pindex` into
  `<basematerials>` with a `displaycolor`; colours on single triangles are ignored. With STLs pass
  `base.stl:white text.stl:#000000`.
- Run `python3 scripts/printer.py` first and design with the colours that are loaded.
  `python3 scripts/config.py` lists everything else the user owns.
- Keep details at least as wide as the hot end that should print them (0.4 mm for the 0.4).
- Put colours in as few layers as possible. Every layer with several colours costs over a minute per change.
- Do not add slicer settings.

## 3. Run it

```bash
python3 scripts/autoprint.py projects/MODEL.3mf --want quality,speed --open
```

It takes one to three minutes and always prepares the print for what is on the printer now. Then it looks at the
rest of the inventory. `--open` shows the result in Bambu Studio, unless there is a question to answer first.
Other options: `--filament "NAME"` (ignore what is loaded), `--filaments project` (keep the project's own),
`--keep wall_loops,layer_height` (leave these project settings alone), `--plate N`, `--out DIR`.

**If parts of the model need different things, suggest regions yourself.** `--region PLACE=SOURCE` gives a part of the model its own
settings, one time for each region. The sliders of the print decide the rest. PLACE is `box:X0,Y0,Z0,X1,Y1,Z1`, `cylinder:X,Y,RADIUS,Z0,Z1`,
any closed mesh (`FILE.stl`, `FILE.3mf`) or `LOW:HIGH` (all of the model between two heights). SOURCE examples: lettering or a curved top
`quality`, a thin neck or a hook that carries load `speed=0,strength=100`, a fit surface `projects/TEST.lock.json`.

- Find the places in the model (CAD script or mesh), not by guessing. Tell the user each region, its goal and the reason.
- Use a shape if only one place needs it, and a range if all of the model at that height does. Regions can be side by side at the same height.
- Let a shape end 0.5 to 1 mm outside the surfaces that it must have. Its sides must go through the model only where a line and a weaker joint do no harm.
  If the report warns that a region ends inside the model, make it larger and slice again.
- **A layer has one height over the full plate.** A lock gives its layer height to the full layer, also outside its shape. A shape with sliders takes
  the layer height around it; for thinner layers add a range at the same heights. Tell the user this, because it decides how much time a shape saves.
- If the project has the user's own modifiers, a lock or a `LOW:HIGH` can make Bambu Studio ignore the small ones. The report warns: tell the user, and look at them in Preview.
- Look at the region in the G-code before you say that it is good: `measure.py` for sizes, `look.py` or Preview for thin strips beside the shape.
- Strength: a part breaks at its weakest place. A strong region helps only if the load is there. If the load goes through the full part, use the sliders of the print.
- Do not make a region for a small gain. Each change of settings can leave a visible line on the wall, and each region makes the search longer.
- Read `regions` in the report, and tell the user the settings, the real place and the `border` of each region. No part is printed this way yet.

**If a part of the model must fit something, and an earlier print of it fits** (a test piece or the full part): do not trust
equal sliders, they can choose other layers and speeds. Offer the lock yourself, also if the user does not know it. The region
then prints as before, and the rest can be fast:

1. `python3 scripts/lock.py save prints/TEST/TEST.gcode.3mf projects/TEST.lock.json --region PLACE`, with the place of the fit surface in that print, in mm on the plate.
2. Add `--region PLACE=projects/TEST.lock.json`, with the place of the same surface in this model. Suggest the region
   yourself from the model (a box around each pin, hole, thread or snap fit), add about 1 mm on each side, and tell the user which places you chose.
3. The sliders now decide only the rest of the part. If the part carries a load, keep strength up: `--speed 100 --strength 0`
   makes everything outside the region weak.
4. Read the report. Tell the user each entry of `differences` of that region and of `regions.whole_print`, and each warning about the plate or the
   brim. If the earlier print had a brim and this one has none, slice again with `--body functional` (ABS, ASA) or `--body solid`:
   a corner that lifts changes the fit.
5. Compare the sizes of the fit surface: `python3 scripts/measure.py EARLIER.gcode.3mf NEW.gcode.3mf --box=X0,Y0,Z0,X1,Y1,Z1`.

Use the same hot end, spool, plate and drying as before. Another hot end or filament stops the run: then print without the lock, and
say that the fit needs a new test. Details: docs/CLI.md, “The same fit again”.

### More than one Bambu Studio can be open

`--open` and `open -a BambuStudio FILE` start a new Bambu Studio process for each file when one already runs. The old window
keeps its old file. So do not assume that the first window, or the first process, is the correct one:

- Open the file one time. If a window shows another file, do not open it again: that makes a duplicate.
- Find the process that has your file, then compare its G-code with yours. No output from `cmp` means that they are the same:

  ```bash
  ps ax -o pid,etime,command | grep "[M]acOS/BambuStudio"
  lsof -p PID | grep plate_1.gcode
  unzip -p PRINT_FILE Metadata/plate_1.gcode | cmp - "PATH_FROM_LSOF"
  ```

  In `PATH_FROM_LSOF`, the folder name must contain `#PID#`. A process can also hold the file of another one.
- Computer use can show only the windows of the first process. If your file is not in its list, say that you did not see the window.
- Tell the user which title to look for, and which old windows hold another file. They could print the wrong one.
- Close only a duplicate that you started, by its PID. The other windows are the user's.

### The plate

Some filaments must not be printed on some plates. The tool never changes the plate, and neither do you: the user does it by hand.

- The error `WRONG PLATE` stops the run before it slices. Tell the user which filament is not for the loaded plate and which plate to put on. Wait until
  they say that it is on the printer. Then run again with the `--use 'plate=...'` from the message.
- The warning `WRONG PLATE` comes with a file: the tool used another loaded spool. Say this first, with the spool that it used. Ask if the user
  wants to change the plate or to keep this file.
- If the user says that a plate is damaged, do not write it into `config.toml`. Leave that plate out of what you suggest.

## 4. If there is a `question`, ask it

The last line of output is JSON. When `question` is not null, other parts from the user's inventory would print
this better. **The user decides. Never pick an answer for them, and never swap silently.** Ask, with:

- each entry of `swaps`: `part`, `from`, `to`, `why` and `minutes`. They may accept some and decline others.
- `as_loaded` against `with_swaps`: time, quality, strength, colours.
- `as_loaded_problem` and `still_to_know`, if there are any.

| Answer | Do |
|---|---|
| Yes | Run `if_yes`. |
| Only some | Run `if_yes` with only the accepted `use` values in `--use`. |
| No | Nothing to prepare. Open it with `open -a BambuStudio PRINT_FILE` and go on to step 5. |
| No, and `required` is true | What is loaded cannot print this at all. Say why (`as_loaded_problem`) and stop. |
| "Not that one, what else?" | Run step 3 again with `--decline` and the part: `hotend`, `plate`, `filament`, a slot (`A4`), a filament id or a size (`0.2`). Several with commas. |

If `wrong_colours` is not empty, say which part comes out in which colour before anything else. `owned` null means they
have no spool that passes for it: say so, name what they would get instead, and ask whether that will do or whether they
want another colour (`--colours`). Declining a swap still leaves them a file, but never call it fine or open it without
saying the colour is wrong.

A decline holds for this print. Do not argue or ask again. If the user says up front to use what is loaded, run
step 3 with `--decline all`.

After a yes, give them `before_printing` as a checklist. Once they say the parts are on the printer, and not
before, run `after_swapping`. It records them in `config.toml`, so the next print starts from there.

`other_hotends` lists what the rest would give. Mention one if it suits what the user said they want.

## 5. Report back

`report.md` beside the print file says the same as the JSON in prose. On failure the JSON is `{"error": ...}` with
exit code 1. Tell the user:

1. `with_heating` (Bambu Studio shows about the same, within a couple of minutes), against `stock`, and `stock_means`.
2. `before_printing`: what to change on the printer first, if anything.
3. `hotend`, `plate_type`, and `filaments`: which slot prints which colour. Repeat every `wrong_colours` entry.
4. **Every entry in `warnings`**, in plain words. Missing colours and an unread printer are the usual ones.
5. `risks`, if there are any: name the problem and the height or object, and call it possible, not certain. Those with low confidence
   are estimates that no test print confirmed. For a wet filament, tell the user to dry it first.
6. One or two `alternatives`, if a small change in time buys much better quality or strength.

`quality_score` and `strength_score` are estimates for comparing settings of one model. Never present them as
measured strength, and never promise that a part will hold a load. Distinguish the support recommendation
from the actual setting and sliced paths. Check `support.regions` for nearby `support_z_mm` on each
critical overhang. A null value means unconfirmed and an absent field means unchecked. Use `detail_regions`
to explain where outlines, height or colours changed. If `lost_strokes.lost_count` is not 0, look at those
places with `look.py` before you call small text legible. Have the user review coverage, fit and adhesion
in Preview. Nearby paths alone cannot establish complete coverage.

## Never

- Press Print, or send anything to the printer. `printer.py` only reads, and it must stay that way.
- Ask for, print or store the printer's access code. If the code is missing or refused, show the user the setup
  steps at the top of `scripts/printer.py` and let them do it.
- Edit a G-code file by hand or skip a failed check. If no setting passes, say so.
- Change the inventory in `config.toml` without being asked. Record what is loaded only when the user says it is.

## If something goes wrong

| Message | Do |
|---|---|
| `No route to host` on macOS | Check System Settings > Privacy & Security > Local Network for the app running the script (e.g. ChatGPT or Terminal). Retry `python3 scripts/printer.py`. |
| `could not read the printer` | It used `[loaded]` in `config.toml`. Say so and ask the user to check the slots. |
| `config.toml says ..., but ...` | The entry is wrong: the slot has a Bambu tag of another spool, has no tag, or is empty. Tell the user. For a changed Bambu spool or an empty slot, offer `python3 scripts/printer.py --save`. |
| `change the setting on the printer` | The type that is set for the slot is not the type of the spool. Tell the user to change it on the printer, or to select the slot by hand in Bambu Studio. |
| `WRONG PLATE` | The filament must not be printed on the loaded plate. See “The plate” in step 3. |
| `copies of ... do not fit on the plate` | Tell the user how many fit. Ask how to divide them between prints. |
| `too coarse for this model` | The fitted hot end cannot draw the details. The file is sound but will look poor. Say so clearly. |
| `sparse_infill_pattern` at 100% | Check the input and locked settings. Use `alignedrectilinear` for solid infill. |
| `has no settings for` | Bambu does not support this filament on this hot end; careful settings were made up. It may clog. Say so. |
| `ask the user which filament is in A4 ...` | The spool has no Bambu tag and `[loaded]` does not name it. Ask the user. Never guess, also if the printer shows a name. Then run the command in the message. If the spool is not in the inventory, ask for the brand, type and colour, and add it. |
| `do not know which filaments are loaded` | Printer off or not set up. Offer `--filaments project` or `--filament "NAME"`. |
| `holds sliced G-code but no model` | They gave a finished print file. Ask for the project or the model. |
| `most of the model's detail is lost` | Details are thinner than the hot end can show. A smaller hot end, or make them bigger. |

Keep local working models in `projects/` (create it if needed) and generated files in `prints/`.
Git ignores `projects/` and automated tests, CI and verification skip it. Move a model to `tests/samples/`
only when an interesting result warrants regression or verification coverage.

To change a script, follow `.agents/skills/develop-gcode-optimizer/SKILL.md`.
