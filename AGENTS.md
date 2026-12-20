# gcode-optimizer

Makes faster prints for one Bambu Lab X1 Carbon. To prepare a print, follow
`.agents/skills/optimize-3d-print/SKILL.md`.

- The printer is the X1 Carbon (X1C). Use its values where you need a value of the printer. Give each value a name and one place,
  because `printers/` will have the data of other printers later (docs/SIMULATOR_SPEC.md, section 20).
- The simulator has two modes. `gbench` is the `fast` mode (limits, collisions, scores). `scripts/simulate.py` is the `accurate` mode (heat, movement
  of the plastic, pressure in the nozzle), and `--page` shows it in a browser. What exists and what is not proved: docs/findings/simulator.md.
- **The `accurate` mode is a first version. No real print has proved it.** Tell the user this with each of its numbers. Only measured test parts
  can prove it (docs/TEST_PARTS.md). Do not change its limits without a measurement.
- `./dev examine MODEL` says how fast, good, strong and risky a version of a model is. It slices on GitHub: use it while a design changes.
- `config.toml` is the user's: `[inventory]` is everything they own, `[loaded]` what is on the printer now.
- The tool may suggest swapping parts, but only the user decides. Whatever they decline, there must still be a file
  for what is loaded.
- To design a new model, follow `.agents/skills/design-3d-model/SKILL.md`. Only `cad/` uses Python packages, through `uv`.
- `scripts/` is Python 3.11+ without packages. `verifier/` is Rust: `gbench` times and checks G-code, `gopt`
  reorders it. Build with `cd verifier && cargo build --release`.
- Keep working models in `projects/` (Git-ignored, excluded from tests, CI and verification). Leave outputs in
  `prints/`. Move a source model to `tests/samples/` only when its result merits regression or verification coverage.
- Change code only in your own worktree and branch, never in the main checkout. `main` takes only commits that are up to
  date and passed CI. `./dev` does the steps (new, ci, merge, clean); see the develop skill.
- `python3 tests/run.py --quick` runs the cheap tests here. Everything that slices makes this Mac sluggish, so it runs on
  GitHub only, for each pushed branch (docs/CI.md). Never use the override flag unless the user says so.
- Expensive computations also run on GitHub, with `./dev job`: follow `.agents/skills/run-remote-job/SKILL.md`. Everything sent there is public, except with `--private`.
- This code is in a public GitHub repository. Never commit personal or private information without encryption.
  Examples: names, addresses, access codes, serial numbers, and all files in `projects/`, `prints/` and `runs/`.
  Read each new file and each diff before you commit.
- Bambu's limits for the machine and the filament are hard limits. Never loosen a check to make something pass.
- Nothing here may start a print or change the printer. `scripts/printer.py` sends one message, a status request.
- To change the tool, follow `.agents/skills/develop-gcode-optimizer/SKILL.md`. Commands: docs/CLI.md.
- Before larger work, follow `.agents/skills/delegate-work/SKILL.md`: an expensive model plans, a cheaper one carries out.
- Usage is limited. Use as few tokens as you can, in your thinking and in your text. Keep tool output short.
- Write all text in ASD-STE100 Simplified Technical English: short sentences, active voice, one meaning for each word.
- Write everything you discover into the right topic file in docs/findings/ (indexed in docs/FINDINGS.md) before you finish, so the next session can pick up from there.
- README.md explains how it works, docs/WORKFLOW.md how to use it.
