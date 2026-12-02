# Kaggle Generalist Gaming Agent (GGA) with Loop Engineering

Solo entry for the Kaggle Generalist Gaming Agent competition: one `Agent` plays 32 unseen browser games
(10 min each, 20 fps, one decision per ~200 ms, offline notebook, one RTX Pro 6000).

This repo is built with **Loop Engineering** ([Datawhale tutorial](https://zhuanlan.zhihu.com/p/2053249447237366577)):
split writing code and checking code into two agents, let an orchestrator loop them, and stop only at ALL GREEN.
The human reviews the final diff and the ALL GREEN proof instead of checking every step.

## Two loops, do not confuse them

| Loop | What it is | Where it lives |
|---|---|---|
| **Inner: play loop** | The in-game cognitive loop: read goal, perceive, decide mode, choose action, remember, review | `docs/play-loop-design.md` (design, owned by Junjia), `agent/` (pure logic), `submission/agent.py` (entry) |
| **Outer: Loop Engineering** | `builder` writes, `checker` verifies, `/loop` repeats up to 5 cycles | `.claude/agents/`, `.claude/commands/loop.md`, `CLAUDE.md` |

## Layout

```text
.claude/
  agents/builder.md       # write/fix only (Read, Write, Edit, Glob, Grep, Bash)
  agents/checker.md       # check only (Read, Grep, Glob, Bash: no Write/Edit)
  commands/loop.md        # /loop <task> orchestrator, max 5 cycles
CLAUDE.md                 # stop rules (6 conditions), red lines, escalation protocol, short project context
docs/play-loop-design.md  # approved play-loop design: the gate for builder work
agent/                    # pure play-loop logic: modes, actions, launch (menu exit), explore (control probes + stuck ladder), perception (frame diff), memory tiers, review, PlayLoop
submission/agent.py       # Kaggle entry point (Agent.step); stub today, always legal (skip)
tests/                    # unit tests + design-contract tests
scripts/check.sh          # the single aggregate check
scripts/smoke_4games.sh   # placeholder for the 4-game smoke (xvfb), exits non-zero until implemented
Makefile                  # make check
```

## Using the loop

1. Open this repo in Claude Code (or any runner that reads `.claude/`).
2. Run `/loop <task>`, e.g. `/loop implement START_MENU launch-action parsing and replay-after-death, with unit tests`.
3. The orchestrator dispatches `builder`, then `checker` (`make check`). On `FAILED` it forwards the checker's raw report to
   the builder unchanged. It stops on any of the six stop rules in `CLAUDE.md`.
4. You get either `ALL GREEN` with per-check proof plus the diff, or an escalation report (cycle, failing items, fixes tried, why it won't converge).
5. Review the diff. Only play logic needs your judgment; everything else is covered by checks.

Design changes (new mode, different skip rule, memory tier change) are **never** done inside `/loop`.
They are yes/no questions for the owner first. `docs/play-loop-design.md`, `CLAUDE.md`, `.claude/` and
`tests/test_play_loop_contract.py` are in `.github/CODEOWNERS` for that reason.

## The check command

```bash
make check        # = bash scripts/check.sh
```

| Check | What it runs | Status |
|---|---|---|
| `syntax` | `python3 -m compileall` over `agent submission tests scripts` | active |
| `import` | `from submission.agent import Agent; Agent()` | active |
| `unit` | `python3 -m unittest discover -s tests -t .` (pure logic + design contract) | active |
| `smoke` | 4 practice games (`off_line`, `blarglike`, `cavebots`, `asteroid_capitalist`) for 1 minute each | **placeholder: prints `SKIPPED`** |

Python 3.10+ standard library only; no GPU, browser, or network needed for `make check`.

### The 4-game smoke (later, infra black box)

`scripts/smoke_4games.sh` documents the intended run: headed Chromium under `xvfb-run -a` with llvmpipe
(`LIBGL_ALWAYS_SOFTWARE=1`, `GALLIUM_DRIVER=llvmpipe`, do not set `GGA_HEADLESS`), one `python3 -m gga.runner --game <id>
--agent submission/agent.py --minutes 1` per game, then a summary (launched, menu dwell, illegal actions, steps).
It needs the competition kit, which is not in this repo. Until implemented it exits non-zero, and `make check`
reports it as `SKIPPED`, never as a pass. Enable with `GGA_SMOKE=1 make check` once it is real.

## Play-loop stub (what is encoded already)

- Six stages in `agent/play_loop.py` (`PlayLoop.tick`): `read_goal`, `perceive`, `decide_mode`, `choose_action`, `remember`, `micro_review`.
- Four modes in `agent/modes.py`: `START_MENU`, `EXPLORE`, `SCORE`, `STUCK`; `SCORE` needs a goal card and finished exploration.
- Sequence/skip rule in `agent/actions.py`: skip while `program_left_s > 0.25` unless emergency; schema check and viewport clamp.
- Three memory tiers in `agent/memory.py`: step (5 ticks), game rules (survive death/reload, cleared on new game), meta priors per genre.
- Single-variable review ledger in `agent/review.py`.
- `Agent.step()` never raises; any exception returns `skip`.

EXPLORE and STUCK have real generic logic in `agent/explore.py` (no game knowledge): EXPLORE short-presses the control keys
named in `controls`/`description` (arrows, WASD, Space, Enter, centre click) between empty control beats for about 2.4 s and
files each key under `memory.game.good_keys` / `bad_keys` by comparing its frame difference with the idle-noise estimate;
STUCK walks a ladder (direction keys, other keys, edge clicks), keeps a key that changes the screen, and on a full miss
re-reads the goal card, notes a death cause plus a prohibition and reports to the review ledger. SCORE-mode policy, player
locating and goal extraction are still stubs that return `skip`: structure first, no GPU required.

## Next steps (not done)

- Adapter from the plain-dict `Action` to the official `Action` type of the competition kit.
- START_MENU launch/replay is done with tolerant frame differencing (`agent/perception.py`, optional Pillow, byte-compare fallback) and a sustained 2-tick menu exit, so animated menus are not mistaken for game start. Explore probing and stuck recovery are done (`agent/explore.py`). Next gaps: SCORE-mode policy, player locating, goal-card extraction (heuristics first, VLM later), then the real smoke.
- Real 4-game smoke, then Kaggle packaging, both infra black box.

## Models and secrets

The tutorial runs Claude Code against StepFun `step-3.7-flash` through `~/.claude/settings.json`.
**This project does not configure that and stores no API keys.** In the Cursor Project the builder and checker run as Cursor
workers; model choice is a separate decision and is not encoded in this repo (`model: sonnet` in the agent files is only the
Claude Code alias from the tutorial). Never commit Kaggle tokens (`~/.kaggle/access_token`) or model API keys;
`.gitignore` blocks the common names.
