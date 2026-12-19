#!/usr/bin/env bash
# Runs on GitHub: opens $IN/1.enc, runs its run.sh, and seals the results. Nothing that run.sh writes is public. .agents/skills/run-remote-job/SKILL.md
set -euo pipefail
: "${JOB_KEY:?there is no secret JOB_KEY}"
aes=(openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -pass env:JOB_KEY)
work=$(mktemp -d); mkdir "$work/in" "$work/out"
"${aes[@]}" -d -in "$IN/1.enc" | tar xz -C "$work/in"
code=0
(export IN="$work/in" OUT="$work/out"; env -u JOB_KEY bash "$work/in/run.sh" > "$work/out/log.txt" 2>&1) || code=$?
tar cz -C "$work/out" . | "${aes[@]}" -salt -out "$OUT/result.enc"
exit $code
