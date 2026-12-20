# From a model to a print

1. Put your working 3MF or STL in `projects/`. Create the folder if needed. Git ignores it and automated
   tests, CI and verification runs skip it. Each print you explicitly prepare still gets the usual checks.
2. One command prepares it:

   ```bash
   python3 scripts/autoprint.py projects/MODEL.3mf --want quality,speed --open
   ```

3. It asks the printer what is loaded, slices the model with dozens of settings, checks and times every one, and
   reorders the colours of the best.
4. If other parts you own would print it better, you are asked whether to swap them. Yes, no, or only some.
5. The result opens in Bambu Studio. You look at Preview and press **Print plate**. Nothing is sent to the printer before that.

LLMs get the same instructions from `.agents/skills/optimize-3d-print/SKILL.md`: open this folder in Codex,
the ChatGPT desktop app or Claude Code and ask for a print. ChatGPT in a browser cannot run it, because the
work happens on this Mac.

To save usage when you change the tool, assistants follow `.agents/skills/delegate-work/SKILL.md`: an expensive
model plans, a cheaper one carries out the plan.

For a computation that makes the Mac slow, assistants follow `.agents/skills/run-remote-job/SKILL.md`: `./dev job` runs it on GitHub.
All that goes there is public, so models go without names, or encrypted.

## Designing a new model

Ask the assistant for the part, with photos. It follows `.agents/skills/design-3d-model/SKILL.md`:

1. It asks for measurements and shows you a numbered list of requirements. You approve the list.
2. It writes a script in `projects/`. `cad/design.py` builds the model, checks each requirement with numbers and draws it.
3. It repeats this until all checks pass. Values that nobody measured give only a `_draft.3mf`.
4. You print a small piece to test the fit and tell the assistant what you measured.
5. While the design changes, `./dev examine` slices each version on GitHub and says how fast, good and strong it is, what can go wrong, and what
   changed since the version before. A private model goes there encrypted.
6. The 3MF goes through the steps above.

The checks of the design show shape, fit and free space. They do not show strength. The examination gives a score for strength, to compare
two versions. It is not a load in newtons.

## Different goals for parts of a model

Parts of a model can have their own goal. Say, for example: "the lettering on top must look good, the base must be strong, and the rest can
be fast". The assistant finds the places and gives each region its own sliders, or the exact settings of an earlier print (next section).

- A region is a shape in the model: a box, a cylinder or any closed 3D model that you draw. It can also be a range of heights over the full plate.
  Regions can be side by side at the same height.
- A layer has one height everywhere. If a region needs thin layers, all of the print has thin layers there. This costs time.
- A shape must end a little outside the surface that it is for, at least 0.5 mm. If not, a thin strip there prints with the other settings. The
  report warns about this at the sides of the shape, but not above and below it.
- Where the side of a region goes through the model, there can be a visible line, and the part is weaker there. The report says for which regions.
- Each region with its own sliders makes the search longer.
- The report shows each region with its settings. No part is printed this way yet, so examine the first one well.

Commands: [CLI.md](CLI.md#own-settings-for-a-region---region).

## Keeping a fit that works

Pins, holes and snap fits can change when other settings print them. If an earlier print fits, a test piece or the full part, tell the
assistant: "the pins fit, keep them the same and print the rest fast". It saves the settings of that print in a small file, the
lock, and uses them only where you need them. The sliders decide the rest.

- Keep the finished `.gcode.3mf` of the print that fits. The lock comes from it.
- Use the same hot end, filament, plate and drying. The tool refuses another hot end or filament.
- The lock applies only in the shape that you give it. But the full layer gets the layer height of the lock.
- The report shows what is different in that region, and warns if only the earlier print had a brim.

Example from the G-code of an ABS part: 1h42m and not 2h46m, with the same pin sizes. Two boxes around the pins had the lock, the base was strong,
and the top had good quality. No part is printed with a lock yet, so check the
fit of the first one. Commands: [CLI.md](CLI.md#the-same-fit-again-a-lock).

## What matters to you

Three sliders, 0 to 100: `--speed`, `--quality`, `--strength`. Defaults are in `config.toml`.

- **Only the balance counts.** 100/100/100 is the same as 50/50/50. Leaving one low is what lets the others win.
- `--want quality,speed` is a shortcut for "pick two" (80/80, the third 15). `--want strength` picks one.
- The sliders choose the layer height, speed of visible surfaces, walls, top and bottom, and infill,
  and whether another hot end or filament is worth suggesting.
- Something that costs no time is always taken. A thin card is nearly solid anyway, so it comes out strong
  even with strength at 15.

| Score | What it is | What it is not |
|---|---|---|
| Time | Bambu Studio's slice, timed by `gbench` | |
| Quality | Fine detail kept in the worst spots (against your finest hot end), layer lines, speed of visible surfaces | A look at a real print |
| Strength | Bending stiffness against a solid part, from walls, skins and infill, less a little for thick layers | A load rating |
| Colours | How close the filaments come to the model's colours | |

### Colours

Colours are matched by default. A white box is never offered black filament: the suggested spool is one that passes
for white, and if what is loaded has none, the report says which part would come out in which colour and `--open` waits.
You can still say no to the swap and print the file as it is.

```bash
python3 scripts/autoprint.py projects/box.stl --colours white --open
```

When you only care about the part itself, say so:

```bash
python3 scripts/autoprint.py projects/bracket.stl --want strength --colours any --open
```

`--colours` also takes one colour per colour of the model (`white,black`). To make `any` the normal case, set
`colours = "any"` under `[defaults]` in `config.toml`; `--colours match` then asks for matching once.

Settings that lose more than half of the model's detail are refused at any slider position. If the hot end that is
fitted cannot do better, you get the best it can do, with a clear warning.

## Body presets and supports

For example, to prepare a strong ABS part in its current orientation, run

```bash
python3 scripts/autoprint.py projects/part.3mf --material ABS --want strength
```

| Priorities | Automatic body preset | Walls and infill | Outer wall speed | If the project uses automatic brim |
|---|---|---|---|---|
| `--want strength` | `solid` | At least 6 walls, 100% aligned rectilinear | Up to 50 mm/s | 5 mm outer brim |
| `--want strength,speed` or `--want strength,quality` | `functional` | At least 4 walls and 40% infill | Up to 80 mm/s | 5 mm outer brim for ABS and ASA |
| `--want quality,speed` | `standard` | Search the usual range | Chosen by the search | Leave unchanged |

Use `--body standard`, `--body functional` or `--body solid` to choose separately from the sliders.
An explicit brim setting stays in place. Use `--keep wall_loops,sparse_infill_density` to preserve
specific project settings. A solid part takes more material and can warp. Check bed contact and
layer orientation for the expected load.

By default, `--supports auto` scans for downward faces up to 40° above horizontal. With a clear
path to the bed, it can add build-plate-only supports. It preserves existing enabled or manual support
settings, also those of a single object. If another surface blocks the path, the report flags the area.
Use `--supports everywhere` only if you can remove the supports afterward. Use `--supports project` for advice alone,
`--supports plate` to force the plate-only setting or `--supports off` to disable support.

In `report.md`, match the XY coordinates to the bed in Preview. Check the layers just below
each overhang. A listed support height means the slicer placed material nearby. It cannot prove
full coverage. For a flat underside that is held at both ends, the report gives the bridge span. A short
bridge may need no support. The report also tells if support on the model has a straight way out. These are
estimates from the shape. The scan reads only the chosen plate. It can miss small features, and it skips
models with negative parts, support blockers or support enforcers. Inspect the preview whenever the scan
is unavailable.

The detail section points to outline, height or colour changes compared with your finest hot end.
It excludes removable material such as supports and brims. To inspect thin lines more closely,
run `python3 scripts/look.py projects/part.3mf prints/part/part.gcode.3mf` for a Bambu project.

## Swapping parts

The print is always prepared for what is on the printer first, so you can say no to everything. Then the rest of
your inventory is tried:

- **Hot ends**: finer for detail, wider for speed.
- **Filaments**: a better colour, a kind that suits the model, faster or tougher plastic. Spools that are loaded
  already are preferred. TPU is only suggested for the external holder and for prints in one colour.
- **Plate**: only if the filament must not be printed on the one that is there.

A swap has to earn its trouble. Each part must make the print clearly better, and swapping only to save time has to
save more minutes than it takes (`[swap_minutes]`).

| Option | Meaning |
|---|---|
| `--use hotend=0.4,A4=pla-jade-white` | Yes: prepare the print as if these were on the printer |
| `--decline all` | No: work with what is loaded and suggest nothing |
| `--decline hotend` | No to this part, but suggest others. Also `plate`, `filament`, a slot, a filament id or a size |
| `--material TPU` | The part has to be this kind of plastic |

If Bambu has no settings for what is loaded, such as TPU on the 0.2 mm hot end, slow and careful ones are made up and
the report warns you. Only what would do damage or cannot work is refused: carbon fibre through the soft 0.2 mm hot end,
TPU through the AMS, support material as the model, and a plate the filament must not touch.

## config.toml

- `[loaded]`: the hot end, plate and spools on the printer now. The plate decides the bed temperature, so keep it
  right. The printer cannot tell which plate is on it, or which hot end really is.
- `[inventory]`: every hot end, plate and filament you own. Delete what you no longer have.
- `[defaults]`: the sliders when a run does not say.
- `[swap_minutes]`: how long swaps take you.

```bash
python3 scripts/config.py
```

shows both lists, with the short id of every filament. After swapping something, record it:

```bash
python3 scripts/config.py loaded hotend=0.4 A4=pla-jade-white
```

## Reading the printer

`python3 scripts/printer.py` shows what is loaded. It asks the printer directly over your network, as Bambu
Studio does; Bambu Studio's command line cannot. It sends one status request and has no other command in it.
It needs the printer's access code, from one of two places:

- **Keychain** (`access_code_from = "keychain"`). Run this once and type the code from the printer's screen:

  ```bash
  security add-generic-password -U -s gcode-optimizer -a printer-access-code -w
  ```

- **Bambu Studio's saved copy** (`access_code_from = "bambu-studio"`). Nothing to type.

The printer's address is found by itself and then kept in the keychain too, so it is in no file. Only if the printer
cannot be found does `python3 scripts/printer.py` ask you for it (printer screen, Settings > WLAN). You can also save or
replace it yourself:

```bash
security add-generic-password -U -s gcode-optimizer -a printer-address -w
```

The code is only sent to a device that proves with Bambu Lab's certificate that it is one.

The printer knows only two things for sure: a Bambu spool, by its chip, and an empty slot, by its sensor. There it wins over
`[loaded]`, and you get a warning if they differ. For each other spool, only `[loaded]` counts, not the name that is set on
the printer. If `[loaded]` has no entry for it, or names a Bambu spool, the script stops and asks you what it is. If the
printer is off, `[loaded]` is used, with a warning.
`python3 scripts/printer.py --save` writes the Bambu spools and the empty slots into `[loaded]`.

If you see **No route to host** on macOS, check **System Settings > Privacy & Security > Local Network**
for the app running the optimizer. For example, Codex running inside ChatGPT needs ChatGPT's permission
even when Bambu Studio is connected. Retry `python3 scripts/printer.py` and check for a fallback warning.

**Matching colours.** Each colour goes to the closest loaded one, but colours that differ in the model are kept
apart where possible: grey text on white becomes black, not white. A spool that does not pass for the colour is
reported as wrong. Different kinds (PLA and ABS) are never mixed.

Every command and report field is in [CLI.md](CLI.md). To check that the access code is in the keychain without
showing it:

```bash
security find-generic-password -s gcode-optimizer -a printer-access-code >/dev/null && echo set || echo "not set"
```

## What you get, in `prints/<model>/`

| File | Use |
|---|---|
| `<model>.gcode.3mf` | Open this to print. *Slice plate* is greyed out, *Print plate* is active. |
| `<model>_project.3mf` | The editable project with the chosen settings. Slicing it again drops the colour reordering, unless the hook below is set. |
| `report.md`, `report.json` | The question about swaps, time, slots, warnings, and other settings from fast to fine. |
| `preview.png` | The plate as Bambu Studio renders it. |

Bambu Studio shows a "Customized Preset" notice for presets it does not ship, such as PolySonic.

## Other options

| Option | Meaning |
|---|---|
| `--filaments project` | Use the project's own filaments, not what is loaded |
| `--filament "NAME"` | One preset for everything. The run stops if it must not be printed on the loaded plate, and names the plate to put on |
| `--copies 4`, `--copies gold,white` | Copies on one plate, or one copy for each colour ([how](CLI.md#copies)) |
| `--keep wall_loops,layer_height` | Leave these settings of the project alone |
| `--region box:0,0,3,20,20,12=quality`, `--region 3:12=FILE.json` | Give a shape or a range of heights its own goal, or the settings of an earlier print, so that it fits the same ([how](CLI.md#own-settings-for-a-region---region)) |
| `--humidity wet` | The spools were in humid air. Also `dry`, `normal`, a percentage, or one slot: `A4=60`. Without it: the percentage from the AMS, or 50% if the AMS sends none |
| `--plate N`, `--out DIR`, `--tries N` | Which plate, where to, how many settings to try (45) |

## Rules for the model file

- A 3MF or STL in millimetres, watertight, at most 250 mm on each side. Bambu Studio projects work too.
- One object per colour, touching but not overlapping. In a 3MF each `<object>` needs a `pid`/`pindex` into a
  `<basematerials>` with a `displaycolor`. With STLs: `base.stl:#F7F7F5 text.stl:#171717`.
- Every layer with several colours costs over a minute per filament change. Keep colours in few layers.

## What is checked

- Bambu's limits for machine, flow, temperature and layer height.
- The nozzle and toolhead never touch printed plastic after reordering.
- Reordering leaves every bead where the slicer put it.
- Printer G-code and limits are Bambu's factory values, and scripts inside an incoming 3MF are removed.

The report also lists possible problems under "Possible problems": stringing, long bridges, short layers, a wet filament.
These are estimates. They do not stop a print.

To see the heat and the movement of a print, make a page and open it in a browser:

```bash
python3 scripts/simulate.py prints/NAME/NAME.gcode.3mf --here --page prints/NAME/simulation.html
```

This `accurate` mode is a first version. No test print has proved its numbers, so use it to compare two versions of a print.
The test parts in [TEST_PARTS.md](TEST_PARTS.md) must show how good it is.

It uses 2 cores for up to 30 minutes; `--estimate` in place of `--here` says how long. The page has the print in 3D, a slider for the layers
and a list of the risks. It needs no internet. It contains the form of your model, so keep the page of a private model on this Mac.

If the report says "WRONG MATERIAL", no loaded spool of the plastic that you asked for can be used, and the file is for another plastic.

If reordering fails a check, Bambu Studio's order is used and the report says why. Check bed adhesion,
bridges and support placement in Preview before printing.

## Testing

The cheap tests run here in about five minutes. They slice nothing and use the efficiency cores:

```bash
python3 tests/run.py --quick
```

Everything that slices runs on GitHub, so that it does not slow this Mac down. It starts by itself for each branch that is
pushed, and takes about 6 minutes. `main` takes only a commit that passed there and contains the latest `main`.
The commands, the rules and what we know about it are in [CI.md](CI.md).

If GitHub is down, `python3 tests/run.py --yes-the-meat-bag-said-its-ok` runs everything here. It uses all processor cores
for some minutes.

Each change has its own folder in `.claude/worktrees/` and its own branch, so that sessions do not get in each other's way.
`./dev new NAME` makes them, `./dev list` shows them, and `./dev merge NAME` tests, merges and removes them.
This folder stays on `main`: it is the copy you print with. Your `projects/`, `prints/` and `config.toml` stay here.
The repository is public, so what is pushed can be read by anyone: never commit anything from `projects/`.

When a working model reveals a bug or an interesting result worth verifying again, move the original
`.3mf` or `.stl` from `projects/` to `tests/samples/` and commit it. The suite then tests it at three slider positions.
Leave generated files in `prints/`.

## Slicing in Bambu Studio yourself

Bambu Studio can run a script after every slice. To get the reordering when you press *Slice plate*, put this
line in **Process → Others → Post-processing scripts** and save the preset:

```
/opt/homebrew/bin/python3 /path/to/gcode-optimizer/scripts/bambu_hook.py
```

Put the full path of this folder in place of `/path/to/gcode-optimizer`.

It asks for permission the first time. Turn the prime tower off, or there is nothing to reorder. The time shown
stays the one from before reordering; `runs/bambu_hook.log` has the real one.
