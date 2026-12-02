---
description: Loop builder and checker until all checks pass
argument-hint: <task>
allowed-tools: Read, Grep, Glob, Bash, Task
model: sonnet
---

Run this task as a loop: $ARGUMENTS

## Step 0: align on the goal

Write a one-line task brief: goal, files involved, done criteria.
Pass this line to both the builder and the checker so all three are aligned.
Also read `docs/play-loop-design.md`: if the task would change the play-loop design itself (modes, stages, skip rule, memory tiers),
do not start. Stop and ask the user to approve the design change first.

## Loop

1. Dispatch the `builder` agent to implement the task (or fix the previous cycle's failures).
2. Dispatch the `checker` agent to run all checks (`make check`).
3. If the checker says ALL GREEN: stop. Show me the diff (`git diff` / `git status`) and the checker's per-check proof.
4. If the checker says FAILED: forward the checker's complete failure report to the builder verbatim.
   Do not interpret, summarize, or filter it. The builder needs the raw error text (file:line, tracebacks, intermediate output).
5. Go back to step 1.

## Cycle management

- At most 5 cycles. Announce "Cycle N/5" at the start of every cycle.
- Track the failing items after each cycle so the stop rules can be evaluated.
- The stop conditions and the escalation protocol are in `CLAUDE.md` under "Loop stop rules". Follow them strictly.
  When any stop rule fires, stop and escalate using that protocol; do not start another cycle.
- You orchestrate only. You never edit files yourself and never change the checker's tool list.
