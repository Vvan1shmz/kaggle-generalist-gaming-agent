#!/usr/bin/env python3
"""Open-loop replay of recorded frames through `submission.agent.Agent`.

    python3 scripts/replay_frames.py DIR [DIR ...] [--width W --height H] [--controls TEXT] [--description TEXT]
                                         [--no-pillow] [--no-pure-jpeg] [--step-s 0.2]
    python3 scripts/replay_frames.py --self-test

Each DIR holds JPEG (or PNG) frames, sorted by name (one frame per 200 ms decision tick). The frames are fed to a fresh
`Agent` as spec-shaped observations (`elapsed_s = i * 0.2`, `last_action` = the previous reply with `ok = True`,
`program_left_s` simulated from the durations of the programs the agent emitted) together with the 11 documented tools.
One JSON summary per directory is printed (one line each).

THIS IS OPEN-LOOP. The recorded frames do not depend on what the agent does, so the replay cannot see the effect of its own
inputs: it only validates DETECTION (does the menu exit / scene change get recognised, how often does the agent skip, how
much of the time are inputs running, is START_MENU re-entered) on frames somebody else produced. It says nothing about
whether the inputs launch or play the game. Frames from a run where the game did launch contain the launch effect at the
tick the original agent's input landed, which is not necessarily where this agent's first attempt lands.

The viewport is read from the first frame when Pillow is installed, otherwise from `--width/--height` (default 1600x900).
`--no-pillow` blocks the PIL import before the agent is built: the agent then decodes the JPEG frames with its pure-stdlib
decoder (agent/jpeg_thumb.py), which is the likely Kaggle path, and the summary should match the Pillow run (first step
leaving START_MENU within about two steps). `--no-pure-jpeg` additionally switches that decoder off: the frames are then
undecodable, the difference is byte equality, which the agent flags unreliable and never uses to leave the menu (expected
summary: `first_step_leaving_start_menu = null`). `first_step_leaving_start_menu = null` is therefore expected only for
frames the agent cannot decode (progressive/corrupt JPEG, or `--no-pillow --no-pure-jpeg`) or for a menu that never changes.

Imports only `agent` and `submission` (plus optional Pillow); the summary function is pure and unit-tested.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TICK_S = 0.2
FPS = 20
DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900
FRAME_SUFFIXES = (".jpg", ".jpeg", ".png")
MENU_MODE = "start_menu"
# Documented assumption: a click or a key tap with no explicit duration keeps the program busy for this long.
TAP_S = 0.1


@dataclass
class StepRecord:
    """What the agent answered at one tick: the flat view of the official Action."""

    tool: str
    params: dict[str, Any] = field(default_factory=dict)
    mode: str = ""
    legal: bool = True


@dataclass
class Observation:
    image: bytes
    elapsed_s: float
    info: dict[str, Any]
    program_left_s: float = 0.0
    last_action: dict[str, Any] = field(default_factory=dict)
    frames: list = field(default_factory=list)
    held: dict = field(default_factory=dict)
    frame: Any = None
    program: list = field(default_factory=list)
    history: list = field(default_factory=list)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


# --- pure summary ---------------------------------------------------------------------------------------------------


def action_seconds(tool: str, params: Mapping[str, Any]) -> float:
    """How long the kit keeps the program busy after this action (documented estimate; instantaneous tools are 0)."""
    try:
        if tool == "sequence":
            total = 0.0
            for step in params.get("steps", []):
                if "duration_ms" in step:
                    total += float(step["duration_ms"]) / 1000.0
                elif "duration_frames" in step:
                    total += float(step["duration_frames"]) / FPS
            return total
        if tool in ("hold_keys", "wait"):
            return float(params.get("duration_ms", 0)) / 1000.0
        if tool == "press_key":
            return float(params.get("hold_ms", TAP_S * 1000)) / 1000.0
        if tool == "click":
            return TAP_S
        if tool == "drag":
            return float(params.get("hold_ms", 0)) / 1000.0 + TAP_S
    except (TypeError, ValueError, AttributeError):
        return 0.0
    return 0.0


def summarize(steps: Iterable[StepRecord], tick_s: float = TICK_S) -> dict[str, Any]:
    """One JSON-able summary of a replay (see the module docstring for what an open-loop replay can and cannot say)."""
    steps = list(steps)
    n = len(steps)
    modes = Counter(s.mode for s in steps)
    tools = Counter(s.tool for s in steps)
    skips = tools.get("skip", 0)

    first_leave = None
    seen_menu = False
    reentered = False
    for i, step in enumerate(steps):
        if step.mode == MENU_MODE:
            if first_leave is not None:
                reentered = True
            seen_menu = True
        elif seen_menu and first_leave is None:
            first_leave = i

    attempts = [s for s in steps if s.mode == MENU_MODE and s.tool != "skip"]
    clicks = sum(1 for s in attempts if s.tool == "click")

    busy_until = 0.0
    covered = 0.0
    input_seconds = 0.0
    for i, step in enumerate(steps):
        t = i * tick_s
        if step.tool != "skip":
            seconds = action_seconds(step.tool, step.params)
            input_seconds += seconds
            busy_until = max(busy_until, t + seconds) if seconds > 0 else busy_until
        covered += max(0.0, min(tick_s, busy_until - t))
    total_s = n * tick_s

    return {
        "steps": n,
        "first_step_leaving_start_menu": first_leave,
        "mode_histogram": dict(sorted(modes.items())),
        "skip_count": skips,
        "skip_ratio": round(skips / n, 4) if n else 0.0,
        "input_coverage": round(covered / total_s, 4) if total_s else 0.0,
        "input_seconds": round(input_seconds, 3),
        "actions_per_tool": dict(sorted(tools.items())),
        "launch_attempts": len(attempts),
        "launch_clicks": clicks,
        "start_menu_reentered": reentered,
        "illegal_actions": sum(1 for s in steps if not s.legal),
    }


# --- replay ---------------------------------------------------------------------------------------------------------


def build_info(width: int, height: int, controls: str = "", description: str = "") -> dict[str, Any]:
    return {
        "description": description,
        "controls": controls,
        "remaining_s": 600.0,
        "width": width,
        "height": height,
        "fps": FPS,
        "grid_frames": 4,
        "watchdog_frames": 200,
        "max_keys": 8,
        "max_steps": 200,
    }


def build_tools(width: int, height: int) -> list[ToolSpec]:
    from agent.protocol_adapter import official_tool_schemas

    return [ToolSpec(name, f"{name} (documented schema)", schema) for name, schema in official_tool_schemas(width, height).items()]


def replay(
    frames: Iterable[bytes],
    agent: Any,
    width: int,
    height: int,
    controls: str = "",
    description: str = "",
    tick_s: float = TICK_S,
) -> list[StepRecord]:
    """Feed `frames` open-loop to `agent`; returns one StepRecord per frame. Never raises on an agent failure."""
    tools = build_tools(width, height)
    info = build_info(width, height, controls, description)
    records: list[StepRecord] = []
    last_action: dict[str, Any] = {}
    program_left = 0.0
    for i, image in enumerate(frames):
        obs = Observation(
            image=image,
            elapsed_s=round(i * tick_s, 3),
            info=dict(info),
            program_left_s=round(program_left, 3),
            last_action=dict(last_action),
        )
        action = agent.step(obs, tools)
        meta = getattr(action, "meta", None) or {}
        record = StepRecord(
            tool=str(getattr(action, "tool", "skip")),
            params=dict(getattr(action, "params", None) or {}),
            mode=str(meta.get("mode", "")),
            legal=bool(meta.get("legal", True)),
        )
        records.append(record)
        last_action = {"tool": record.tool, "ok": True}
        if record.tool != "skip":
            seconds = action_seconds(record.tool, record.params)
            if seconds > 0:
                program_left = seconds
        program_left = max(0.0, program_left - tick_s)
    return records


def list_frames(directory: Path) -> list[Path]:
    return sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in FRAME_SUFFIXES)


def viewport_of(first_frame: bytes, width: int, height: int) -> tuple[int, int, str]:
    """(width, height, source): the first frame's size when Pillow can read it, else the given defaults."""
    try:
        import io

        from PIL import Image  # type: ignore

        with Image.open(io.BytesIO(first_frame)) as image:
            w, h = image.size
        if w > 0 and h > 0:
            return w, h, "frame"
    except Exception:
        pass
    return width, height, "arguments"


def run_directory(
    directory: Path,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    controls: str = "",
    description: str = "",
    agent_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    paths = list_frames(directory)
    frames = [p.read_bytes() for p in paths]
    result: dict[str, Any] = {"directory": str(directory)}
    if not frames:
        result.update(summarize([]))
        result["error"] = "no frames"
        return result
    w, h, source = viewport_of(frames[0], width, height)
    if agent_factory is None:
        from submission.agent import Agent

        agent_factory = lambda: Agent(step_log_path="")  # noqa: E731
    records = replay(frames, agent_factory(), w, h, controls, description)
    result["viewport"] = {"width": w, "height": h, "source": source}
    result.update(summarize(records))
    return result


# --- self test ------------------------------------------------------------------------------------------------------


def write_synthetic_frames(directory: Path, menu_frames: int = 15, game_frames: int = 45) -> None:
    """A quiet menu, then a different, living scene. Needs Pillow (JPEG encoding)."""
    import random

    from PIL import Image, ImageDraw  # type: ignore

    rng = random.Random(5)
    width, height = 320, 180
    directory.mkdir(parents=True, exist_ok=True)
    for i in range(menu_frames + game_frames):
        if i < menu_frames:
            image = Image.new("RGB", (width, height), (30, 30, 40))
            draw = ImageDraw.Draw(image)
            draw.rectangle((110, 70, 210, 110), fill=(200, 200, 60))
        else:
            image = Image.new("RGB", (width, height), (60, 120, 70))
            draw = ImageDraw.Draw(image)
            for k in range(0, width, 40):
                draw.rectangle((k, 140, k + 20, height), fill=(90, 60, 40))
            x = 10 + 9 * (i - menu_frames) % (width - 40)
            draw.rectangle((x, 60 + rng.randint(-3, 3), x + 24, 90), fill=(240, 240, 240))
        image.save(directory / f"frame_{i:04d}.jpg", quality=90)


def self_test_run(frames_dir: Path, problems: list[str], *flags: str) -> dict[str, Any] | None:
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(frames_dir), *flags, "--controls", "Press Space to start"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    print(proc.stdout.strip())
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        problems.append(" ".join(flags) + " run produced no summary: " + proc.stderr.strip()[-200:])
        return None


def self_test() -> int:
    try:
        import PIL  # noqa: F401
    except Exception:
        print(json.dumps({"self_test": "skipped: Pillow is not installed (the synthetic JPEG frames need it)"}))
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        frames_dir = Path(tmp) / "synthetic"
        write_synthetic_frames(frames_dir)
        summary = run_directory(frames_dir, controls="Press Space to start")
        print(json.dumps(summary))
        problems = []
        first = summary["first_step_leaving_start_menu"]
        if first is None:
            problems.append("with Pillow the synthetic scene change was not detected")
        elif not 10 <= first <= 25:
            problems.append(f"menu left at step {first}, expected around the scene change at step 15")
        if summary["illegal_actions"]:
            problems.append("illegal actions")
        blind = self_test_run(frames_dir, problems, "--no-pillow")
        if blind is not None:
            first_blind = blind["first_step_leaving_start_menu"]
            if first_blind is None:
                problems.append("without Pillow the pure JPEG decoder did not detect the synthetic scene change")
            elif first is not None and abs(first_blind - first) > 2:
                problems.append(f"without Pillow the menu was left at step {first_blind}, with Pillow at {first}")
        undecodable = self_test_run(frames_dir, problems, "--no-pillow", "--no-pure-jpeg")
        if undecodable is not None and undecodable["first_step_leaving_start_menu"] is not None:
            problems.append("undecodable frames (no Pillow, no pure decoder) must not leave the menu on byte differences")
        for problem in problems:
            print("SELF-TEST FAILED: " + problem, file=sys.stderr)
        if not problems:
            print(json.dumps({"self_test": "ok"}))
        return 1 if problems else 0


# --- command line ---------------------------------------------------------------------------------------------------


def block_pillow() -> None:
    """Make `import PIL` fail for everything imported afterwards (the agent reads Pillow once, at import)."""
    for name in [m for m in sys.modules if m == "PIL" or m.startswith("PIL.")]:
        del sys.modules[name]
    sys.modules["PIL"] = None  # type: ignore[assignment]


def block_pure_jpeg() -> None:
    """Make the agent's pure-stdlib JPEG decoder report every frame as undecodable."""
    import agent.perception as perception

    perception.decode_jpeg_thumbnail = lambda data: None  # type: ignore[assignment]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Open-loop replay of frame directories through submission.agent.Agent.")
    parser.add_argument("directories", nargs="*", type=Path, help="directories of frames sorted by name")
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    parser.add_argument("--controls", default="", help="info.controls text handed to the agent")
    parser.add_argument("--description", default="", help="info.description text handed to the agent")
    parser.add_argument("--no-pillow", action="store_true", help="block the PIL import (frames go through the pure-stdlib JPEG decoder)")
    parser.add_argument(
        "--no-pure-jpeg",
        action="store_true",
        help="also switch the pure-stdlib JPEG decoder off: frames are undecodable (byte comparison only, never leaves the menu)",
    )
    parser.add_argument("--self-test", action="store_true", help="synthetic frames, needs Pillow")
    args = parser.parse_args(argv)
    if args.no_pillow:
        block_pillow()
    if args.no_pure_jpeg:
        block_pure_jpeg()
    if args.self_test:
        return self_test()
    if not args.directories:
        parser.error("give at least one frame directory (or --self-test)")
    status = 0
    for directory in args.directories:
        if not directory.is_dir():
            print(json.dumps({"directory": str(directory), "error": "not a directory"}))
            status = 1
            continue
        print(json.dumps(run_directory(directory, args.width, args.height, args.controls, args.description)))
    return status


if __name__ == "__main__":
    sys.exit(main())
