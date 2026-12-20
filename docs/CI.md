# CI: the tests on GitHub

Everything that slices runs on GitHub, so that the user's Mac stays free. This file holds what we know about CI.
Add to it when you learn something. The steps for a change are in `.agents/skills/develop-gcode-optimizer/SKILL.md`.

## How it works

- `.github/workflows/tests.yml` runs the full suite on Linux machines (`ubuntu-24.04`). The times are below.
- `detect` lists the samples and starts the jobs: `quick` (nothing is sliced), one `sample` job for each sample and
  each level (quality, speed, strength), and `extra` (unusual input, algorithms on a project,
  swapping parts, small letters, faults in the page). `compare` then checks the three levels of each sample against each other. `gate` needs all of them.
- **To add a sample, put its `.3mf` or `.stl` into `tests/samples/` and push.** `detect` finds it, and it gets its three jobs, its
  pictures and its comparison. No list needs a change. `tests/test_docs.py` refuses a name that CI cannot use.
  The jobs are the queue: GitHub runs 20 at the same time and the others wait, so more than five samples make the run longer.
- A branch that changes only documentation runs `quick` and `gate`. `docs/CLI.md` counts as code, because a slicing test reads it.
- Each sample job leaves its `look.py` pictures in the run for 7 days: `gh run download RUN_ID -n look-sign.3mf-speed`.
- It starts by itself when a branch is pushed. A newer push stops the older run of the same branch.
- It does not run for `main`. `main` only takes commits that already passed on their branch.
- It tests what is pushed, not what is only in your folder.
- Do not write `[skip ci]` in the message of the last commit of a branch: without a run you cannot merge.

| To do | Command |
|---|---|
| Push, wait, and see what failed | `./dev ci` |
| Run one sample print or the cheap tests | `./dev ci --only sign`, `./dev ci --only quick` |
| Merge | `./dev merge NAME` |
| Find the run of your last push | `gh run list --branch BRANCH --limit 1` |
| Wait for the result | `gh run watch RUN_ID --exit-status` |
| See what failed | `gh run view RUN_ID --log-failed` |
| Run everything again | `gh workflow run tests.yml --ref BRANCH` |

## The rule for `main`

A GitHub ruleset protects `main`. There is no exception, also not for the owner:

- The commit must have passed the check `gate`. The job `gate` passes only after a full run.
- The push must be a fast-forward. So the branch must contain the latest `main`, and the run tested exactly what goes in.
- Nobody can delete `main` or force a push to it.

Tested on 2026-12-18: GitHub refused a push to `main` while the run was not finished ("Required status check "gate" is expected").

There are no pull requests. `./dev merge` pushes the commit that passed to `main`. If another branch was merged first, GitHub
refuses the push. Then the command rebases, pushes the branch and waits for a new run, three times at most.

How `./dev` decides (tests in `tests/test_dev.py`, with real git and a pretend GitHub):

- It looks for a full run of exactly this commit, and starts one if a push did not. A run that passed counts; it does not repeat it.
- It tries again after a network fault only. `git pull` failed once with a timeout after a merge, and the main checkout stayed old.
- Before each push it runs `tests/test_docs.py`, which looks for private text, and refuses files in `projects/`, `prints/` and `runs/`.
- It never forces a push over commits that the worktree has not seen, and never removes files that are only in a worktree.

A partial run (`-f only=...`) shows the check "partial run, no gate". It never counts for a merge.
A branch can change its own workflow file, and GitHub cannot prevent that. Never make `gate` or a test weaker to merge.

## Tests that refuse to run on the Mac

- `@helpers.ci_only` marks each test class that slices: `Pipeline`, `Odd` and `Swapping` in `tests/test_samples.py`,
  `SmallLetters` in `tests/test_look.py`, `FindsFaults` in `tests/test_page.py` (it slices nothing, but uses four browsers) and `Sliced` in `tests/test_compare.py`. Mark each new class that slices.
- Each marked class also needs a job: a `--suite` in `tests/run.py` and its name in `suite:` of the workflow. Without a job the
  full run leaves the class out. `tests/test_docs.py` checks both.
- `tests/run.py` finds each `tests/test_*.py` by itself. A file with another name needs its own job there. `tests/test_docs.py`
  fails if a file with tests does not run. `test_samples.py` is in the cheap run too, so its classes that slice must be marked.
- Outside GitHub a marked class stops with an error that names the commands above. `python3 tests/run.py` and
  `python3 tests/run.py NAME` stop with the same text.
- `python3 tests/run.py --quick` skips the marked classes. On the Mac it runs two tests at a time on the efficiency
  cores. It takes about four and a half minutes (2026-12-19); `test_shape` is the longest with 166 s.
- A test that starts many programs is about five times slower on the efficiency cores: `test_dev` needs 6 s on the fast
  cores and 27 s there. It makes its git repositories once and copies them for each test.
- `--yes-the-meat-bag-said-its-ok` runs the expensive tests on the Mac. Only the user decides this. An assistant must not
  add it unless the user said so in the same conversation.

## What protects what

| Part | Test | What it cannot show |
|---|---|---|
| Hard checks of `gbench` | `test_faults`: each check has a G-code file with a fault that it must find | A fault that nobody thought of |
| Scores, `gopt` | `test_scores`: no value more than 2% worse than `scores.json` | If the score agrees with a real print |
| Rules of the `accurate` mode | `test_heat`, `test_shape`, `test_pressure`: published measurements, and rules such as "a longer bridge sags more" | If the limits agree with this printer: no part is measured yet |
| Predictions of the `accurate` mode | `test_accurate`: no value more than 2% away from `accurate.json`, up or down | Which of two predictions is right |
| Data in the page | `test_page.Page`: the columns agree with the G-code and the report | |
| The page in the browser | `test_page.InBrowser`: Chrome opens it, and a program uses it as a person does | Other browsers, a real graphics processor |
| The test of the page | `test_page.FindsFaults` (GitHub only): each copy of the page with a fault must be found | |
| Options, links, private text in the docs | `test_docs` | If a text is true |
| Real slices | The sample jobs | |
| A new test file | `run.py` finds it with a pattern, and `test_testparts` checks that | |

## The test of the page

`tests/browser.py` controls Chrome without a package. `tests/page_checks.py` uses the page: mouse, keys, sliders, buttons, three window sizes, dark colours.

- It calculates from the data of the report where each side of the print must be and which colour a bead must have. Then it reads the pixels.
  There are no stored pictures: they differ between computers, and after a change nobody knows if the new picture is right.
- `tests/page_faults.py` has the faults. The job `page` tries each one, with four browsers at the same time.
- Several browsers started at the same time stopped at first: the shell closed a pipe that already had the number 8. `browser.py` uses high numbers now.
- The job `extra (page)` failed once at random (2026-12-20): "the browser does not answer" while Chrome started. The same commit passed with
  `./dev ci --again`. The cause is not known. If it occurs often, find the cause; do not make the check weaker.
- One fault can break several checks, and the size of the fonts decides which one comes first. So a fault passed on the Mac and not on GitHub. If that occurs,
  make sure that the check that found it is a correct one for this fault, then add its words to the fault. All 32 faults need 4 minutes on the Mac
  (`python3 tests/test_page.py --faults .`) and 2 minutes on GitHub.
- Chrome is already on GitHub's Linux machines. If it is absent there, the test fails. On a Mac without Chrome the test is skipped.

## The record of predictions

`tests/accurate.json` holds the numbers of the `accurate` mode for four synthetic prints. A change in either direction fails, because only a measured part can
say if a new prediction is better. Write it again with `python3 tests/test_accurate.py --record`, and give the reason in the commit message. A new number or
risk in the report also fails until it is in the record.
We changed five values of the model by about 10% each, one at a time (2026-12-19). The test found all five.

## The record of scores

`tests/test_scores.py` measures small prints before and after `gopt`: the time without the start, the quality and the strength.
`tests/scores.json` holds the accepted values. The test fails if a value becomes worse by more than 2%. It needs no slicer and
half a second, so it is one of the cheap tests and runs on the Mac and in CI.

- A better value passes. Write the record again then, so that the next change cannot lose the gain without an error.
- To write the record again: `python3 tests/test_scores.py --record`. Read the diff, and say in the commit message why the
  values changed. Do not write it again only to make the test pass.
- Do not change an algorithm and the record of a worse value in the same commit (rule 13.2 of the spec).
- The prints are synthetic (`tests/faults.py`). The spec asks for slices in the repository, but real slices are large, and slices
  of private models must not be there. Real slices of the samples get the hard checks in the full run.
- Do not name these prints in the instructions for an LLM (rule 13.3 of the spec).

## What the workflow needs

- Bambu Studio 02.08.02.61 for Ubuntu 24.04, an AppImage. The workflow checks its SHA-256. Use the same version as on the
  Mac. After an update of the app on the Mac, change the version, file name and checksum in the workflow.
- `BAMBU_STUDIO` and `BAMBU_RESOURCES` tell `scripts/environment.py` where the app is. `xvfb-run` supplies a screen.
- The workflow stops if the app is absent. Without that check the tests skip, and the run passes without testing.
- `uv` and the packages in `cad/uv.lock`, for `tests/cad_test.py`. The workflow stops if they are absent. On the Mac
  `tests/run.py` skips these tests in a worktree without `cad/.venv`; `./dev setup` makes it.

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
- Once on the user's Mac, a `stock_0.6` slice stopped with no CPU use for 30 minutes and the tests waited. Since
  2026-12-19 each slice stops after 10 minutes with a clear error (`SLICE_TIMEOUT` in `scripts/make_print.py`).

## One job per sample, then per level (measured 2026-12-19)

| Run | Jobs | Total, to the end of `gate` | Longest job | All jobs together |
|---|---|---|---|---|
| 50502451040 | one for everything | 377 s | | |
| dd5c21a | one per sample | 303 s | 287 s | |
| b0fe573 | one per sample | 272 s | 249 s | 14 min |
| c770588 | one per sample and level | 152 s | 124 s | 21 min |
| 1f2f887 | one per sample and level | 177 s | 143 s | 21 min |

- Later full runs with 14 test jobs: 205 s, 193 s and 193 s.
- In both runs with the split by level, the 13 test jobs started 11 to 12 s after the run was made, so no job waited for a machine.
- The free plan gives 20 Linux jobs at the same time, and one run uses up to 14 (since `Sliced` has its own job). Two branches at once can wait.
- The split by level uses about 50% more machine time. One cause: each job installs the slicer (18 to 30 s).
- To see the waiting time of a run: `gh run view RUN_ID --json jobs,createdAt` and compare `startedAt` with `createdAt`.

## What we know about GitHub's rules

- A required check must pass on the latest commit. A run that was started by hand adds its checks to the branch it was
  started from, even if it then tests a different commit. So the workflow has no input for a commit.
- A workflow that did not start (a path filter, `[skip ci]`) leaves its check "pending" and blocks the merge.
- A job that was skipped by a condition counts as passed. So `gate` uses `if: always()` and reads the result itself.
- A merge queue is not needed: the fast-forward rule already makes sure that the tested commit is the merged commit.

## Possible optimizations, ideas and work to do

Done on 2026-12-19: one job for each sample and level, caches for Bambu Studio and Rust, short runs for documentation,
`look.py` pictures as a download, a time limit for each slice.

- A sample job needs 48 to 143 s. The unusual input and swapping jobs need 70 to 93 s, so more jobs for the
  samples alone cannot save much more.

## Jobs that are not tests

`./dev job` runs one command on GitHub with `.github/workflows/job.yml`. A push does not start it, `job/` branches start no tests, and `gate`
does not know it. It uses at most 6 of the 20 jobs that can run at the same time, as a run of the tests needs 14.

- How to use it, anonymizing and encryption: `.agents/skills/run-remote-job/SKILL.md`.
- `./dev examine MODEL` is such a job: it slices one version of a model and says how good it is ([CLI.md](CLI.md)).
- What we measured, and the other options that we compared: [Remote jobs](findings/remote-jobs.md).
