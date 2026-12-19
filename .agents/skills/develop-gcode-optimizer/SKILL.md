---
name: develop-gcode-optimizer
description: Change, fix, extend or test the gcode-optimizer project itself (its Python scripts, the Rust tools gbench and gopt, its docs, skills and tests), including adding a command or option. Use when asked to develop or debug this tool. Not for preparing a print; that is optimize-3d-print.
---

# Develop gcode-optimizer

## Before you start

1. Read `AGENTS.md` and `docs/FINDINGS.md`. Its "To do next" is where the last session stopped.
2. Other sessions may be editing. Look at what changed recently, edit small parts, and copy a file before replacing it.
   `docs/SIMULATOR_SPEC.md` is a separate piece of work: no simulator code until the user says so.
3. For more than a few small edits, split the work as `.agents/skills/delegate-work/SKILL.md` describes.

## Rules

- Bambu's limits are hard limits. Never loosen a check to make something pass.
- Nothing may start a print or change the printer. Never press Print. Never ask for or show the access code.
- `scripts/` uses Python 3.11+ without packages. README.md lists what each file does.

## Adding or changing a command or option

1. The code, and the docstring at the top of the script (`--help` prints it).
2. `docs/CLI.md`: the option, exit code or report field.
3. `.agents/skills/optimize-3d-print/SKILL.md`, if an LLM has to know **when** to use it or what to tell the user.
4. `docs/WORKFLOW.md` if the user would use it; the tool list in README.md if it is a new file.
5. A test in `tests/`. Keep local models in Git-ignored `projects/`, outside test, CI and verification
   sample discovery. Promote a source model to `tests/samples/` when its result merits regression coverage.

`tests/test_docs.py` fails when an option is missing from `docs/CLI.md`, a script from README.md, a link leads nowhere,
the keychain commands drift from `printer.py`, or something private lands in the docs or scripts.

## Verify after every change

```bash
python3 tests/run.py --quick
```

while working (about a minute); `python3 tests/run.py NAME` runs one sample print. Do not run the whole suite on the Mac.
Before you finish, run it on GitHub: commit to a branch, push it, then

```bash
gh workflow run tests.yml --ref BRANCH
```

and `gh run watch RUN_ID --exit-status` in the background (docs/WORKFLOW.md, "Testing"). The repository is public: look at
what you are about to push, and never commit anything from `projects/`.

After changing Rust, build first: `cd verifier && PATH=/opt/homebrew/opt/rustup/bin:$PATH cargo build --release`.
After changing the time model: `python3 scripts/calibrate.py runs/n04 runs/polysonic`.

**Then look at a print.** Passing tests and good scores have hidden broken letters before.

```bash
python3 scripts/autoprint.py inputs/boarding_pass.3mf --want quality,speed --decline all
```

```bash
python3 scripts/look.py inputs/boarding_pass.3mf prints/boarding_pass/boarding_pass.gcode.3mf --crop 8,48,62,8 --crop 15,7,50,10
```

- Open the PNGs it names. Read every word, check the QR code, gaps and colours. Missing detail should be under 0.3%; from 0.6% letters are broken.
- After changing the reordering, compare `<name>_project.3mf` with `<name>.gcode.3mf`: 0.0% may differ.
- After changing the search or scores, slice a full grid of layer heights with `sweep.py` and check that the search finds the best one.
- After changing the packaging, open the file in Bambu Studio, with the user's permission: it must open in Preview with "Slice plate" grey and
  "Print plate" active, and show the right time, colours and plate. Do not press it.

## Document everything you discover

The user asked for this: write down as much as possible, so that a future session can pick up where you left off. Before you finish, add to
`docs/FINDINGS.md` what you learned, how you know it, what did not work, and update "To do next". Keep this instruction in this skill.

Done means: the full suite passed on GitHub, you looked at a print, the docs match the code, and the findings are written down. Say plainly what you did not check.
