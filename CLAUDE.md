# CLAUDE.md

## Project context

Solo entry for the Kaggle **Generalist Gaming Agent (GGA)** competition. One `Agent` object plays 32 unseen browser games
(10 minutes each, 20 fps, one decision every ~200 ms, offline Kaggle Notebook, single RTX Pro 6000).

- **Owner / gatekeeper:** Junjia Zhang. Junjia approves **play logic only** (`docs/play-loop-design.md`). Everything else
  (Chromium, Xvfb, GPU, SGLang, Kaggle packaging) is a black box for builders/checkers and is not reviewed by hand.
- **Two loops:**
  - *Inner loop (in game):* the 6-stage play loop: read goal, perceive, decide mode, choose action, remember, review.
  - *Outer loop (engineering):* `/loop <task>` runs `builder` -> `checker` until ALL GREEN. This file is its brake.
- **Entry point:** `submission/agent.py` exports `Agent`. Pure play-loop logic lives in `agent/`.
- **One check command:** `make check` (see `README.md`). The checker discovers it from the repo config.
- No secrets in the repo. Never commit Kaggle tokens or model API keys.

## Loop stop rules

### Stop conditions

The loop stops as soon as any one of these holds:

1. **ALL GREEN:** every check passes. Stop and attach proof for each check.
2. **Cycles exhausted:** the 5-cycle cap is reached. Stop and report the items still failing, what each cycle tried, and why it did not work.
3. **Same failure two cycles in a row:** the builder is guessing, not fixing. Stop and escalate.
4. **Regression:** a fix made a previously passing check fail. Stop and state which change caused it.
5. **No real progress:** the number of failing items did not drop for 2 consecutive cycles. The task is probably too big; split it into smaller sub-tasks.
6. **Suspected capability boundary:** the builder keeps failing for reasons that involve external dependencies or environment problems it cannot reach (browser, Xvfb, GPU, network, Kaggle). Stop and report the blocker.

### Red lines

- Never report success without checker output.
- Never weaken, delete, or skip a check to reach ALL GREEN. A placeholder check must report `SKIPPED`, never pass.
- Never modify the checker's tool allowlist (`.claude/agents/checker.md` must not gain Write/Edit).
- Never change `docs/play-loop-design.md` or this file's stop rules inside a loop; those changes need Junjia's approval.

### Escalation protocol

When stopping and escalating to Junjia, always include:

- Current cycle (Cycle N/5)
- List of items still failing
- For each item, the fixes already tried
- Your judgment: why continuing the loop will not solve it

## Play-loop gate

Work that changes modes, stage order, the sequence/skip rule, memory tiers, or the review discipline is a **design change**.
It is never started inside `/loop`. Escalate it as a yes/no question for Junjia first.
Work that implements the already-approved design (stubs -> real logic, tests, schema validation, logging) is fair game.
