# Private data (2026-12-18)

Back to [FINDINGS.md](../FINDINGS.md).

- The repository is meant to become public. `projects/`, `prints/` and `runs/` are Git-ignored: they hold private models, their G-code and pictures of them.
  G-code and thumbnails show a model's text even where a text search finds nothing.
- The boarding pass sample is now fictional: text, initials, QR code (an example.com link), names inside the 3MF and thumbnails. The untouched originals
  are in `projects/private_boarding_pass/`; never copy them out. Its lettering is a 5×7 dot font with one box per horizontal run of dots, so it was
  rewritten by decoding the boxes and building new ones at the same size.
- On 0.4 mm the smallest grey "N"s (0.27 mm dots) print close to "M" at 85% too. Only looking at a crop shows it.
- The printer's address is in the macOS keychain (account `printer-address`), no longer in `runs/`. `[printer] address` in config.toml is refused.
  Tests stand in for `security`; they never touch the real keychain.
- The key for encrypted remote jobs is in the keychain (account `job-key`) and in the GitHub secret `JOB_KEY`. Use it only
  through `./dev job --private` and `./dev key`; never read or print it. If it does not exist or leaks: `.agents/skills/run-remote-job/SKILL.md`.
- Before each push: the repository is public. Commit nothing from `projects/`, and name no private model in the docs. The user is fine with their
  e-mail address on commits.
