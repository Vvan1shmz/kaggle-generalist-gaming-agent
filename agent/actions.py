"""Stage 4 (choose action): the 11 official tools plus sequence/skip discipline and schema safety."""

from __future__ import annotations

from typing import Any, Mapping

from .protocol_adapter import normalize_tools

MOUSE_TOOLS = ("click", "move", "drag", "scroll")
KEYBOARD_TOOLS = ("press_key", "hold_keys", "key_down", "key_up")
PACING_TOOLS = ("wait", "sequence", "skip")
ALL_TOOLS = MOUSE_TOOLS + KEYBOARD_TOOLS + PACING_TOOLS

PROGRAM_COMMIT_THRESHOLD_S = 0.25

# The flat dict is the internal action form ({"tool": "press_key", "key": "Space"}); it is converted once, at the
# boundary, into the official gga Action(tool, params, meta) by agent/protocol_adapter.py (see submission/agent.py).
Action = dict[str, Any]

SKIP: Action = {"tool": "skip"}


def should_skip(program_left_s: float, emergency: bool) -> bool:
    """Default to skip while a sequence is still running; only an emergency interrupts it.

    Emergencies are: death/results screen, scene change, imminent lethal danger.
    """
    return program_left_s > PROGRAM_COMMIT_THRESHOLD_S and not emergency


def _clamp(value: Any, low: int, high: int) -> int:
    return max(low, min(high, int(round(float(value)))))


def clamp_to_viewport(action: Action, width: int, height: int) -> Action:
    """Clamp any x/y (and x2/y2) coordinates into [0, width-1] x [0, height-1]."""
    out = dict(action)
    for key, limit in (("x", width), ("y", height), ("x2", width), ("y2", height)):
        if key in out:
            out[key] = _clamp(out[key], 0, limit - 1)
    if isinstance(out.get("steps"), list):
        out["steps"] = [
            clamp_to_viewport(step, width, height) if isinstance(step, dict) else step
            for step in out["steps"]
        ]
    return out


def validate_action(action: Any, tools: Any, width: int, height: int) -> Action:
    """Return a safe action: unknown tool, bad shape, or tool missing from the live schema all fall back to skip.

    `tools` is the live tool list: None (no restriction), a mapping name -> schema, or a list of ToolSpec-like objects.
    """
    try:
        if tools is not None and not isinstance(tools, Mapping):
            tools = normalize_tools(tools)
        if not isinstance(action, dict):
            return dict(SKIP)
        tool = action.get("tool")
        if tool not in ALL_TOOLS:
            return dict(SKIP)
        if tools is not None and tool not in tools:
            return dict(SKIP)
        return clamp_to_viewport(action, width, height)
    except Exception:
        return dict(SKIP)


def make_sequence(steps: list[Action], max_steps: int = 200) -> Action:
    """Bundle a 0.5-1.5 s combo into one timed sequence (the official cap is 200 steps)."""
    return {"tool": "sequence", "steps": list(steps)[:max_steps]}
