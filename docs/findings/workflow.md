# Workflow

Back to [FINDINGS.md](../FINDINGS.md).

## Working with two models (2026-12-18)

- `.agents/skills/delegate-work/` has the rules for all assistants. `.claude/agents/plan-follower.md` sets the cheaper
  model and medium thinking for Claude Code only.
- A session that was open before `plan-follower.md` existed did not find it ("Agent type not found"). Start a new
  session. The agent has not done a task yet.
- 2026-12-19: A `flash` subagent split `docs/FINDINGS.md` into `docs/findings/` from a written plan with zero dropped lines.
  `tests/test_docs.py` now scans `docs/findings/*.md` for links and private data. In a sandboxed shell, `./dev new`
  could not write `.git/FETCH_HEAD` and `./dev test` failed on `taskpolicy -b` (`Operation not permitted`). Both worked outside the sandbox.

## Local projects (2026-12-18)

- `prints/` already holds generated output. A working model moved to `projects/` after the first
  test run picked it up in `tests/samples/` and ran all three presets. Its archive passed `unzip -t`.
- With a temporary Git directory, `git check-ignore -vn` matched only the working model, leaving
  output and sample paths visible. `tests/test_samples.py` scans only `tests/samples/` for STL and 3MF files.
  After the move, `python3 tests/run.py` with its name found no matching sample. No runner change was needed.
- Printer status was unreachable during setup. The reported slots came from local configuration.
- The first full suite passed. After the move all three remaining samples passed, but the cache timing
  test failed (19 seconds against a threshold of 10). It passed alone in 4.45 seconds. Investigate
  timing variability under concurrent slicing if it recurs. The isolated run also showed unclosed-file
  warnings in `filaments.py` and `make_print.py`.
- After a rebase that changed `verifier/`, `test_reorder` failed: the Rust job of the tests built `gopt` while other tests used the
  old one. So `./dev test` now runs `./dev setup` first. `python3 tests/run.py --quick` does not.
