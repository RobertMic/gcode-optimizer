# CI: the tests on GitHub

Everything that slices runs on GitHub, so that the user's Mac stays free. This file holds what we know about CI.
Add to it when you learn something. The steps for a change are in `.agents/skills/develop-gcode-optimizer/SKILL.md`.

## How it works

- `.github/workflows/tests.yml` runs the full suite on Linux machines (`ubuntu-24.04`). The times are below.
- `detect` lists the samples and starts the jobs: `quick` (nothing is sliced), one `sample` job for each sample and
  each level (quality, speed, strength), and `extra` (unusual input, algorithms on a project,
  swapping parts, small letters). `compare` then checks the three levels of each sample against each other. `gate` needs all of them.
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
  `SmallLetters` in `tests/test_look.py` and `Sliced` in `tests/test_compare.py`. Mark each new class that slices.
- Each marked class also needs a job: a `--suite` in `tests/run.py` and its name in `suite:` of the workflow. Without a job the
  full run leaves the class out. `tests/test_docs.py` checks both.
- Outside GitHub a marked class stops with an error that names the commands above. `python3 tests/run.py` and
  `python3 tests/run.py NAME` stop with the same text.
- `python3 tests/run.py --quick` skips the marked classes. On the Mac it runs two tests at a time on the efficiency
  cores. It takes about half a minute.
- A test that starts many programs is about five times slower on the efficiency cores: `test_dev` needs 6 s on the fast
  cores and 27 s there. It makes its git repositories once and copies them for each test.
- `--yes-the-meat-bag-said-its-ok` runs the expensive tests on the Mac. Only the user decides this. An assistant must not
  add it unless the user said so in the same conversation.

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

- Share the slices that the three levels of a sample have in common (see "To do next" in `docs/FINDINGS.md`). The levels
  now run on different machines, so a shared slice must first go from one job to the others. The gain is not measured.
- A sample job needs 48 to 143 s. The unusual input and swapping jobs need 70 to 93 s, so more jobs for the
  samples alone cannot save much more.

## Jobs that are not tests

`./dev job` runs one command on GitHub's machines and gets the results. Use it for a computation that makes the Mac slow.

```bash
./dev job -- 'python3 scripts/compare.py tests/samples/sign.3mf --record "$OUT/record.jsonl"'
```

```bash
./dev job --send projects/MODEL.3mf --machines 4 --minutes 120 -- 'python3 my_script.py "$IN/1.3mf" --part "$MACHINE" --out "$OUT"'
```

- It sends the last commit of your worktree (or of the main checkout) to a branch `job/ID`, starts `.github/workflows/job.yml` there,
  waits, gets the results and removes the branch. It names the files that are not committed and thus not sent.
- It is not a part of the tests: a push does not start it, `job/` branches start no tests, and `gate` does not know it.
- The command gets `$IN` (the files of `--send`, named `1.3mf`, `2.stl`, ...), `$OUT`, `$MACHINE` (from 0) and `$MACHINES`. Bambu Studio,
  `gbench` and `gopt` are ready. Use `$MACHINE` to give each machine its part of the work.
- Results: `runs/jobs/ID/out-MACHINE/` in the main checkout, with `log.txt` and `job.json` (exit code, seconds). GitHub keeps them for 7 days.
- A command that fails does not stop the other machines. `./dev job` then ends with 1, after it got all results.
- For a long job use `--no-wait`, and `./dev job --get RUN` later.
- Limits: 4 processors and 16 GB for each machine, 6 machines at the same time (so that the tests do not wait), 350 minutes.
  It is free, as the repository is public. GitHub's terms permit only work that belongs to the project.
- A change of `job.yml` can be tried on its branch, but GitHub starts only workflows whose file name is in `main`.

In the spike (2026-12-19) a machine was ready after 33 s. `compare.py` took 9 s for `sign.3mf` and 94 s for `boarding_pass.3mf`.
Two machines that sliced the same model at the same time got times that differ by up to 12 s of 13,400 s (0.1%), also between two
variants. Thus a gain of a few seconds in `compare.py` is not a proof. Compare on more than one machine (`--machines 3`).
The inputs of a run hold 65,535 characters. Half of the models in `projects/` are larger than 300 kB, so the files go through the branch.

### What others can see

Everything: the command, the log, the files and the results. Thus `--send` cleans each model with `scripts/anonymize.py`. It removes names,
texts, notes, pictures and dates, and gives the file a number as its name. It refuses other file types.

It cannot judge the shape. A name that is part of the model stays readable. The names of your own presets stay too, as the slicer needs them.
Look at the model before you send it. If it must stay private, encrypt it.

### Encrypted files

This is not set up. Only the user makes the key, one time. An agent never reads it or shows it.
Step 1 and a job with the real secret are not tried yet. Steps 2 to 4 are tried on GitHub with a test key: the public log showed nothing.

1. Make a key in the keychain of the Mac, and give it to GitHub as the secret `JOB_KEY`:

   ```bash
   printf 'add-generic-password -s gcode-optimizer -a job-key -w %s\n' "$(openssl rand -hex 32)" | security -i
   ```

   ```bash
   security find-generic-password -s gcode-optimizer -a job-key -w | gh secret set JOB_KEY
   ```

2. Put the files and a script `run.sh` in a folder. `run.sh` uses `$IN` and `$OUT` as above. Then encrypt the folder:

   ```bash
   export JOB_KEY="$(security find-generic-password -s gcode-optimizer -a job-key -w)"
   ```

   ```bash
   COPYFILE_DISABLE=1 tar cz --no-xattrs -C FOLDER . | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass env:JOB_KEY -out runs/in.enc
   ```

3. Send it. `.github/sealed-job.sh` decrypts it, runs `run.sh` and encrypts everything that it writes, its log too:

   ```bash
   ./dev job --send runs/in.enc -- .github/sealed-job.sh
   ```

4. Decrypt the results, and then remove the key from the shell:

   ```bash
   mkdir -p runs/out && openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:JOB_KEY -in runs/jobs/ID/out-0/result.enc | tar xz -C runs/out
   ```

   ```bash
   unset JOB_KEY
   ```

To keep it secure:

- Never write the key in a file, a command, a chat or a log. `-pass env:JOB_KEY` keeps it out of the list of processes.
- Each person who can push to the repository can use the secret in a workflow. Today that is only the user.
- Others can still see the size of the files, the time and the exit code.
- An encrypted file that was public can be copied. If the key becomes known, all old files are open. Make a new key then; it protects
  only new files. `gh run delete RUN` removes a run with its results, but GitHub can keep the commit for some time.
- This protects against reading, not against changes. Only a person who can push can change a file.
