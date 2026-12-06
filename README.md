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
agent/                    # pure play-loop logic: modes, actions, launch (menu exit), explore (control probes + stuck ladder), perception (frame diff), jpeg_thumb (pure-stdlib JPEG -> 32x18 thumbnail, no Pillow), scene (adaptive scene-change tracker), score (SCORE programs), memory tiers, review, PlayLoop
agent/protocol_adapter.py # pure boundary adapter: tools list -> schemas, flat action dict -> (tool, params, legal) for the official Action
agent/official_action.py  # local Action dataclass, used only when the kit (gga) cannot be imported (unit tests)
submission/agent.py       # Kaggle entry point (Agent.step returns the official gga Action; never raises)
submission/step_log.py    # optional per-step JSONL log (GGA_STEP_LOG=<file>), the only I/O, off by default
tests/                    # unit tests + design-contract tests; kit_mocks.py mirrors the kit's Observation/ToolSpec/tools; synthetic.py = decoded-thumbnail scenarios; mini_jpeg.py = no-Pillow baseline JPEG writer; data/ = 8 real kit frames + golden Pillow thumbnails + progressive JPEGs
scripts/check.sh          # the single aggregate check
scripts/replay_frames.py  # open-loop replay of recorded frame directories through Agent (detection check, see below)
scripts/bench_jpeg_thumb.py # timing and error table of the pure-stdlib JPEG decoder (real frames in tests/data, Pillow synthetic frames)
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

### Kaggle single-file bundle

```bash
python3 scripts/pack_kaggle_agent.py
# writes dist/agent.py
```

The generated file embeds `agent/` and the submission entry under a private `_gga_impl` package, so copying only that file
to `/kaggle/working/agent.py` is sufficient. It prefers `gga.protocol.Action` when the kit provides it and falls back to
the repository's compatible `Action` otherwise. `dist/` is gitignored and the bundle must be regenerated from source.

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
  launch that verified without a control (`good_keys` empty or only a single coincidental answer) is *provisional* and is
  audited by the cycle-6 control audit (see the "Control audit" bullet in the limitations below for the rules, constants and
  costs). A *false* launch is withdrawn after about 100-120 ticks and the candidate list is walked once more: up to 416 (new
  images and 8 repeating images) non-menu ticks of 600 for 10-30 % blocks (see limitations).
- **No-Pillow policy (unchanged) and the pure-stdlib decoder (loop 7).** Frames that cannot be decoded make the difference
  unreliable (`Perception.reliable = False`, `difference_source = "bytes"`). An unreliable difference never confirms a menu
  exit, never judges a probe (INCONCLUSIVE), never counts as a launch success and never moves the stall timer: the agent
  stays in START_MENU and tries the candidates in order, slowly, with a cooldown. What changed is *which* frames are
  undecodable: Pillow is not in the kit's wheels, so `decode_thumbnail` now falls back, after Pillow, to
  `agent/jpeg_thumb.py`, which decodes the kit's baseline JPEG frames to the same 32x18 grayscale thumbnail in pure stdlib
  Python. Frames both decoders accept give a reliable pixel difference exactly as with Pillow; only progressive/corrupt JPEG,
  other formats without Pillow and the injected `decoder` that returns None remain byte-equality frames (see "Pure-Python
  JPEG decoder" below).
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

### Pure-Python JPEG decoder (loop 7)

`agent/jpeg_thumb.py` (`decode_jpeg_thumbnail(data) -> list[int] | None`, stdlib only, no I/O, deterministic) turns the kit's
JPEG frames into the 576-value 32x18 grayscale thumbnail that `Image.open(...).convert("L").resize((32, 18), BOX)` gives.
`agent/perception.py::decode_thumbnail` tries Pillow first (that path is untouched, byte for byte) and the pure decoder when
Pillow is missing or fails; an injected `decoder` hook still wins over both.

- **How.** Parse the markers (SOI, APPn/COM skipped, DQT, SOF0/SOF1 8-bit Huffman, DHT, DRI/RSTn, SOS), Huffman decode every
  block of every component with 16-bit lookup tables (built once per DHT and cached, at most 12), skip the AC coefficients
  (EOB, ZRL, 0xFF00 stuffing, restart markers) and keep the luma DC level of each 8x8 block (DC x quantiser / 8 + 128, DC
  prediction undone). The block grid is then resampled to 32x18 with a port of Pillow's BOX coefficients (a pixel belongs to
  the cell that contains its centre, blocks hanging over the image edge only count for the pixels that exist), then rounded
  and clamped. The DC level is a block's mean, and the integral of every AC basis function over a whole 8x8 block is zero, so
  a cell that contains whole blocks needs nothing else. **A cell edge that cuts a block needs more** (loop 7, cycle 2): at
  640-class frames the thumbnail cell is 20x35 px, most blocks on the 31 + 17 cell boundaries are cut, and the block mean
  would be given to the pixels on both sides of a hard edge (cycle 1: errors of 5 levels on average, up to 26, 25 of 42
  scenario runs different from Pillow). For exactly those luma blocks (found from the geometry, no frame size or game is
  special-cased: 23 % of the luma blocks at 1600x1000 and 1600x900, 36 % at 640x640, none at 256x144 where the cells are whole blocks, all at
  tiny images) the decoder
  also reads the value bits of the AC symbols (a second lookup table that keeps the symbol's size) and adds, per thumbnail
  cell the block overlaps, the exact integral of the block's AC inverse DCT over the pixels of the intersection
  (coefficient x dequantiser x per-axis sums of the DCT basis function, two multiplications per nonzero coefficient and
  intersection, no IDCT, no pixel plane). A block that is cut by vertical edges only needs just its first-row coefficients
  (the horizontal frequencies; the other basis functions integrate to zero over whole rows), one cut by horizontal edges only
  its first column; the Huffman pass stops reading values after the last such coefficient. Blocks inside one cell, all
  chroma blocks and blocks whose first AC symbol is EOB keep the cheap path. A full-plane decode with clamping per pixel is
  deliberately not implemented; the residual against Pillow is that clamping (hard 1-px stripes), rounding and the chroma/colour conversion.
- **Supported.** Baseline and extended-sequential (SOF0/SOF1) 8-bit Huffman JPEG, one interleaved scan, 1 component or 3
  components (first = luma at full resolution; 4:2:0, 4:2:2, 4:4:0, 4:4:4, 4:1:1), restart intervals, 8/16-bit quantisation
  tables, APPn/COM segments, up to 8192 px per side and 16 Mpx.
- **None (never an exception, never garbage).** Progressive (SOF2) and any other SOF (lossless, hierarchical, arithmetic,
  12-bit), 2- and 4-component images (CMYK/YCCK), RGB-coded JPEG (Adobe transform 0, ids R/G/B), several scans, PNG/GIF/other
  formats, truncated or corrupt data (invalid Huffman code, coefficient overrun, missing restart intervals, scan shorter than
  the image needs), missing DHT/DQT/SOF/SOS, zero or absurd dimensions (a header that promises more blocks than the bytes can
  hold is rejected before anything is allocated: microseconds), non-bytes input. A JPEG that only lacks its EOI marker is
  accepted.
- **Policy for undecodable frames is unchanged.** `decode_thumbnail` returns None, `compare_frames` returns byte equality
  flagged unreliable (`source = "bytes"`), and an unreliable difference never confirms a menu exit, never judges a probe and
  never counts as a launch success (tests: `tests/test_unreliable_diff.py`, `tests/test_pure_jpeg_loop.py`).
- **Cache.** The last `PURE_CACHE_SIZE` = 4 pure decodes (also failed ones) are kept in `perception._pure_cache`, keyed by
  `(len, hash)` and verified by comparing the stored bytes, so `frame_difference` / `compare_frames` on the same frames decode
  each frame once, different bytes with the same length (or even the same hash) are never confused, results are handed out as
  copies, and the memory is bounded (4 frames). The play loop itself decodes each frame once per tick and keeps the previous
  thumbnail.
- **Accuracy vs Pillow** (`tests/test_jpeg_thumb.py`, golden Pillow thumbnails in `tests/data/golden_thumbnails.json`;
  levels 0..255). Real kit frames (8 final screenshots, 3 sizes): max |error| of a thumbnail cell 1-2 (cycle 1: 2-10) and
  mean |error| 0.003-0.11 (cycle 1: 0.03-0.62); the difference between two frames (mean |a-b| / 255) differs from the Pillow one by
  at most 0.00065 over the 28 real pairs (cycle 1: 0.0006; same frame through both decoders: <= 0.0004), and the
  moved/idle classification at `FRAME_CHANGE_THRESHOLD` (0.02) agrees for all pairs that are not within a factor 2 of it.
  Hard-edged flat-cell grids (what the loop's synthetic scenes look like once encoded; q85 4:2:0 and a forward-DCT gray
  writer; 6 random 32x18 grids each): decoder vs the grid levels, mean / max error, cycle 1 -> cycle 2:

  | frame size (cell) | cycle 1 | cycle 2 |
  |---|---|---|
  | 640x630 (20x35 px) | 12.6 / 38 | 0.00 / 0 |
  | 640x360 (20x20 px) | 14.6 / 41 | 0.00 / 0 |
  | 640x640 (20x35.6 px) | 12.7 / 38 | 0.00 / 0 |
  | 1600x900 (50x50 px) | 7.0 / 27 | 0.00 / 0 |
  | 256x144 (8x8 px) | 0 / 0 | 0 / 0 |
  | 33x17 (cells smaller than a pixel; Pillow itself is 8.8 / 223 off the grid) | 65 / 161 off the grid | 8.84 / 223 (= Pillow, 0.03 / 1 from it) |

  In the play loop (the checker's D-grid and F4-grid scenarios rendered as q85 4:2:0 JPEGs, 42 runs each): at 640x630 the pure
  decoder differed from Pillow in 25 of 42 runs in cycle 1 and in **0 of 42** now (6 of 24 clock scenarios withdrew with 208
  Esc/Enter/click presses after verification; now 0 and 0, identical to Pillow and to the ideal grid except for the 2 of 42
  runs where Pillow itself differs from the ideal grid); at 1600x900 9 of 42 differed in cycle 1 and **0 of 42** now.
  Synthetic quality-85 JPEGs at the kit sizes (1600x1000, 1599x999, 1600x900, 640x640), decoder vs Pillow: flat 0, gradient <= 1
  (mean 0.06), text/rectangles <= 1 (mean 0.07; cycle 1: 12), noise <= 1 (mean 0.05), 1-px black/white/red stripes (pathological:
  Pillow clips every overshooting pixel, a linear decoder cannot) <= 4 (mean 3.2-3.7; the difference of such a stripe pair can be
  off by up to 0.014). Restart markers, grayscale, 4:4:4, 4:2:2 and 4:2:0 behave alike. Images from `tests/mini_jpeg.py` (random AC
  terms of any size, including coefficients far outside the pixel range) match an independent oracle (the box average of
  the exact unclamped inverse DCT) to +-1 level at any sampling, restart interval, quantisation table and odd size, and tiny images
  (every pixel its own cell, 33x17) follow Pillow: flat and gradients exactly, noise with mean 0.09, text with mean 2.1 (max 22; chroma
  upsampling and clipping) where cycle 1 lost all detail (errors of 223 levels) below about 512x288.
  Checker note (not in kit frames): 1-px lines and 1-bit dither patterns on saturated content reach 6-7 levels per cell against
  Pillow for the same clipping reason.
  **Known limit (L4).** The AC model is linear and does not clip: an adversarial 1-px black/white checkerboard pair
  (brightness +12, 1600x1000) has a frame difference that is off by 0.0062 (cycle 1: 0.0065) and can flip the 0.02 class of that one
  pair (natural-content pairs: worst 0.0032 over 800 pairs, cycle 1: 0.0031). The AC terms do not reduce it, because the error is
  Pillow's clipping of every pixel (0 and 255 saturate, the extra brightness is partly clipped away), not a missing frequency.
  `test_the_adversarial_one_pixel_checker_pair_is_a_known_limit` pins a bound of 0.005 for the local variant of that pair (measured 0.004).
- **Cost** (one core of this 4-vCPU VM, Python 3.12, `scripts/bench_jpeg_thumb.py --frames <smoke-frame dirs> tests/data`,
  warmed up, 21 runs per frame, over the 24 real `*-final.jpg` frames of three smoke runs and over synthetic quality-85
  frames; median / p95 / max ms per decode; cycle 1 in brackets):

  | frame class | median | p95 | max |
  |---|---|---|---|
  | real frames, all (24 frames: 6 KB - 455 KB) | 13.4 (10.4) | 90 (60) | 107 (65) |
  | real, <= 200 KB (18 frames) | 12.3 (9.9) | 17.6 (13.6) | 23.1 (14.1) |
  | real, > 200 KB (blarglike, 455 KB, 1600x1000) | 82 (60) | 100 (61) | 107 (65) |
  | synthetic 1600x1000, without noise (flat, gradient, text) | 22.4 (14.8) | 38.8 (28.0) | 44.3 (28.7) |
  | synthetic 1600x900, without noise | 18.4 (13.5) | 34.7 (26.8) | 41.3 (27.1) |
  | synthetic 640x640, without noise | 8.2 (4.5) | 22.4 (15.5) | 29.2 (15.7) |
  | synthetic 1600x1000, with white-noise frame (1.2 MB) | 34.2 (21.4) | 210 (170) | 222 (174) |
  | synthetic 1600x900, with white-noise frame (1.1 MB) | 29.6 (20.4) | 192 (151) | 195 (152) |
  | synthetic 640x640, with white-noise frame (300 KB) | 18.3 (10.0) | 64.5 (42.9) | 65.7 (43.0) |

  **Not every kit frame is under 20 ms.** The 20 ms goal holds for the median (13 ms) and for 18 of the 24 real frames
  (menus and flat colours 3-8 ms, the 35-65 KB game frames 8-17 ms), but not for the six 450 KB blarglike frames (78-92 ms; 60 ms
  in cycle 1), not for the 131 KB asteroid_capitalist frame of the first smoke run (30 ms; 22 ms in cycle 1) and not for noise
  (up to 220 ms). The AC model costs +29 % at the median of the real frames (10.4 -> 13.4 ms), +37 % on blarglike, +50 % on 1600-class synthetic frames
  and +80 % on 640x640 ones (36 % of their blocks are cut and a 640x640 frame has few bytes per block); the cost is still the Huffman
  pass, linear in the encoded size (about 5.5 MB/s). Per tick (`Agent.step` without
  Pillow, distinct bytes every tick, decode + agent logic, median / p95 ms; cycle 1 median in brackets): asteroid_capitalist
  (65 KB average) 14.3 / 46 (11.9), cavebots (61 KB) 15.3 / 29 (12.8), off_line (28 KB) 4.9 / 15 (4.0), blarglike (464 KB)
  **81 / 92** (65): that is 2 % (off_line) to 40 % (blarglike) of the 200 ms decision grid; a CPU 2-3x slower than this VM would put blarglike-class
  frames at 160-250 ms, i.e. at or over one tick (`step()` may take up to 90 s, long steps make the loop fall behind). The
  first decode in a process also builds the Huffman tables (a few ms once; the second AC table is only built for frames that have cut blocks). A cheaper variant
  does not exist: the Huffman symbols of every block (also chroma) must be parsed to find the next block and the luma DC
  prediction chains through all blocks, so there is no early exit, no skipping and no sub-sampling of the frame; only the
  whole-scan work can be made faster by lower-level means (not stdlib Python). Dropping the AC model (cycle 1) is the only
  way back to 60 ms, at the price of the 640-class divergence from Pillow described above.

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
somebody else produced; it does not show that any input launches or plays a game. `--no-pillow` blocks the PIL import (the
frames then go through the pure-stdlib decoder, which is the likely Kaggle path, and the summary should match the Pillow run:
first step leaving START_MENU within about two steps). `--no-pure-jpeg` additionally
switches that decoder off, so every frame is undecodable and `first_step_leaving_start_menu = null` is expected.
`first_step_leaving_start_menu = null` is expected only for undecodable frames (progressive/corrupt JPEG, `--no-pure-jpeg`) or
a menu that never changes.

### Honest limitations

- Every perception constant is either a generic physical floor (jitter, minimum change that is visible on a 32x18 grid) or a
  documented timing constant (settle window, confirm ticks, cooldown); the criteria themselves are relative to the game's own
  noise. The numbers in the tests (change 0.02-0.07, noise 0-0.01) are sanity examples, not fitted values.
- Without Pillow the kit's baseline JPEG frames are decoded by `agent/jpeg_thumb.py` (luma DC plus the AC terms of the blocks a cell edge
  cuts; 3-30 ms typical, about 80 ms for a 450 KB full-detail frame on this VM, see below), so the menu can be left. Frames that cannot be decoded (progressive or
  corrupt JPEG, PNG without Pillow) never leave the menu (by policy). The loop-7 evidence is open loop: stills, real final
  frames and synthetic sequences, no live run with the pure decoder yet.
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
  later bursts, the audit ends them only when its quiet ticks show at least three bursts). A slow fade below `BUSY_FLOOR` (0.02 mean difference per tick) is not seen as a
  transition.
- Partial-screen carousels (cycle 5), 600 ticks, block 10-80 % of the screen swapping to a new image every P = 6-20 ticks, 5
  seeds each (the same with a carousel of 8 repeating images): never verified at the end (0 of 210 in both modes; cycle 4:
  116 and 82 of 210), blocks of 40 % or more: 0 or 60 non-menu ticks; blocks of 10-30 %: up to 416 non-menu ticks per 600
  (new images; 398 with the cycle-5 audit; 8 repeating images 416, was 484 before the audit chain below, 440 with the cycle-5 audit) because each false launch is
  audited for up to 20 s before it is withdrawn; they are verified for some seconds in between (in 2-5 of 5 seeds in most cells). A block of 10-30 % that swaps
  every 10 ticks is not taken for a launch at all (0 ticks, 15 seeds). **Not covered (measured, 5 seeds,
  600 ticks, new images):** swap periods of 28-35 ticks with a 10-30 % block end verified in the cells share 0.1: P=35
  5 of 5; share 0.2: P=35 1 of 5; share 0.3: P=28 1 of 5 (cycle 5: 0.1 P=28, 30, 35 5 of 5; 0.2 P=28 2, P=35 1; 0.3 P=28
  5; P=22, 25, 40 and the other cells 0 of 5) - the audit's quiet ticks show fewer than three bursts, so it has no conclusive
  evidence and keeps the launch; share 0.3 with a
  swap every 4 ticks ends verified in 1 of 5 seeds (565 non-menu ticks in that seed); swaps every 2-3 ticks never leave the
  menu at all (0 ticks). A block that swaps on more than 40 % of the ticks and ignores input cannot be told from a game that
  moves by itself, and is kept if it ever got verified.
- A slow large blinking block (25-40 % of the screen, flip period 12 or 20 ticks) costs 10 / 18 non-menu ticks per 400 (cycle 4:
  145 / 170); a block above 25 % is a cut now and is not masked.
- Control audit (cycle 6, fixes F5-F8 and F11; the cycle-5 audit counted the agent's own presses as "the screen moves by itself", pressed
  the launch label up to 6 times into a live game and withdrew a genuine game after one failed trial). A verified launch that
  was not proven by a control is audited (`agent/audit.py`, `PlayLoop._audit_*`; constants `AUDIT_*` in `agent/play_loop.py`):
  * *Attribution.* Activity within `AUDIT_ANSWER_TICKS` = 16 ticks (3.2 s) after any input or running program (explore probe,
    SCORE program, stuck attempt, trial press) belongs to that input. Self-motion is judged only on *quiet* ticks, with no input
    or program inside that window. The hold (skip on every tick) starts `AUDIT_HOLD_LEAD_S` = 3.2 s before `AUDIT_TRIAL_S` = 5 s
    after the launch so that the first quiet tick comes at 5 s, is suspended while one of the last `AUDIT_RELIABLE_TICKS` = 3
    ticks was unreliable, and ends (launch kept) at the latest `AUDIT_WINDOW_S` = 20 s after the verification, and is released earlier when a whole-screen change
    (more than `AUDIT_PAGE_CUT_SHARE` = 0.5 of the thumbnail cells) is followed by `AUDIT_PAGE_STATIC_TICKS` = 16 ticks of a
    static page (a death or game-over page: the loop may then return to the menu as it did before the audit; a page that moves
    again is held again); a round in
    progress is dropped at `AUDIT_MAX_S` = 40 s. Longest hold: bounded by about 20 s (`AUDIT_WINDOW_S`; measured 19.6 s on a sparse
    self-moving screen whose bursts come every 8-12 s, 9-12 s in static games; without the window the same screen is held 33.6 s,
    the 40 s cap is the hard limit), none while the frames are unreliable (F8).
  * *Judgeable or kept.* A round starts only when the quiet ticks (>= `AUDIT_SHARE_TICKS` = 30: the screen's own share of active
    ticks is not estimated from fewer) show >= `AUDIT_BURSTS` = 3 separate bursts on at most `AUDIT_CONSTANT_SHARE` = 40 % of
    them. A static screen (no burst in `AUDIT_STATIC_TICKS` = 40 quiet ticks: a turn-based game does nothing until it is
    pressed), too few quiet ticks, or near-constant motion (> `AUDIT_NEAR_CONSTANT_SHARE` = 80 % of the ticks) is not judgeable:
    the launch is kept and nothing is pressed.
  * *Round* (`ControlRound`): a lead press measures the delay d to the first activity (at most `AUDIT_TRIAL_DELAY_TICKS` = 8
    ticks = 1.6 s), then n follow-ups at jittered spacings (`AUDIT_SPACING_JITTER`, at least 3 ticks apart) are judged: answered
    when the screen is active at d +-1. q is the chance that such a 3-tick window is active with no press: the larger of the
    independent-ticks estimate and the measured share of active 3-tick windows among the last `AUDIT_QUIET_LOG` = 200 quiet
    ticks (periodic activity fills more windows). n = `AUDIT_FOLLOWUPS` = 4 if q <= `AUDIT_BUSY_NULL` = 0.25, otherwise the
    smallest n >= 6 with n (1 - q) >= `PASS_MARGIN` + 1 (the bar leaves room for one unanswered press), at most
    `AUDIT_FOLLOWUPS_MAX` = 10. With E = n q and H answered presses: PASS at H >= 3 (4 when busy) and H - E >= 2
    (`PASS_MARGIN`), FAIL at H - E <= 1 (`FAIL_MARGIN`, a zero answer on a quiet screen; early as soon as no later press could
    lift H above that), VOID in between (1-2 answers above chance: the launch is kept). VOID also: the pass bar is above n
    (q too high for any n <= 10 to prove anything: nothing is pressed), a frozen screen (fewer than 2 expected self-events), an
    unreliable tick, or a missing tool. A pass proves the launch.
  * *Footprint* (F11). On quiet ticks the loop also records which thumbnail cells changed (by more than the scene tracker's
    `CELL_FLOOR` = 0.04 of the level range): the cells the screen moves on by itself. When q is above `AUDIT_BUSY_NULL` and
    those cells are known, the round is judged on *fresh* activity only, a tick that changes a cell outside that set: the lead's
    delay and every answer are measured on it, and q is the share of 3-tick windows among the last `AUDIT_NOVEL_TICKS` = 20
    quiet ticks that brought a cell not seen before (larger of the independent and the windowed estimate). A cursor, a ticker
    or a logo block that animates by itself ends up in the set and answers nothing, so the round fails instead of being "too
    busy to judge"; the player's cells are not in the set. A footprint round that cannot pass (new cells keep appearing, a
    sprite that has not covered its path yet) falls back to the activity round; if that cannot pass either the launch is kept.
    A frozen screen is still told by plain activity. The cells are carried across a menu return with the rest of the evidence.
    A tick that changes more than `AUDIT_SELF_CELL_SHARE` = 0.25 of the cells is a scene cut (a death, a level change), not a
    cell the screen moves on by itself: it never joins the set (F21; a game that died every 6-10 s had its set grow from 36 to
    515 of 576 cells and was withdrawn on replay in 7 of 24 runs, 0 of 24 now and at 8ab680d).
  * *Withdrawal* needs `AUDIT_FAILED_ROUNDS` = 2 failed rounds that are independent measurements: each has its own lead press and
    delay, uses the next label (at most `AUDIT_MAX_LABELS` = 3: the controls that answered inside the game first, then parsed
    controls and generic probes, so keys and directions vary) and the second starts `AUDIT_FRESH_QUIET_TICKS` = 3 ticks after
    the first ended with no input. The screen must still be judgeable at the second failure. A menu return interrupts an audit:
    the evidence (quiet statistics, failed rounds, presses) is carried to the replay of the launch and to a new verification of
    the same page within `AUDIT_MAX_S` (which starts its own clock; the cycle-1 audit carried it only to the replay).
    *Audit chain* (F14): a fresh verification that inherits that evidence keeps the launch whose audit was interrupted in its
    chain; when the audit withdraws, every launch of the chain is condemned (its label becomes bad and is no longer the menu
    exit that is replayed). Without it, a menu that ignores input was withdrawn and then "verified" again by the replay of the
    earlier launch, which a replay trusts without an audit. A hover menu (3x3 highlight jumping among 6 slots every 12-25 ticks,
    ignoring input, 150 runs): verified at the end in 12 (8ab680d), 18 (cycle 3 audit), 4 (this audit); 180 other seeds: 10, 24, 9
    (a paired comparison with 8ab680d: 6 only now, 7 only then).
  * *Presses.* The audit never presses Enter/Return/NumpadEnter/Escape or a click at the launch position into a verified game
    (`AUDIT_FORBIDDEN_KEYS`); an empty label set means no trial and no withdrawal. At most `AUDIT_MAX_PRESSES` = 32 audit
    presses per verified launch (carried across interruptions): a quiet-screen round is 1 + 4 presses, a busy one up to 11.
  * *Measured* (synthetic, `tests/test_audit_attribution.py` and the cycle-6 checker's grids `/tmp/chk9/dgrid*.py`, `dgridb.py`
    (236 scenarios x 3 seeds), `f4c.py`, `f4b.py`, 750 or 600 ticks, realistic `program_left_s`): static games with walls,
    latency 1-20 ticks, pauses of 4-10 s starting 2-6 s after the launch and a game whose only answered key is not the launch
    key stay verified, with 0 audit presses of Enter/Escape/launch click in every cell (708 runs). Responsive games that also
    move by themselves (a 5x3 sprite jumping every 3-30 ticks, a corner clock flipping every 2-25 ticks, latency 1-8, with and
    without walls and pauses starting 2-5 s after the launch) are kept in all cells: of the 77 + 72 cells of `dgrid`/`dgrid2`
    the number with a withdrawal falls from 59 + 45 (cycle 5) to 16 + 13 (first cycle-6 audit) to 4 + 3 (second and this
    audit), all of them at latency 10 with a moving screen; of the 236 cells of `dgridb` the cells with a withdrawal or a lost
    game are 153 (cycle 5), 89, 17 and 23 (this audit; 8 of them are the pre-existing non-audit rows of limit list item (8)).
    F4 grid (600 ticks, 5 seeds, 7 shares x P = 6-20): 0 of 210 verified at the end in both modes; max non-menu ticks 416 (new
    images; cycle 5: 398) and 416 (8 repeating images; cycle 3: 484 in one cell, share 0.1, P = 15, whose period of 120 ticks
    interrupted every audit; cycle 5: 440). Own menus that never launch (`f4c`: block of 10/20/30 % swapping every 6-20 ticks,
    optionally a 1-row ticker scrolling every 2 or 4 ticks and a 2x2 cursor blinking every 3 ticks; 450 runs): verified at the
    end in 29 (logo only 0 of 75, logo + ticker 1 of 150, logo + cursor 3 of 75, logo + ticker + cursor 25 of 150), against 32
    at cycle 5, 16 for the first cycle-6 audit and 113 for the second (logo + cursor 48 of 75 with a mean of 404 of 600 ticks
    played, because every press window showed the cursor's activity and the "cannot pass" round kept the launch).
    `f4b` (175 runs): 10 verified at the end (cycle 5: 11, first audit 10, second 16). One audit takes 40-100 ticks
    (56 for static and clock screens, 100 at the window).
  * *Remaining limits (measured).* (1) A moving screen with an answer latency above 8 ticks is still withdrawn in part of the
    cells: latency 10 with a corner clock (flipping every 2, 3, 5 or 10 ticks: 1 seed of 3), latency 10 with a sprite jumping
    every 20 ticks (3 of 3), latency 12 and 20 with a clock (5 or 10: 1 of 3) and latency 12-20 with a sprite jumping every 12
    ticks (3 of 3 at 12, 15, 20) or every 20 ticks at 12 (3 of 3). Cycle 5 kept some of these, so they are a regression for
    latency above 8. A static game at any latency is not affected. (2) A pause that ignores input for 7-10 s starting 6-8 s
    after the launch in a game that also moves by itself is withdrawn in part of the cells: clock 5 (10 s at +6 s, 7 s and 10 s at
    +8 s: 1 of 3), sprite jumping every 7 or 12 ticks (10 s at +8 s: 3 of 3). The second audit kept all of these except the
    sprite jumping every 12 ticks (it could not tell any such screen from a menu and kept the launch, which is what let
    self-animating menus through, F11); the footprint rounds can, and both rounds fall into the pause. Pauses starting 2-5 s
    after the launch (4-10 s) and pauses of up to 7 s starting 6 s after it are kept. This is an accepted trade-off: a late pause is the same evidence
    as a menu that ignores input, and the audit prefers to drop a launch that cannot answer.
    (3) A game whose keys only move the self-moving thing along its own path (a sprite sweeping a row that a key shifts along
    that row; the answer lies on cells the screen also moves on by itself) cannot be told from such a menu by the cells either:
    a sweeper jumping every 4 ticks (latency 1 and 4) or every 6 ticks (latency 4) is withdrawn after two failed rounds in all 9
    runs of those three cells, while 15 runs (jumping every 3, 12, and every 6 at latency 1) are kept (the second audit kept all
    24). In the checker's 30-run grid 12 runs end unverified (the cycle-2 audit 6, 8ab680d 5) and 14 withdraw at least once. This is
    an accepted trade-off: a game whose only key effect moves its own self-moving sprite along its own path looks like a menu
    that ignores input; a player with cells of its own on the row band that the sprite sweeps is kept in 24 of 24 runs. (4) A static game idles 9-12 s, a sparse self-moving screen up to about 20 s (`AUDIT_WINDOW_S`; 40 s hard cap), a game active on
    40-80 % of the ticks about 5 s. (4b) False-menu play time: some menus that tick and show a progress bar are played longer than at
    8ab680d (ticker + progress bar 368 vs 140 non-menu ticks of 600; credits with P = 16 mean 411 vs 138), because each false launch
    is audited before it is withdrawn; the number of such menus verified at the end is not higher (190 runs, 9 menu types: 28 at
    8ab680d, 30 with the cycle-3 audit, 25 now).
    (4c) Relaunch after an early death (`Episode` of `tests/test_replay_relaunch.py`, 700 cells: shift 0.03-0.2 x latency 1-6 x game
    length 3-200 ticks x menu look-alike or static game-over page): with the cycle-3 and cycle-4 audit a game that died 1.6-4 s after
    the launch onto a static page was relaunched 13-26 ticks (2.6-5.2 s) later than at 8ab680d (150 cells, mean 86 vs 68 ticks); the
    hold is now released when the page stays static for 16 ticks after the whole-screen change, and the same cells take a mean of
    57 ticks (max 64, 8ab680d max 78). One case is still slower than 8ab680d: a game that dies within 1 s of the press at latency 3,
    before its launch was even verified, is relaunched after 101 instead of 59 ticks (5 of 700 cells), because the audit starts on a
    page that is already static and has seen no whole-screen change. Menu look-alike returns, deaths at 0.6-1.4 s or after 5 s are
    identical. A toy game that dies every 3 s runs 4.2 % fewer lives in 1600 ticks than at 8ab680d (6105 vs 6371 over 180 runs); the
    old tree stops noticing the returns after the third life and presses the launch key on a screen that alternates. The hold is also released after a level change that is followed by 16 still ticks in a sparse self-moving game.
    KNOWN OPEN DEFECTS (found by the last checker, not fixed: the 5-cycle limit was reached; measured by the checker):
    F22: a game-over page that animates (sprite, blinking text, ticker, spinner) keeps the audit input hold on, because any movement
    resets the page-static counter: relaunch is 4-8.6 s slower than at 8ab680d in 105 of 350 sprite cells (3-5 s in the blink,
    ticker and spinner cells sampled); in another 80 cells 8ab680d never relaunched and this tree does. Same as the cycle-4 tree.
    F23: a menu where a key press advances a whole-screen slide and that also auto-advances every 24-25 ticks can end falsely
    verified (52 of 384 runs; only period 25 of the 15-period sweep, 8 of 360 runs; 8ab680d: 0) because the hold is released
    after a whole-screen change followed by 16 still ticks. Candidate fix (checker): release the hold only for the first
    whole-screen change of an audit (cuts F23 to 6 of 384; not run through the full suite).
    (5) Screens that move on more than 40 % of their quiet ticks (`AUDIT_CONSTANT_SHARE`; a cursor blinking every 3 ticks plus a
    logo swapping every 8 ticks or a ticker moving every 4 is about 45-55 %), or whose motion does not repeat in 30 quiet
    ticks, are kept and never pressed: logo + ticker + cursor stays verified in 25 of 150 runs (cycle 5: 21 of 150), logo + cursor
    with blocks of 10 and 20 % that swap every 8 ticks in 3 of 75 (cycle 5: 3); carousels with a swap
    period above about 20 ticks or with fewer than three quiet bursts are not judgeable (P = 35, 10 % block: 5 of 5; 20 % block:
    1 of 5; P = 28, 30 % block: 1 of 5; 7 of 210 runs, cycle 5: 23). (6) A false pass is a chance event of a few percent per
    round (a click-only carousel whose only control is the launch click is never audited and stays verified in 5, 4 and 1 of 5
    seeds for blocks of 10, 20 and 30 %, as in cycle 5). (7) A genuine game in which a quarter or more of the presses of a round
    are absorbed (walls, cooldown) and that moves on more than a quarter of its windows can still fail both rounds (estimated 3 %
    for a 70 % answer rate); the labels and directions vary to make that rare. A lead response that coincides with self-motion
    mis-measures d and makes that round fail. (8) Rows of the grids that are not audit effects and are unchanged since cycle 5:
    a game answering only ArrowLeft at latency 1-10, and click-only games at latency 1 and 4 (with or without a clock), end in the
    start menu without a withdrawal.
- The audit trusts the tracker's `active` flag to say that a press was answered: a game that answers only to a key that is not
  in its parsed controls and not in the generic probe list is never proven, and is withdrawn only after two failed rounds on
  a screen that also moves by itself in separate events on at most 40 % of the quiet ticks; one that moves by itself on more
  than 40 % of the quiet ticks keeps the launch.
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
- Under the no-Pillow policy, byte-differing frames that cannot be decoded (the fake byte strings of the tests, progressive or
  truncated JPEG) never leave the menu; tests that need a menu exit inject a numeric `difference_fn` (or a decoder) into
  `PlayLoop`, or use baseline JPEG bytes.

## Next steps (not done)

- Adapter to the official kit is done (official `Action`, `ToolSpec` list handling, step log via `GGA_STEP_LOG`). Remaining gaps:
  the real 4-game smoke script (`scripts/smoke_4games.sh`, needs the kit and xvfb), the goal-card extraction,
  player locating (heuristics first, VLM later), and a SCORE reward/stop policy beyond the minimal generic one.
- Pillow availability: the kit's wheels do not include Pillow and it is not guaranteed on the Kaggle image. Frame differencing
  (`agent/perception.py`) uses Pillow when present and otherwise the pure-stdlib JPEG decoder (loop 7); only frames neither can
  decode are compared as bytes (flagged unreliable, never leaves the menu). A live check of the pure decoder on the real kit
  is still open.
- START_MENU launch/replay is done with tolerant frame differencing and a sustained 2-tick menu exit, so animated menus are not mistaken for game start. Explore probing and stuck recovery are done (`agent/explore.py`).
- Real 4-game smoke, then Kaggle packaging, both infra black box.

## Models and secrets

The tutorial runs Claude Code against StepFun `step-3.7-flash` through `~/.claude/settings.json`.
**This project does not configure that and stores no API keys.** In the Cursor Project the builder and checker run as Cursor
workers; model choice is a separate decision and is not encoded in this repo (`model: sonnet` in the agent files is only the
Claude Code alias from the tutorial). Never commit Kaggle tokens (`~/.kaggle/access_token`) or model API keys;
`.gitignore` blocks the common names.
