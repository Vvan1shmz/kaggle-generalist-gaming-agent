"""Test doubles shaped like the official kit (gga.protocol), written from its documented interface.

`Observation` / `ToolSpec` mirror the kit dataclasses, `make_tools(width, height)` returns the 11 tool specs with the
kit's JSON schemas (pointer maxima are width-1 / height-1), `check_official_action` is the shape contract for what
`Agent.step` must return.
"""

import json
from dataclasses import dataclass, field
from typing import Any

BUTTONS = ["left", "middle", "right"]


@dataclass
class Observation:
    image: bytes
    elapsed_s: float
    info: dict = field(default_factory=dict)
    frames: list = field(default_factory=list)
    held: dict = field(default_factory=dict)
    program_left_s: float = 0.0
    last_action: dict = field(default_factory=dict)
    frame: Any = None
    program: list = field(default_factory=list)
    history: list = field(default_factory=list)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict


def make_info(width=1600, height=1000, remaining_s=600.0, controls="Arrow keys move. Space jumps.",
              description="Dodge the rocks.", **extra):
    info = {
        "description": description,
        "controls": controls,
        "remaining_s": remaining_s,
        "width": width,
        "height": height,
        "fps": 20,
        "grid_frames": 4,
        "watchdog_frames": 200,
        "max_keys": 8,
        "max_steps": 200,
    }
    info.update(extra)
    return info


def make_tools(width=1600, height=1000):
    key = {"type": "string", "maxLength": 32}
    ms = {"type": "integer", "minimum": 1, "maximum": 10000}
    ms0 = {"type": "integer", "minimum": 0, "maximum": 10000}
    wheel = {"type": "integer", "minimum": -3000, "maximum": 3000}
    xy = {
        "x": {"type": "integer", "minimum": 0, "maximum": width - 1},
        "y": {"type": "integer", "minimum": 0, "maximum": height - 1},
    }
    button = {"type": "string", "enum": list(BUTTONS)}
    keys = {"type": "array", "items": key, "maxItems": 8}

    def obj(props, required):
        return {"type": "object", "properties": props, "required": required}

    step = {
        "type": "object",
        "properties": {
            "keys": keys,
            "buttons": {"type": "array", "items": button, "maxItems": 3},
            **xy,
            "duration_ms": ms0,
            "duration_frames": {"type": "integer", "minimum": 0, "maximum": 200},
        },
        "required": [],
        "dependentRequired": {"x": ["y"], "y": ["x"]},
    }
    return [
        ToolSpec("click", "Click at coordinates x, y.", obj({**xy, "button": button}, ["x", "y"])),
        ToolSpec("move", "Move the pointer to x, y.", obj(dict(xy), ["x", "y"])),
        ToolSpec("drag", "Drag from x, y to x2, y2.",
                 obj({**xy, "x2": xy["x"], "y2": xy["y"], "hold_ms": ms, "button": button}, ["x", "y", "x2", "y2"])),
        ToolSpec("scroll", "Turn the wheel at x, y.", obj({**xy, "dx": wheel, "dy": wheel}, ["x", "y", "dy"])),
        ToolSpec("press_key", "Press a key.", obj({"key": key, "hold_ms": ms}, ["key"])),
        ToolSpec("hold_keys", "Hold keys.", obj({"keys": {**keys, "minItems": 1}, "duration_ms": ms},
                                                ["keys", "duration_ms"])),
        ToolSpec("key_down", "Hold a key down.", obj({"key": key}, ["key"])),
        ToolSpec("key_up", "Release a key.", obj({"key": key}, ["key"])),
        ToolSpec("wait", "Wait.", obj({"duration_ms": ms, "release_inputs": {"type": "boolean"}}, ["duration_ms"])),
        ToolSpec("sequence", "Run a timed program.",
                 obj({"steps": {"type": "array", "minItems": 1, "maxItems": 200, "items": step}}, ["steps"])),
        ToolSpec("skip", "Change nothing.", obj({}, [])),
    ]


def make_observation(elapsed, image=b"a", program_left=0.0, last_action=None, width=1600, height=1000,
                     remaining_s=600.0, **info_extra):
    return Observation(
        image=image,
        elapsed_s=elapsed,
        info=make_info(width, height, remaining_s, **info_extra),
        program_left_s=program_left,
        last_action={} if last_action is None else last_action,
    )


def check_official_action(test, action, width=None, height=None):
    """The contract of Agent.step's return value: an Action object (never a dict) with JSON-only params and meta."""
    test.assertNotIsInstance(action, dict)
    for attr in ("tool", "params", "meta"):
        test.assertTrue(hasattr(action, attr), attr)
    test.assertIsInstance(action.tool, str)
    test.assertIsInstance(action.params, dict)
    test.assertIsInstance(action.meta, dict)
    json.dumps({"tool": action.tool, "params": action.params, "meta": action.meta}, allow_nan=False)
    if action.tool == "skip":
        test.assertEqual(action.params, {})
    if action.tool == "click" and width is not None:
        for name, limit in (("x", width), ("y", height)):
            test.assertIs(type(action.params[name]), int)
            test.assertTrue(0 <= action.params[name] <= limit - 1)
