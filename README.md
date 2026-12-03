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
agent/                    # pure play-loop logic: modes, actions, launch (menu exit), explore (control probes + stuck ladder), perception (frame diff), scene (adaptive scene-change tracker), score (SCORE programs), memory tiers, review, PlayLoop
agent/protocol_adapter.py # pure boundary adapter: tools list -> schemas, flat action dict -> (tool, params, legal) for the official Action
agent/official_action.py  # local Action dataclass, used only when the kit (gga) cannot be imported (unit tests)
submission/agent.py       # Kaggle entry point (Agent.step returns the official gga Action; never raises)
submission/step_log.py    # optional per-step JSONL log (GGA_STEP_LOG=<file>), the only I/O, off by default
tests/                    # unit tests + design-contract tests; kit_mocks.py mirrors the kit's Observation/ToolSpec/tools; synthetic.py = decoded-thumbnail scenarios
scripts/check.sh          # the single aggregate check
scripts/replay_frames.py  # open-loop replay of recorded frame directories through Agent (detection check, see below)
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
- `Agent.step()` never raises; any exception returns `Action("skip", {}, {})`.

Boundary with the kit (official interface, agent API 1.3): inside `agent/` an action is a flat dict
(`{"tool": "press_key", "key": "Space"}`); `submission/agent.py` converts it once with `agent/protocol_adapter.py` into
`gga.protocol.Action(tool, params, meta)` (`press_key` params `{"key", "hold_ms"?}`, `click` params `{"x", "y", "button"?}`,
`skip` params `{}`; meta `{"mode", "legal"}`). `tools` is a list of `ToolSpec`, normalised to name -> JSON schema; every action is
clamped/validated against the live schema and replaced by `skip` if it stays illegal. Observation fields are read through
`_get`, so dataclasses, namespaces and dicts all work: `info["remaining_s"] <= 0` ends the episode (skip, not a new game),
`last_action.dropped` entries are judged by `code` (`reload`/`relaunch` re-enter the menu, `input_failed`/`release_failed` do not),
and `last_action.ok == False` means the previous action was refused, so that probe/attempt is neither judged nor attributed.
Without the kit installed a local `Action` dataclass stands in (`agent/official_action.py`).

Step log (local runs): `GGA_STEP_LOG=/path/steps.jsonl` (read once when the Agent is built; or `Agent(step_log_path=...)`)
appends one JSON line per step: `game_id` (if the info has one), `step` (per game, 0-based), `global_step`, `elapsed_s`,
`action` (`tool`, `params`), `legal`, `mode`, `last_ok`. Never image bytes; any I/O failure silently disables it.

EXPLORE and STUCK have real generic logic in `agent/explore.py` (no game knowledge): EXPLORE short-presses the control keys
named in `controls`/`description` (arrows, WASD, Space, Enter, centre click) between empty control beats for about 2.4 s and
files each key under `memory.game.good_keys` / `bad_keys` by comparing its frame difference with the idle-noise estimate;
STUCK walks a ladder (direction keys, other keys, edge clicks), keeps a key that changes the screen, and on a full miss
re-reads the goal card, notes a death cause plus a prohibition and reports to the review ledger.

### Perception and launch (cycles 1-2)

- **Scene change is adaptive** (`agent/scene.py`, `SceneTracker`). It is fed decoded 32x18 thumbnails only. The game's own
  idle noise (mean absolute difference and share of changed cells between consecutive quiet frames, window of 10, robust
  quantile/MAD, never estimated from a single frame) sets the bar: a scene change is `floor + K x noise` on the distance to a
  reference frame (refreshed for every launch attempt, adopted for a verified new page) in either metric, reached by a real
  step between consecutive frames (not slow drift) and held for `MENU_EXIT_CONFIRM_TICKS` ticks after the attempt's settle
  window. A one-tick blip, a flicker back to the reference and an animated menu whose own noise is as big as the change do not
  exit. `frame_difference`, `FRAME_CHANGE_THRESHOLD`, `MENU_EXIT_DIFF` and `MENU_EXIT_CONFIRM_TICKS` are unchanged (the old
  absolute route still works as the second sufficient condition, but never on a tick the menu's own noise explains; an
  injected `difference_fn` keeps the old one-tick pace).
- **Idle observation and envelope (cycle 2).** Every menu episode (new game, reload, adopted page) starts with `IDLE_TICKS`
  (10 ticks = 2 s) in which no input is sent and the tracker measures the menu's own noise and its *envelope*: the largest
  mean and extent distance the unattended menu reaches over `ENV_HORIZON` (10) ticks. A scene change must exceed
  `ENV_K` (2) x envelope and `CHANGE_K` (2) x noise, and must be a step (cut), so a brightness pulse, a scrolling background,
  slow drift or a blinking block of the menu are not launches. Life verification compares the new scene with the
  pre-attempt activity, so pre-existing animation does not verify a launch. The reference follows slow drift during idle and
  cooldown but is frozen from the first attempt until its settle window ends. A return to the same menu (return-to-menu,
  revert, static game-over page, death) `rebase`s the tracker: reference := last frame, noise and envelope kept, only
  `REENTRY_IDLE_TICKS` (2) of idle; an adopted new page forgets both and idles the full 10 ticks. No idle phase without
  decodable thumbnails (nothing could be measured) and none under an injected `difference_fn` (oracle policy).
- **Transitions, cuts and slideshow menus (cycle 3).** A black or loading frame or a fade-in inside the idle phase used to
  inflate the envelope so that the first real launch was missed. The tracker now separates *transitions* (busy ticks) and
  *cuts* (whole-scene jumps far above the scene's own level). The idle phase is held (at most `IDLE_MAX_TICKS` = 30 ticks in
  all) until the last transition is `max(ENV_HORIZON, noise window)` quiet ticks old, and the envelope sampled around an
  isolated settled transition is dropped. A cut after an attempt that persists above the noise counts even when the envelope
  is stale (unless the menu keeps cutting on a cadence). A menu with at least two cuts in the last 60 ticks is a *cutting
  menu*: its cuts after an attempt are not a launch by themselves, life is not credited from cut ticks, and a verification
  needs two distinct controls that respond (probe or ladder hits that coincide with a cut count only as cut-like) after a hold
  of about 1.5 x the cadence; otherwise the launch ends unverified at the timeout and START_MENU is re-entered with the cut
  ticks remembered. `active` also has to exceed the largest consecutive difference of the envelope window.
- **Local blinks are not cuts, a lost game is found again, bounded STUCK ladder (cycle 4).** A *cut* must be a jump of a
  block of the scene: at least `BLOCK_SHARE` of the cells (0.2 since cycle 5, a majority in cycle 4) change by half of the
  mean step (`CUT_STEP_SHARE`); `CUT_SPREAD` (0.5) stays the whole-scene guard of the activity mask. A blinking cursor,
  sprite or highlight (up to a quarter of the screen, any brightness) is never a cut, so a menu with such a cursor is not a
  "cutting menu" and its real launch is verified. Cells that flip repeatedly in the same shape while nobody touches the scene
  (`MASK_MAX` 0.25 of the cells, repeated flip set, Jaccard >= `MASK_MATCH` 0.8) form an activity mask that is left out of the
  distances, so a large cursor does not inflate the idle envelope. A cut of a scene that is already cutting is never elevated
  (it is explained by its cadence); that removed a phase-dependent false exit of slideshows with period 7. The loop keeps a
  verified menu *baseline* apart from the local reference: a return to the menu needs `RETURN_CONFIRM_TICKS` (3) ticks near
  the pre-launch frame (a 1-2 tick look-alike frame is ignored; `MENU_EXIT_CONFIRM_TICKS` stays 2), and if the scene stays far
  from the baseline for `RESCUE_TICKS` (6) while showing life above the menu's envelope, the launch is re-declared (tentative,
  verified as usual, no input is replayed). A page that answers to ONE key and then stays put is verified in an ordinary menu
  (`SINGLE_HIT_HOLD_TICKS` = 30 ticks after the response, and no cut afterwards that a repeated press of that
  key at the same latency +-1 does not explain); cutting menus still need two distinct controls. The STUCK ladder keeps its
  order but sends one attempt per settle window (4 ticks) and pauses `COOLDOWN_TICKS` (50) after a whole round (was an input
  every tick once the 3 static returns were used up: 100 inputs per 100 ticks; now 9 per about 83 ticks).
- **Block cuts and the control audit (cycle 5).** A partial-screen carousel (a central block of 10-80 % of the screen that swaps
  images by itself and ignores every input) used to be taken for a launch and verified for good. Two changes: (1) a cut needs
  only `BLOCK_SHARE` = 0.2 of the cells, so a block of 40 % or more is a cut like a full-screen one and the menu is "cutting"
  (never verified: 0 or one 60-tick window); a cursor, sprite or highlight stays below 20 % and is still no cut. (2) A
  launch that verified without a control (`good_keys` empty or only a single coincidental answer) is *provisional* for
  `AUDIT_WINDOW_S` = 20 s of game time. After `AUDIT_TRIAL_S` = 5 s the loop presses a once-answered label (or the launch
  action) `AUDIT_TRIALS` = 6 times with control beats in between (the explore schedule); the press is answered when the screen
  shows activity above its own noise in its judging window; `AUDIT_TRIAL_PASS` = 4 answers (and more than the beats showed by
  themselves) prove the launch. At most `AUDIT_TRIALS - AUDIT_TRIAL_PASS` = 2 answers, on a screen that moves on its own in at
  least `AUDIT_BURSTS` = 3 separate events and on at most `AUDIT_CONSTANT_SHARE` = 40 % of the ticks, withdraw the launch: the
  label joins `bad_keys` and the failed set, what the probes concluded is forgotten, the replay action is dropped, the page's
  later launches need two distinct controls and the baseline rescue is off for the game; the loop is back in START_MENU and
  tries the remaining candidates under the usual pacing (a key already judged bad is not pressed again before the others). Not
  withdrawn: a game that answers (any trial pass), a screen in constant motion (a sprite, a scrolling world: a press cannot be
  told from the motion, so no trial is spent either), a screen that moves once and then stops (game over: STUCK and the return
  rules handle it), an unreliable stretch (the trial is void) and a menu that returns to the menu look every few seconds (the
  audit is carried across the return and its replay: time, evidence and burst count are kept). Cost: a *false* launch takes up to
  about 60-65 ticks (12-13 s) per candidate label before it is withdrawn, and the candidate list is walked once more: up to
  398 non-menu ticks of 600 for 10-30 % blocks (see limitations); a real game with a control that answers pays six extra presses
  of one label once; a click-to-start game pays the same with its click label.
- **No-Pillow policy.** Undecodable thumbnails make the difference unreliable (`Perception.reliable = False`,
  `difference_source = "bytes"`). An unreliable difference never confirms a menu exit, never judges a probe (INCONCLUSIVE),
  never counts as a launch success and never moves the stall timer: the agent stays in START_MENU and tries the candidates in
  order, slowly, with a cooldown. A pure-Python JPEG decoder is the real fix and is not done.
- **Slower, verified launches.** One input per settle window (`SETTLE_TICKS`, 4 ticks = 0.8 s), candidates ordered text cues,
  generic keys (Space, Enter), generic clicks, Escape last; bursts of at most 8 attempts and 3 clicks, then a 10 s cooldown.
  A scene change is tentative until the new scene shows life (activity above its own noise) or control (a probe or ladder
  attempt that works). A static new scene after EXPLORE plus the first STUCK round is *unverified*: the candidate label goes
  to `bad_keys`, the current frame becomes the new menu baseline, START_MENU is re-entered and the remaining candidates go
  on. After a verified launch, a frame that stays near the menu baseline for 2 ticks (or a long static screen plus an
  exhausted ladder, at most 3 times) is a return to the menu: the `on_death_or_reload` path replays the verified action.
- **SCORE mode** (`agent/score.py`, still no game knowledge): short `sequence` programs from the verified `good_keys` (hold one
  good key, then a different one, 0.4-1.0 s in total, final release step `{"keys": [], "duration_ms": N}`), every 5th program is
  a short tap of an untried or neutral control (judged against recent noise, unreliable = no verdict). Without good keys the
  parsed controls are tapped in rotation every 4th tick; when every parsed control has been judged bad the rotation still runs
  over all of them (only after the launch is verified: while it is not, more input only adds chance coincidences). The skip
  rule applies as before.

### Replaying recorded frames

```bash
python3 scripts/replay_frames.py DIR [DIR ...] [--controls TEXT] [--width W --height H] [--no-pillow]
python3 scripts/replay_frames.py --self-test
```

`DIR` holds JPEG/PNG frames sorted by name (one per 200 ms tick). Output is one JSON line per directory: steps, first step
that leaves START_MENU (`null` if never), mode histogram, skip count and ratio, input coverage (share of time an emitted
program is running, from the programs' durations), actions per tool, launch attempts and clicks, and whether START_MENU was
re-entered. **Open-loop limit:** the recorded frames do not depend on what the agent does, so the replay cannot see the effect
of its own inputs. It validates *detection* (is the scene change recognised, how much does the agent skip) on frames
somebody else produced; it does not show that any input launches or plays a game. `--no-pillow` blocks the PIL import and
must report `first_step_leaving_start_menu = null`.

### Honest limitations

- Every perception constant is either a generic physical floor (jitter, minimum change that is visible on a 32x18 grid) or a
  documented timing constant (settle window, confirm ticks, cooldown); the criteria themselves are relative to the game's own
  noise. The numbers in the tests (change 0.02-0.07, noise 0-0.01) are sanity examples, not fitted values.
- Without Pillow the menu is never left (by policy). The Kaggle image may not have Pillow: decide on a vendored wheel or a
  pure-Python JPEG decoder.
- A launch into a scene as active as the animated menu it left cannot be told apart from a game by life alone. An
  animation that only *starts at the first attempt* leaves no pre-attempt observation to compare with and can end
  **verified** (measured in the synthetic stress: a global pulse of 0.06 / 10 ticks or 0.02 / 12 ticks leaves the menu 5 ticks
  after the first attempt and stays in SCORE; 0.03 / 6 and 0.1 / 8 never leave; a local highlight pulse of 0.3 / 10 ticks leaves
  for 2 ticks and ends unverified). An animated settings page whose animation starts after a later click ends unverified.
- Slideshow menus (periodic full-screen cuts). Measured over 400 ticks (3-8 seeds each): periods 4 to 10 (every integer)
  never leave START_MENU (32-35 inputs); periods 11, 12, 14, 16, 20 have one false exit (first at tick 15-23) that lasts 60
  ticks (modes explore 13, score 34-47, stuck 0-13) and ends unverified, unrecorded and back in START_MENU; random periods
  4-12: 0-60 non-menu ticks (1 seed of 5), 13-30: 103-180 non-menu ticks (at most 38 inputs per 400 ticks). Full-image cuts
  are never verified or recorded for replay in these runs. **Weaker cases:** a menu that steps by a small uniform offset at
  random intervals is verified by coincidence when the intervals are long, because one response to one key and then quiet
  is exactly what a static responding page looks like (the price of accepting single-key pages): gaps 13-30 ticks: 1 of 16
  seeds, 20-40: 5 of 16, 30-60: 0 of 16 (cycle 5: unchanged; these are launches verified by one coincidental answer with no
  later bursts, the audit window ends them only when the 20 s show at least three events). A slow fade below `BUSY_FLOOR` (0.02 mean difference per tick) is not seen as a
  transition.
- Partial-screen carousels (cycle 5), 600 ticks, block 10-80 % of the screen swapping to a new image every P = 6-20 ticks, 5
  seeds each (the same with a carousel of 8 repeating images): never verified at the end (0 of 210 in both modes; cycle 4:
  116 and 82 of 210), blocks of 40 % or more: 0 or 60 non-menu ticks; blocks of 10-30 %: up to 398 non-menu ticks per 600
  (new images) or 440 (8 repeating images) because each false launch is audited for up to 20 s per candidate before it is
  withdrawn; they are verified for some seconds in between (in 2-5 of 5 seeds in most cells). A block of 10-30 % that swaps
  every 10 ticks is not taken for a launch at all (0 ticks, 15 seeds). **Not covered (measured, 5 seeds,
  600 ticks, new images):** swap periods of 28-35 ticks with a 10-30 % block end verified in the cells share 0.1: P=28, 30,
  35 5 of 5; share 0.2: P=28 2 of 5, P=35 1 of 5; share 0.3: P=28 5 of 5 (P=22, 25, 40 and the other cells 0 of 5) - the
  20 s window shows fewer than three events, so the audit has no conclusive evidence and keeps the launch; share 0.3 with a
  swap every 4 ticks ends verified in 1 of 5 seeds (565 non-menu ticks in that seed); swaps every 2-3 ticks never leave the
  menu at all (0 ticks). A block that swaps on more than 40 % of the ticks and ignores input cannot be told from a game that
  moves by itself, and is kept if it ever got verified.
- A slow large blinking block (25-40 % of the screen, flip period 12 or 20 ticks) costs 10 / 18 non-menu ticks per 400 (cycle 4:
  145 / 170); a block above 25 % is a cut now and is not masked.
- KNOWN DEFECT F5 (found by the cycle-5 checker, not fixed: the 5-cycle limit was reached): the control audit counts the screen
  activity caused by the agent's own probe and trial presses as "moves on its own", so a genuine game that reacts to input only
  (static otherwise) is WITHDRAWN and then not replayed in two situations: (a) an input-ignoring pause of 4 s or more that starts
  2-5 s after launch, (b) a response latency of 4, 6, 8, 10 or 15 ticks (0.8-3 s). In 3000-tick synthetic runs such a game is never
  played again. Without the audit these scenarios stay verified, but the partial-screen carousel menus (F4) would then stay
  verified forever. Next cycle: attribute activity during probe/trial windows to the press, widen the trial window to the
  measured response latency, and require two failed trials before withdrawing. The audit can also press the launch label
  (Space, Enter, Escape or a click) up to 6 times in a live game.
- The audit trusts the tracker's `active` flag to say that a press was answered: a game that answers only to a key that is not
  in its parsed controls and not in the generic probe list is never proven, and is withdrawn only if the screen also moves
  by itself in separate events on at most 40 % of the ticks; one that moves by itself on more than 40 % of the ticks keeps
  the launch.
- A blinking cursor is handled up to a quarter of the screen (tested 1 to 100 cells of 576, flip periods 3-8, steps 100-255,
  6-48 cells at amplitudes 100/200/255 also in the checker's grid); a cursor that flips less often than the 30-tick idle hold
  (period >= 30) is not learned as an activity mask and may still look like a change once.
- A menu look-alike frame of 3 or more ticks inside a verified game returns to START_MENU for 6-7 ticks and the game is then
  re-declared by the baseline rescue (no input is replayed); 1-2 ticks are ignored. The rescue also verifies a menu-less
  game that starts after black ticks (it records an Enter or a click as the launch) and can verify an animated game-over page
  that is far from the menu, alive and long enough. A slow pulse (period 80) and a static far page are not rescued.
- The STUCK ladder is paced (one attempt per 4 ticks, 50 ticks off after a whole round). An unverified static page therefore
  costs about 47 non-menu ticks per cycle instead of 23 (the same 17 attempts, but spread out).
- A very slow brightness pulse longer than the idle window (80-160 ticks) is handled in the tests, a pulse stronger than the
  window can sample is not guaranteed. A cut on top of a strongly pulsing menu must exceed twice the envelope to be seen.
- Spiky (heavy-tailed) menu noise of 0.05 / 0.1 per cell can still give a short (4-7 ticks) false exit in 1-2 of 12 runs.
- A menu whose three pages ping-pong between click targets is bounded and ends unverified, but may leave START_MENU for tens
  of ticks per cycle.
- A purely static menu with idle noise 0.01 and a launch of only 0.015 mean change never exits (the change is below
  2 x noise); at noise 0.005 it still exits 3 ticks after the change.
- Static games (puzzles that only change on input) may be reported unverified once and re-tried.
- SCORE is deliberately minimal: it replays what worked, it does not know what scores. Player locating and goal extraction are
  still missing.
- Under the no-Pillow policy, byte-differing fake frames never leave the menu; tests that need a menu exit inject a numeric
  `difference_fn` (or a decoder) into `PlayLoop`.

## Next steps (not done)

- Adapter to the official kit is done (official `Action`, `ToolSpec` list handling, step log via `GGA_STEP_LOG`). Remaining gaps:
  the real 4-game smoke script (`scripts/smoke_4games.sh`, needs the kit and xvfb), the goal-card extraction,
  player locating (heuristics first, VLM later), and a SCORE reward/stop policy beyond the minimal generic one.
- Pillow availability: the kit's wheels do not include Pillow and it is not guaranteed on the Kaggle image. Frame differencing
  (`agent/perception.py`) uses it when present and otherwise compares JPEG bytes, which is flagged unreliable and never leaves
  the menu; decide whether to vendor a Pillow wheel or write a pure-Python JPEG decoder/comparison.
- START_MENU launch/replay is done with tolerant frame differencing and a sustained 2-tick menu exit, so animated menus are not mistaken for game start. Explore probing and stuck recovery are done (`agent/explore.py`).
- Real 4-game smoke, then Kaggle packaging, both infra black box.

## Models and secrets

The tutorial runs Claude Code against StepFun `step-3.7-flash` through `~/.claude/settings.json`.
**This project does not configure that and stores no API keys.** In the Cursor Project the builder and checker run as Cursor
workers; model choice is a separate decision and is not encoded in this repo (`model: sonnet` in the agent files is only the
Claude Code alias from the tutorial). Never commit Kaggle tokens (`~/.kaggle/access_token`) or model API keys;
`.gitignore` blocks the common names.
