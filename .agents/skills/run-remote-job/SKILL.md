---
name: run-remote-job
description: Run a heavy or long computation of gcode-optimizer on GitHub's machines with ./dev job, and get the results back, so that the user's Mac stays fast. Covers sending models without names, many machines at once, encrypted files and the key. Use when something would slice, sweep, compare or compute for more than about a minute on the Mac, or when the user asks to run something remotely, off-box, off the Mac or on GitHub. Not for the tests; those are ./dev ci in develop-gcode-optimizer.
---

# Run a command on GitHub, not on the Mac

`./dev job` starts a command on GitHub's machines, waits, and puts the results in `runs/jobs/`. Everything in it is public.

## When to use it

- Use it for all that slices, and for long computations: `compare.py`, sweeps, many models, many settings.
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
| `--send FILE ...` | `.3mf` and `.stl`: a clean copy. `.enc`: as it is. Other types are refused. Paths start at the folder you are in; a worktree has no `projects/`, so use the full path there |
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
- It refuses to send commits that have private names or that break the rules of the docs.
- Two slices of one model are not exactly equal: up to 12 s in a print of 3h44m. Check a small gain on 3 machines.
- A change of `job.yml` works on its branch. GitHub starts only workflows whose file name is also in `main`.

## What others can see

Everything, and others can copy it: the command, the log, the code, the files, the results, the times and the number of machines.
The user decided (2026-12-19): all that goes there is first anonymized; what cannot be anonymized is encrypted. Most work may be public.

`--send` cleans each model with `scripts/anonymize.py IN OUT`. You can also run that alone, to look at the copy first.

| It removes | It keeps |
|---|---|
| names of the file, objects, parts and plates; title, designer and other metadata | the shape and the place on the plate |
| the text of text objects, paths of source files, notes, print host and its login | the settings, the filaments and colours |
| pictures, extra files, dates, the header of an STL | the names of the user's own presets: the slicer needs them |

It refuses a file that still has a user path, a mail address or a serial number. It cannot judge a shape. **Look at each model**: if a person can
read a name, an address or a code in its shape, or if the user calls it private, do not send it in this form. Encrypt it, or ask the user.
Also keep private words out of the command, the code, the log and the names of results.

## Encrypted files

Use this only for what cannot be anonymized. It is not set up: the secret `JOB_KEY` does not exist yet. Only the user makes the key, one time.
An agent never makes it, reads it, shows it or asks for it. Thus the user runs steps 1, 2 and 4 in their own terminal.
Step 1 and a job with the real secret are not tried yet. Steps 2 to 4 are tried on GitHub with a test key: the public log showed nothing.

1. Make a key in the keychain of the Mac, and give it to GitHub as the secret `JOB_KEY`:

   ```bash
   printf 'add-generic-password -s gcode-optimizer -a job-key -w %s\n' "$(openssl rand -hex 32)" | security -i
   ```

   ```bash
   security find-generic-password -s gcode-optimizer -a job-key -w | gh secret set JOB_KEY
   ```

2. Put the files and a script `run.sh` in a folder. `run.sh` starts in the project folder and uses `$IN` and `$OUT` as above. Then encrypt the folder:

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

For a test, the encryption also works without the secret: `JOB_KEY=test` in front of `.github/sealed-job.sh`. That key is public, so use
only public samples.

### Keep it secure

- Never write the key in a file, a command, a chat or a log. `-pass env:JOB_KEY` keeps it out of the list of processes.
- Each person who can push to the repository can use the secret in a workflow. Today that is only the user.
- Others can still see the size of the files, the time and the exit code.
- An encrypted file that was public can be copied. If the key becomes known, all old files are open. Make a new key then; it protects
  only new files. `gh run delete RUN` removes a run with its results, but GitHub can keep the commit for some time.
- This protects against reading, not against changes. Only a person who can push can change a file.
- Without `.github/sealed-job.sh` the results and the log are public, also when the input was encrypted. `job.yml` gives the key only to
  commands that name this script.
- After a job with private files, remove the run: `gh run delete RUN`. Also remove the decrypted files when you do not need them.
