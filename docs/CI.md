# CI: the tests on GitHub

Everything that slices runs on GitHub, so that the user's Mac stays free. This file holds what we know about CI.
Add to it when you learn something. The steps for a change are in `.agents/skills/develop-gcode-optimizer/SKILL.md`.

## How it works

- `.github/workflows/tests.yml` runs the full suite on one Linux machine (`ubuntu-24.04`) in about 6 minutes.
- It starts by itself when a branch is pushed. A newer push stops the older run of the same branch.
- It does not run for `main`. `main` only takes commits that already passed on their branch.
- It tests what is pushed, not what is only in your folder.
- Do not write `[skip ci]` in the message of the last commit of a branch: without a run you cannot merge.

| To do | Command |
|---|---|
| Find the run of your last push | `gh run list --branch BRANCH --limit 1` |
| Wait for the result | `gh run watch RUN_ID --exit-status` |
| See what failed | `gh run view RUN_ID --log-failed` |
| Run one sample print | `gh workflow run tests.yml --ref BRANCH -f only=sign` |
| Run only the cheap tests | `gh workflow run tests.yml --ref BRANCH -f only=quick` |
| Run everything again | `gh workflow run tests.yml --ref BRANCH` |

## The rule for `main`

A GitHub ruleset protects `main`. There is no exception, also not for the owner:

- The commit must have passed the check `gate`. The job `gate` passes only after a full run.
- The push must be a fast-forward. So the branch must contain the latest `main`, and the run tested exactly what goes in.
- Nobody can delete `main` or force a push to it.

Tested on 2026-12-18: GitHub refused a push to `main` while the run was not finished ("Required status check "gate" is expected").

There are no pull requests. After `gate` passed, push the same commit: `git push origin HEAD:main`.
If another branch was merged first, GitHub refuses the push. Rebase on `origin/main`, push the branch and wait for a new run.

A partial run (`-f only=...`) shows the check "partial run, no gate". It never counts for a merge.
A branch can change its own workflow file, and GitHub cannot prevent that. Never make `gate` or a test weaker to merge.

## Tests that refuse to run on the Mac

- `@helpers.ci_only` marks each test class that slices: `Pipeline`, `Odd` and `Swapping` in `tests/test_samples.py`,
  and `SmallLetters` in `tests/test_look.py`. Mark each new class that slices. `tests/test_docs.py` checks this.
- Outside GitHub a marked class stops with an error that names the commands above. `python3 tests/run.py` and
  `python3 tests/run.py NAME` stop with the same text.
- `python3 tests/run.py --quick` skips the marked classes. On the Mac it runs two tests at a time on the efficiency
  cores. It takes about half a minute.
- `--yes-the-meat-bag-said-its-ok` runs the expensive tests on the Mac. Only the user decides this. An assistant must not
  add it unless the user said so in the same conversation.

## What the workflow needs

- Bambu Studio 02.08.02.61 for Ubuntu 24.04, an AppImage. The workflow checks its SHA-256. Use the same version as on the
  Mac. After an update of the app on the Mac, change the version, file name and checksum in the workflow.
- `BAMBU_STUDIO` and `BAMBU_RESOURCES` tell `scripts/bambu.py` where the app is. `xvfb-run` supplies a screen.
- The workflow stops if the app is absent. Without that check the tests skip, and the run passes without testing.

## What we measured (2026-12-18)

| Run | Machine | Test step | Full job |
|---|---|---|---|
| `main` aab59e6 | Mac (`macos-26`) | 636 s | 11 min 36 s |
| branch 78ac566 | Linux | 559 s | 10 min |
| `main` 98a04f2 | Mac | 571 s | 10 min 23 s |
| `main` 98a04f2 | Linux | 451 s | 8 min 14 s |
| branch a2cbcf0, faster `gbench` and `gopt` | Linux | 312 s | 5 min 43 s |

- Linux was faster in both pairs, so the Mac workflow is gone. The last row is the only
  run with the faster tools: one run, but each sample was faster (cup 307 s, boarding pass 300 s, sign 264 s).
- Linux run of 98a04f2: sign 449 s, boarding pass 360 s, cup 346 s, swapping parts 148 s, unusual input 136 s, small
  letters 36 s. Installing Bambu Studio took 18 s and the Rust build 16 s. All parts ran side by side, so their sum is
  larger than the test step.
- First pair: 6 of 9 sample results were the same on both systems. Boarding pass differed by 1 quality point and 1 s.
  For cup quality, Linux chose 0.12 mm layers (1h46m, quality 85) and the Mac 0.16 mm (1h20m, quality 82). In the second pair
  the cup was the same on both. So the search can change between runs; it is not a difference between the systems.
- Four Mac jobs side by side did not work well: two waited more than 10 minutes for a machine. The free plan gives
  5 Mac jobs and 20 Linux jobs at the same time.
- Once on the user's Mac, a `stock_0.6` slice stopped with no CPU use for 30 minutes and the tests waited. The slice calls
  appear to have no time limit. The workflow stops after 30 minutes.

## What we know about GitHub's rules

- A required check must pass on the latest commit. A run that was started by hand adds its checks to the branch it was
  started from, even if it then tests a different commit. So the workflow has no input for a commit.
- A workflow that did not start (a path filter, `[skip ci]`) leaves its check "pending" and blocks the merge.
- A job that was skipped by a condition counts as passed. So `gate` uses `if: always()` and reads the result itself.
- A merge queue is not needed: the fast-forward rule already makes sure that the tested commit is the merged commit.

## Possible optimizations, ideas and work to do

None of this is started.

- One job for each sample. Linux has enough machines. The longest sample then sets the time. The expected gain is not
  measured, because the parts now compete for the same cores.
- Keep Bambu Studio and the Rust build in a cache. Small gain: they take about 35 s together.
- Fewer tests for small changes, for example documentation only. `gate` must still report a result, and no change to
  code may pass without a full run.
- Put the `look.py` pictures of the samples in the run as a download, so that nobody has to slice on the Mac to look at
  them. The samples are public; nothing private may go in.
- A time limit for each slice in `scripts/`, so that one slice that hangs gives a clear error.
- Share the slices that the three levels of a sample have in common (see "To do next" in `docs/FINDINGS.md`).
