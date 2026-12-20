---
name: run-remote-job
description: Run a heavy or long computation of gcode-optimizer on GitHub's machines with ./dev job, and get the results back, so that the user's Mac stays fast. Covers sending models without names, many machines at once, encrypted files and the key. Use when something would slice, sweep, compare or compute for more than about a minute on the Mac, or when the user asks to run something remotely, off-box, off the Mac or on GitHub. Not for the tests; those are ./dev ci in develop-gcode-optimizer.
---

# Run a command on GitHub, not on the Mac

`./dev job` starts a command on GitHub's machines, waits, and puts the results in `runs/jobs/`. Everything in it is public, except with `--private`.

## When to use it

- Use it for all that slices, and for long computations: `compare.py`, sweeps, many models, many settings.
- To see if a version of a model prints fast, good, strong and without risk, use `./dev examine MODEL`: a job that is ready, with one report
  (docs/CLI.md, "Examine a model while you design it"). It has `--private` too.
- Do not use it for the tests (`./dev ci`), for work of a few seconds, or for something that needs the printer, the keychain or a window.
- `autoprint.py` prepares a print on the Mac, as the optimize-3d-print skill says. Do not move that to GitHub by yourself.
- GitHub's terms permit only work that belongs to this project. Tests of algorithms and settings clearly fit. Regular preparation of the
  user's own prints is less clear: ask the user first.

## Steps

1. Commit what the job needs, in your worktree. Only the last commit goes to GitHub. The command names the files that it does not send.
   Scripts for one job can stay out of `main`, but the branch must have them.
2. Look at each model that you send (see "What others can see").
3. Start it in the background. Do not poll; the command ends when the results are here.

   ```bash
   ./dev job -- 'python3 scripts/compare.py tests/samples/sign.3mf --record "$OUT/record.jsonl"'
   ```

   ```bash
   ./dev job --send projects/MODEL.3mf --machines 3 --minutes 120 -- 'python3 scripts/compare.py "$IN/1.3mf" --record "$OUT/record.jsonl"'
   ```

4. Read `job.json` and the end of `log.txt` of each machine in `runs/jobs/ID/out-MACHINE/`, in the main checkout. Then read the results.
5. Write what you learned into `docs/findings/`, without the names of private models.

## The command

| Part | Meaning |
|---|---|
| `NAME` | The worktree whose last commit goes to GitHub. Without it: the one you are in, else the main checkout |
| `--send FILE ...` | `.3mf` and `.stl`: a clean copy. Other types are refused, except with `--private`. Paths start at the folder you are in; a worktree has no `projects/`, so use the full path there |
| `--private` | Encrypts the files and the command, and decrypts the results: see "Private files" |
| `--machines N` | The same command on N machines, 1 to 100. At most 6 run at the same time, the others wait |
| `--minutes N` | Stops each machine after this time: 60, at most 350 |
| `--no-wait` | Only starts it, and prints the number RUN |
| `./dev job --get RUN` | Waits for a job that is started, gets its results and removes its branch. It can run again |
| `-- COMMAND` | One text is a line for bash, with variables and pipes: use single quotes. More words are one plain command |

On the machine, the command starts in the project folder and has:

- `$IN`: the folder of the sent files, with numbers as names, in the order of `--send`: `1.3mf`, `2.stl`.
- `$OUT`: write all results here. Other files are lost.
- `$MACHINE` (from 0) and `$MACHINES`: give each machine its part of the work, for example `--part "$MACHINE"` in your own script.
- Python, Bambu Studio, `gbench`, `gopt` and a pretend screen. The slicer is the same version as in the tests.
- 4 processors and 16 GB of memory.

## What happens, and what can go wrong

- It makes a branch `job/ID` with your commit and the files, starts `.github/workflows/job.yml` on it, waits, gets the results, and removes
  the branch and its caches. Your worktree does not change, and no tests start.
- If you stop `./dev job`, the job continues. Get it with `--get RUN`. Without `--get`, the branch `job/ID` stays on GitHub.
- GitHub keeps the results for 7 days.
- If one machine fails, the others continue. All results come back, and then `./dev job` ends with 1.
- "the command did not end": the time was over, or the machine was lost. Use more `--minutes` or more machines.
- To stop a job: `gh run cancel RUN`, then `./dev job --get RUN`.
- It refuses a command that names `projects/`, `prints/`, `runs/`, the home folder or the name of a sent file. Use `$IN` and `$OUT`.
  Do not go around this check: the command is public.
- It refuses a file that is already sliced: nothing can clean G-code. Send the project, or use `--private`.
- It refuses to send commits that have private names or that break the rules of the docs.
- Two slices of one model are not exactly equal: up to 12 s in a print of 3h44m. Check a small gain on 3 machines.
- A change of `job.yml` works on its branch. GitHub starts only workflows whose file name is also in `main`.

## What others can see

Without `--private`, everything, and others can copy it: the command, the log, the code, the files, the results, the times and the number of machines.
The user decided (2026-12-19): all that goes there is first anonymized; what cannot be anonymized is encrypted. Most work may be public.

`--send` cleans each model with `scripts/anonymize.py IN OUT`. You can also run that alone, to look at the copy first.

| It removes | It keeps |
|---|---|
| names of the file, objects, parts and plates; title, designer and other metadata | the shape and the place on the plate |
| the text of text objects, paths of source files, notes, print host and its login | the settings, the filaments and colours |
| pictures, extra files, dates, the header of an STL | the names of the user's own presets: the slicer needs them |

It refuses a file that still has a user path, a mail address or a serial number. It cannot judge a shape. **Look at each model**: if a person can
read a name, an address or a code in its shape, or if the user calls it private, send it with `--private`.
Also keep private words out of the command, the code, the log and the names of results.

## Private files

For what cannot be anonymized, add `--private`. **Do all of it yourself; the user runs nothing** (the user's decision, 2026-12-19):

```bash
./dev job --private --send projects/MODEL.3mf -- 'python3 scripts/compare.py "$IN/1.3mf" --record "$OUT/record.jsonl"'
```

It encrypts the files and the command on the Mac, sends them, and puts the decrypted results in `runs/jobs/ID/out-MACHINE/`, as for other jobs.
`$IN`, `$OUT`, `$MACHINE`, `--machines` and `--no-wait` with `--get RUN` work the same. All types of files can go, and they are not cleaned.

- **Still public:** the code of your commit, the time, the number of machines, the size of the files, and the exit code.
- Do not write a private name or text into the code or a commit for such a job. Put it in the command or in a sent file.
- If a file cannot be cleaned, or a person can read something private in its shape, use `--private` and do not ask. If you are not sure, use it too.
- Encrypted files stay safe only while the key is secret: others can keep a copy.

## The key

One key does all private jobs. It is in the user's keychain (service `gcode-optimizer`, account `job-key`) and in the GitHub secret `JOB_KEY`.
The user made it on 2026-12-19. `./dev` takes it from the keychain and gives it to `openssl` by itself.

**Use the key only through `./dev`. Never print it, and never read it with `security` yourself.** Then it is never in a chat or a log.

```bash
./dev key
```

This says if both places have it, and does not show it. If not:

1. Tell the user that the key is missing, and ask if you can make one. A yes in the chat is enough.
2. Run `./dev key --new`. If it says that there is a key, only GitHub lost it, or they differ: then ask for a new one, and run `./dev key --replace`.
3. Test it with a public sample: `./dev job --private --send tests/samples/sign.3mf -- 'python3 scripts/compare.py "$IN/1.3mf"'`.

macOS can ask the user to allow access to the keychain. Only the user can answer that.

### If the key leaks

It leaked if any person or program could see it: in a chat, a log, a commit or a screenshot, or if another person got access to the Mac or the
GitHub account. If you see the key anywhere, or hear of this, **stop, tell the user at once and ask for a yes to replace it**. Do not repeat
the key in your message. Start no private job until this is done:

1. If another person had access to the Mac or to GitHub, the user closes that access first. If not, they get the new key too.
2. Get the results of private jobs that still run: `./dev job --get RUN`. The new key cannot open them.
3. After the yes, run `./dev key --replace`. It puts a new key in both places. Test it as in step 3 above.
4. Show the user the list of old jobs, `gh run list --workflow job.yml --limit 100`, and ask which ones you can delete. `gh run delete RUN` is final.
5. Tell the user: everything that was encrypted with the old key counts as public. Others can have a copy, and a new key does not protect it.

If the key is lost but did not leak, only step 3 is necessary.

## Security rules

- Each person who can push to the repository can use the secret in a workflow. Today that is only the user.
- `job.yml` gives the key only to commands that name `.github/sealed-job.sh`. That script keeps it from your command, and encrypts the results.
- This protects against reading, not against changes. Only a person who can push can change a file.
- GitHub keeps the encrypted results for 7 days, and can keep the encrypted files longer.
- Remove decrypted results from `runs/jobs/` when they are not needed. Never copy them into the repository.
