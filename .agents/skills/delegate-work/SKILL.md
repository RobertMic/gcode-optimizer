---
name: delegate-work
description: Split work on gcode-optimizer between an expensive model that plans and reviews and a cheaper model that follows the plan, to save usage. Use before starting any change here that takes more than a few small edits, and when deciding whether to spawn a subagent. Not for preparing a print; that is optimize-3d-print.
---

# Split the work between two models

The user has limited usage. Thinking belongs in an expensive model, typing in a cheaper one. This works with any
assistant and any provider: "expensive" means the strongest model available to you, "cheaper" the mid-range one.

| | Model | Thinking | Does |
|---|---|---|---|
| Planner | expensive | about high | understands the problem, decides, writes the plan, reviews the result |
| Subagent | cheaper | about medium | carries out a written plan and reports back |

## The planner keeps

- finding out why something is wrong or slow
- design, trade-offs and anything the user must decide
- everything that touches the printer's or filament's limits, or the checks that enforce them
- edits of a few lines: explaining them costs more than making them
- reading the subagent's changes before telling the user they are done

## When to spawn a subagent

Spawn one when the plan is written, the steps need no more decisions, and there is enough work to be worth it:

- edits across several files
- repetitive changes, new test cases, documentation
- running tests and fixing simple failures
- commands with long output, when only the result matters

Do not spawn one for a tiny task, for a plan that still has open questions, or to look at something you must understand
yourself. A subagent starts with nothing: it reads the files again, and that has to cost less than it saves.

## Write the plan so it needs no guessing

Give the subagent all of this, because it cannot see your conversation:

1. The goal, in one sentence.
2. The files and functions to change, and what each change is.
3. What must stay the same.
4. The command that checks it, and the expected result.
5. When to stop and ask.
6. What to report: what changed, the test result and any surprises, in under 15 lines.

## Keep it cheap

- Run one subagent at a time, and send follow-ups to the same one instead of starting another. Two never edit the same
  files.
- Set the cheaper model and medium thinking explicitly. Some assistants otherwise copy the planner's settings, or ignore
  the choice when a subagent inherits the whole conversation.
- Do not repeat the subagent's work. Read its diff and its test result, not every file again.
- Measure print or run times one at a time, with nothing else running.
- If a subagent fails twice on the same step, the plan is wrong. Take the step back and think again.

## The subagent's rules

- Follow the plan. If it does not match the code, stop and report it; do not improvise.
- AGENTS.md still applies: never loosen a check, never touch the printer, nothing private in the repository.
- Do not commit, push or spawn more subagents.
- Write in ASD-STE100 Simplified Technical English, and keep thinking and text short.

## If you cannot spawn subagents or choose a model

Do the work yourself, in the same order: plan, carry out, review. If the plan is long and mechanical, tell the user they
could have a cheaper model carry it out in a fresh session, and write the plan so that it stands alone.

## What the user can do

- Stay on one model within a conversation. Switching makes the new model process the whole conversation again.
- Start a fresh session for a new topic. `docs/FINDINGS.md` carries over what was learned.
