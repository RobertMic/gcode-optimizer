---
name: develop-gcode-optimizer
description: Change, fix, extend or test the gcode-optimizer project itself (its Python scripts, the Rust tools gbench and gopt, its docs, skills and tests), including adding a command or option. Use when asked to develop or debug this tool. Not for preparing a print; that is optimize-3d-print.
---

# Develop gcode-optimizer

## Before you start

1. Read `AGENTS.md` and `docs/FINDINGS.md`. Its "To do next" is where the last session stopped.
2. Make your own worktree and branch, as the next section says. Do this before the first edit.
   `docs/SIMULATOR_SPEC.md` is a separate piece of work: no simulator code until the user says so.
3. For more than a few small edits, split the work as `.agents/skills/delegate-work/SKILL.md` describes.

## One worktree and one branch for each change

Several sessions work at the same time. The main checkout is the copy the user prints with. Use it only to read:
do not edit code there, switch its branch or commit in it. `projects/`, `prints/`, `runs/` and the user's own edits to
`config.toml` are only there. Never change the user's values in `config.toml` on a branch.

1. Start, from the main checkout. If the app already gave you a worktree, use that one and only make the branch.

   ```bash
   git fetch origin && git worktree add .claude/worktrees/NAME -b NAME origin/main
   ```

2. Work in that folder. A new worktree has no Rust tools yet: build them if you run a script that needs them.
3. Commit and push the branch. The full test suite then starts on GitHub. Push whenever you want a result.
4. Merge only when the user agrees and everything in "Done means" is true:

   ```bash
   git fetch origin && git rebase origin/main && git push --force-with-lease origin NAME
   ```

   Wait until the run of this commit passes. Then push the same commit to `main`:

   ```bash
   git push origin HEAD:main
   ```

   If GitHub refuses, `main` moved or the check is missing. Do this step again. Do not look for a way around the rule.
5. Clean up. In the main checkout, run `git pull --ff-only`, and build if Rust changed. Then run
   `git worktree remove .claude/worktrees/NAME`, `git branch -d NAME` and `git push origin --delete NAME`.
   Look at the worktree before you remove it: ignored files in it are lost. Do not remove the worktree of another session.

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

This runs the cheap tests in about half a minute and slices nothing. **Everything that slices runs on GitHub only**, because it makes
the user's Mac slow. Push the branch and wait, in the background, for the run that starts (docs/CI.md):

```bash
gh run watch RUN_ID --exit-status
```

The expensive tests refuse to run here. `--yes-the-meat-bag-said-its-ok` overrides that. Use it only if the user said so in this
conversation. Never use it because GitHub is slow or a test is hard to debug. Mark each new test class that slices with
`@helpers.ci_only`. Never make a test or the `gate` job weaker to get a merge.

The repository is public: read each new file and each diff before you push, and never commit anything from `projects/`.

After changing Rust, build first: `cd verifier && PATH=/opt/homebrew/opt/rustup/bin:$PATH taskpolicy -b cargo build --release`.
After changing the time model: `python3 scripts/calibrate.py runs/n04 runs/polysonic`.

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
`docs/FINDINGS.md` (for CI: `docs/CI.md`) what you learned, how you know it, what did not work, and update "To do next". Keep this instruction in this skill.

Done means: the full suite passed on GitHub for the last commit, you looked at a print if it could change, the docs match the code, and the findings are written down. Say plainly what you did not check.
