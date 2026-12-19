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

Use this only for what cannot be anonymized. One key does it all. It is in two places: the user's keychain (service `gcode-optimizer`, account
`job-key`) and the GitHub secret `JOB_KEY`. The user made it on 2026-12-19, and a job with it worked (run 50554289928).

**An agent never makes, reads, shows or asks for the value of the key.** Give the user each command that has the key in it, to run in their own
terminal in the project folder. These are the steps to make, replace and test the key, to encrypt and to decrypt. The agent may check that the
key exists, prepare the folder, and send the encrypted file.

### Check that the key exists

Both commands show no key. The first prints "yes" if the keychain has it, the second must list `JOB_KEY`:

```bash
security find-generic-password -s gcode-optimizer -a job-key >/dev/null 2>&1 && echo yes || echo no
```

```bash
gh secret list
```

- Both have it: continue with "Send private files".
- The keychain does not have it: tell the user, and give them all steps of "Make the key". If GitHub has a secret, step 2 replaces it.
- Only GitHub does not have it: give the user steps 2 and 3.

### Make the key

The user does this one time:

1. Make a random key and save it in the keychain. It is not shown:

   ```bash
   printf 'add-generic-password -s gcode-optimizer -a job-key -w %s\n' "$(openssl rand -hex 32)" | security -i
   ```

2. Copy it to GitHub. macOS can ask for access to the keychain:

   ```bash
   security find-generic-password -s gcode-optimizer -a job-key -w | gh secret set JOB_KEY
   ```

3. Test that both are the same. The agent first puts a public sample and a `run.sh` in `runs/keytest`:

   ```bash
   mkdir -p runs/keytest && cp tests/samples/sign.3mf runs/keytest/m.3mf && echo 'python3 scripts/compare.py "$IN/m.3mf"' > runs/keytest/run.sh
   ```

   Then the user runs this. `out-0: exit 0` is good. With another exit code, do step 2 again:

   ```bash
   COPYFILE_DISABLE=1 tar cz --no-xattrs -C runs/keytest . | JOB_KEY="$(security find-generic-password -s gcode-optimizer -a job-key -w)" openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass env:JOB_KEY -out runs/keytest.enc && ./dev job --send runs/keytest.enc -- .github/sealed-job.sh
   ```

### If the key leaks

It leaked if any other person or program could see it: in a chat, a log, a commit, a screenshot, a shared terminal, or if another person got
access to the Mac or the GitHub account. An agent that sees the key anywhere, or hears of this, **stops, tells the user at once and asks them to
make a new key**. Do not repeat the key. Send no more encrypted files until the new key works. Give the user these steps:

1. If another person had access to the Mac or to GitHub, close that access first. If not, they get the new key too.
2. Decrypt the old results that are still needed ("Send private files", step 4). The new key cannot open them.
3. Replace the key in the keychain (`-U` replaces the old one):

   ```bash
   printf 'add-generic-password -U -s gcode-optimizer -a job-key -w %s\n' "$(openssl rand -hex 32)" | security -i
   ```

4. Do steps 2 and 3 of "Make the key": copy it to GitHub and test it.
5. Remove the runs that have encrypted files or results. The first command lists the jobs. Each deletion is final, so the user decides:

   ```bash
   gh run list --workflow job.yml --limit 100
   ```

   ```bash
   gh run delete RUN
   ```

6. Count everything that was encrypted with the old key as public. Others can have a copy, and the new key does not protect it.

If the key is lost but not leaked, only steps 3 and 4 are necessary. Old results that are still encrypted are then lost.

### Send private files

1. The agent puts the files and a script `run.sh` in a folder in `runs/`. `run.sh` starts in the project folder, reads `$IN` and writes to `$OUT`.
2. The user encrypts the folder:

   ```bash
   COPYFILE_DISABLE=1 tar cz --no-xattrs -C runs/FOLDER . | JOB_KEY="$(security find-generic-password -s gcode-optimizer -a job-key -w)" openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass env:JOB_KEY -out runs/in.enc
   ```

3. The agent sends it. `.github/sealed-job.sh` decrypts it, runs `run.sh` and encrypts everything that it writes, its log too:

   ```bash
   ./dev job --send runs/in.enc -- .github/sealed-job.sh
   ```

4. The user decrypts the results:

   ```bash
   mkdir -p runs/out && JOB_KEY="$(security find-generic-password -s gcode-optimizer -a job-key -w)" openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:JOB_KEY -in runs/jobs/ID/out-0/result.enc | tar xz -C runs/out
   ```

To test a change of `sealed-job.sh`, no secret is necessary: encrypt public samples with the key `test`, and write `JOB_KEY=test` in front of
`.github/sealed-job.sh`. Everyone can see that key.

### Keep it secure

- Never write the key in a file, a command, a chat or a log. `-pass env:JOB_KEY` keeps it out of the list of processes.
- Each person who can push to the repository can use the secret in a workflow. Today that is only the user.
- Others can still see the size of the files, the time and the exit code.
- An encrypted file that was public can be copied. If the key leaks, all old files are open: see "If the key leaks".
  `gh run delete RUN` removes a run with its results, but GitHub can keep the commit for some time.
- This protects against reading, not against changes. Only a person who can push can change a file.
- Without `.github/sealed-job.sh` the results and the log are public, also when the input was encrypted. `job.yml` gives the key only to
  commands that name this script.
- After a job with private files, remove the run: `gh run delete RUN`. Also remove the decrypted files when you do not need them.
