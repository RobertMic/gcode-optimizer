# gcode-optimizer

Makes faster prints for one Bambu Lab X1 Carbon. To prepare a print, follow
`.agents/skills/optimize-3d-print/SKILL.md`.

- `config.toml` is the user's: `[inventory]` is everything they own, `[loaded]` what is on the printer now.
- The tool may suggest swapping parts, but only the user decides. Whatever they decline, there must still be a file
  for what is loaded.
- `scripts/` is Python 3.11+ without packages. `verifier/` is Rust: `gbench` times and checks G-code, `gopt`
  reorders it. Build with `cd verifier && cargo build --release`.
- Keep working models in `projects/` (Git-ignored, excluded from tests, CI and verification). Leave outputs in
  `prints/`. Move a source model to `tests/samples/` only when its result merits regression or verification coverage.
- While working run `python3 tests/run.py --quick` here. The full suite, which slices, reorders and checks every
  `.3mf` and `.stl` in `tests/samples/`, makes this Mac sluggish: run it on GitHub (docs/WORKFLOW.md, "Testing").
- The GitHub repository is public. Never commit anything from `projects/`, a name, an address or a code.
- Bambu's limits for the machine and the filament are hard limits. Never loosen a check to make something pass.
- Nothing here may start a print or change the printer. `scripts/printer.py` sends one message, a status request.
- To change the tool, follow `.agents/skills/develop-gcode-optimizer/SKILL.md`. Commands: docs/CLI.md.
- Write everything you discover into docs/FINDINGS.md before you finish, so the next session can pick up from there.
- README.md explains how it works, docs/WORKFLOW.md how to use it.
