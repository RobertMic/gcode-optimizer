---
name: develop-gcode-optimizer
description: Change, fix, extend or test the gcode-optimizer project itself (its Python scripts, the Rust tools gbench and gopt, its docs, skills and tests), including adding a command or option. Use when asked to develop or debug this tool. Not for preparing a print; that is optimize-3d-print.
---

# Develop gcode-optimizer

## Before you start

1. Read `AGENTS.md` and `docs/FINDINGS.md`. Its "To do next" is where the last session stopped.
2. Make your own worktree and branch, as the next section says. Do this before the first edit.
   `docs/SIMULATOR_SPEC.md` specifies the simulator. No test print has proved its `accurate` mode: read `docs/TEST_PARTS.md` before
   you change one of its limits.
   `docs/FINDINGS.md` says which steps are open, `docs/findings/simulator.md` why it is made this way.
   One change must not include an algorithm and also a check, a limit, a material file or a fault file (13.2).
3. For more than a few small edits, split the work as `.agents/skills/delegate-work/SKILL.md` describes.

## One worktree and one branch for each change

Several sessions work at the same time. The main checkout is the copy the user prints with. Use it only to read:
do not edit code there, switch its branch or commit in it. `projects/`, `prints/`, `runs/` and the user's own edits to
`config.toml` are only there. Never change the user's values in `config.toml` on a branch.

Always use `./dev` for these steps, not your own `git worktree`, `git push` or `gh` commands: it has the checks that protect `main`
and unsaved work. `./dev --help` lists all commands. Run it from the main checkout, or from your worktree without NAME. If `./dev`
cannot do something you need, extend it and its tests.

1. Start from the main checkout. This makes `.claude/worktrees/NAME` and the branch NAME from the latest `main`, and installs
   what it needs (`./dev setup`: the Rust tools and the packages of `cad/`). If the app already gave you a worktree, use that
   one: make the branch, then run `./dev setup`.

   ```bash
   ./dev new NAME
   ```

2. Work and commit in that folder. `./dev list` shows all worktrees.
3. Test on GitHub whenever you want a result. This pushes the branch and waits for the full suite, so run it in the background:

   ```bash
   ./dev ci
   ```

4. Merge only when the user agrees and everything in "Done means" is true. This rebases if `main` moved, waits for the tests of
   that commit, merges it, updates the main checkout, and removes the worktree and the branch. Run it in the background, from the
   main checkout, because it does not remove the folder you are in:

   ```bash
   ./dev merge NAME
   ```

   If it stops, the last line says why. Solve a conflict in the worktree, then run it again. Do not look for a way around a rule.
5. `./dev clean NAME` removes a merged worktree that is still there. It refuses if work would be lost. If only files that Git
   ignores are in the way, look at them, copy what is needed to the main checkout, then add `--force`. Do not remove the worktree
   of another session.

## Rules

- Bambu's limits are hard limits. Never loosen a check to make something pass.
- Nothing may start a print or change the printer. Never press Print. Never ask for or show the access code.
- `scripts/` uses Python 3.11+ without packages. Only `cad/` has packages: `uv add --project cad NAME`, and commit `uv.lock`. README.md lists what each file does.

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
./dev test
```

This runs the cheap tests in about five minutes and slices nothing. **Everything that slices runs on GitHub only**, because it makes
the user's Mac slow. Commit, then push and wait in the background (docs/CI.md):

```bash
./dev ci
```

The expensive tests refuse to run here. `--yes-the-meat-bag-said-its-ok` overrides that. Use it only if the user said so in this
conversation. Never use it because GitHub is slow or a test is hard to debug. Mark each new test class that slices with
`@helpers.ci_only`. Never make a test or the `gate` job weaker to get a merge.

For a long or heavy computation that is not a test, do not use the Mac: `./dev job` runs it on GitHub. Follow
`.agents/skills/run-remote-job/SKILL.md`. Everything that you send is public.

The repository is public: read each new file and each diff before you push, and never commit anything from `projects/`.

### After a change in the simulator

`docs/CI.md`, "What protects what", lists the test for each part. The rules:

- **Numbers of the `accurate` mode.** `tests/test_accurate.py` fails if a prediction changes by more than 2%, up or down. If you wanted the change, run
  `python3 tests/test_accurate.py --record`, read the diff of `tests/accurate.json`, and give the reason in the commit message. Then calculate the table in
  `docs/TEST_PARTS.md` again. Do not write the record again only to make the test pass.
- **A new effect or risk.** Add a print that has it to `PRINTS` in `tests/test_accurate.py`, and its name to `test_the_record_has_each_effect`.
- **The page** (`scripts/simulation_page.html`). `tests/test_page.py` opens it in Chrome and uses it as a person does. For each new thing that a person sees:
  1. Add a check to `tests/page_checks.py`. Compare the page with the data of the report, not with a stored picture.
  2. Add a fault to `tests/page_faults.py`: the text to replace, and the words of the check that must find it. A check without a fault proves nothing.
  3. Try it here: `python3 tests/test_page.py --faults 'WORDS'`. GitHub tries all faults.
  4. Make a page and look at it: `python3 scripts/simulate.py FILE --here --voxel 0.4 --page OUT.html`. Look at a narrow window and at dark colours too.

After changing Rust, build first: `./dev setup`. If the code needs a new dependency, add its installation to `setup()` in `dev`.
After changing the time model: `python3 scripts/calibrate.py runs/n04 runs/polysonic`.
When `tests/test_scores.py` fails, a score became worse. Find the cause first. Write the record again only if the change is correct (docs/CI.md).

**Then look at a print**, if the change can alter one. Passing tests and good scores have hidden broken letters before. This slices on
the Mac for a minute or more, so ask the user for a good moment.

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
the right topic file in `docs/findings/` (and update `docs/FINDINGS.md` if you add a topic or change "To do next"; for CI: `docs/CI.md`) what you learned, how you know it, what did not work, and update "To do next". Keep this instruction in this skill.

Done means: the full suite passed on GitHub for the last commit, you looked at a print if it could change, the docs match the code, and the findings are written down. Say plainly what you did not check.
