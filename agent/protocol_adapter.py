"""Boundary adapter: internal flat action dicts -> the official kit's (tool, params) wire shape. Pure, no I/O.

Inside `agent/` an action is a flat dict (`{"tool": "press_key", "key": "Space"}`, `{"tool": "click", "x": 3, "y": 4}`,
`{"tool": "skip"}`). The official `gga.protocol.Action(tool, params, meta)` is built exactly once, in submission/agent.py,
from the output of `to_wire`. This module never imports the kit: it only knows its documented limits and JSON schemas.

Everything here is total: no function raises, an action that is unknown, missing from the live tool list or illegal and
not repairable becomes `("skip", {}, False)`.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900

MAX_HOLD_MS = 10_000
MAX_STEPS = 200
MAX_KEYS = 8
MAX_FRAMES = 200
MAX_KEY_LENGTH = 32
MAX_WHEEL = 3000
BUTTONS = ("left", "middle", "right")

TOOL_NAMES = (
    "click", "move", "drag", "scroll", "press_key", "hold_keys", "key_down", "key_up", "wait", "sequence", "skip",
)

# Key names the kit accepts besides one printable ASCII character (copied from the kit's documented NAMED_KEYS).
NAMED_KEYS = frozenset(
    """
    Alt AltGraph AltLeft AltRight ArrowDown ArrowLeft ArrowRight ArrowUp
    AudioVolumeDown AudioVolumeMute AudioVolumeUp Backquote Backslash
    Backspace BracketLeft BracketRight CapsLock Comma ContextMenu Control
    ControlLeft ControlRight Delete Digit0 Digit1 Digit2 Digit3 Digit4
    Digit5 Digit6 Digit7 Digit8 Digit9 End Enter Equal Escape F1 F10 F11 F12
    F2 F3 F4 F5 F6 F7 F8 F9 Home Insert KeyA KeyB KeyC KeyD KeyE KeyF KeyG
    KeyH KeyI KeyJ KeyK KeyL KeyM KeyN KeyO KeyP KeyQ KeyR KeyS KeyT KeyU
    KeyV KeyW KeyX KeyY KeyZ MediaPlayPause MediaTrackNext
    MediaTrackPrevious Meta MetaLeft MetaRight Minus NumLock Numpad0 Numpad1
    Numpad2 Numpad3 Numpad4 Numpad5 Numpad6 Numpad7 Numpad8 Numpad9
    NumpadAdd NumpadDecimal NumpadDivide NumpadEnter NumpadMultiply
    NumpadSubtract PageDown PageUp Pause Period PrintScreen Quote ScrollLock
    Semicolon Shift ShiftLeft ShiftRight Slash Space Tab
    """.split()
)

_KEY_ALIASES = {
    "up": "ArrowUp",
    "down": "ArrowDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
    "space": "Space",
    "spacebar": "Space",
    "enter": "Enter",
    "return": "Enter",
    "esc": "Escape",
    "ctrl": "Control",
    "del": "Delete",
}
_NAMED_BY_LOWER = {
    name.lower(): name for name in NAMED_KEYS if not name.startswith(("Key", "Digit"))
}

_STEP_FIELDS = ("keys", "buttons", "x", "y", "duration_ms", "duration_frames")


class _Illegal(Exception):
    """An action part that cannot be repaired."""


# --- tools ----------------------------------------------------------------------------------------------------------


def _schema_of(value: Any) -> dict[str, Any]:
    try:
        if isinstance(value, Mapping):
            inner = value.get("parameters")
            if isinstance(inner, Mapping) and "properties" not in value:
                return dict(inner)
            return dict(value)
        inner = getattr(value, "parameters", None)
        return dict(inner) if isinstance(inner, Mapping) else {}
    except Exception:
        return {}


def _item_schema(item: Any) -> dict[str, Any]:
    try:
        inner = item.get("parameters") if isinstance(item, Mapping) else getattr(item, "parameters", None)
        return dict(inner) if isinstance(inner, Mapping) else {}
    except Exception:
        return {}


def normalize_tools(tools: Any) -> dict[str, dict[str, Any]]:
    """Live tools as `name -> JSON schema`: from ToolSpec-like objects, `{"name", "parameters"}` dicts or a mapping.

    The schema may be `{}` (names only). Garbage gives `{}`; never raises.
    """
    out: dict[str, dict[str, Any]] = {}
    try:
        if isinstance(tools, Mapping):
            for name, schema in tools.items():
                if isinstance(name, str) and name:
                    out[name] = _schema_of(schema)
        elif isinstance(tools, (list, tuple)):
            for item in tools:
                name = item.get("name") if isinstance(item, Mapping) else getattr(item, "name", None)
                if isinstance(name, str) and name:
                    out[name] = _item_schema(item)
    except Exception:
        return {}
    return out


def _positive_int(value: Any) -> int | None:
    try:
        if isinstance(value, bool):
            return None
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


def viewport_from(
    info: Any,
    tool_schemas: Mapping[str, Any] | None = None,
    default_width: int = DEFAULT_WIDTH,
    default_height: int = DEFAULT_HEIGHT,
) -> tuple[int, int]:
    """(width, height): `info` width/height, else the click schema's maximum + 1, else the defaults. Never raises."""
    schemas = tool_schemas if isinstance(tool_schemas, Mapping) else {}
    dims: list[int] = []
    for key, axis, default in (("width", "x", default_width), ("height", "y", default_height)):
        value = None
        try:
            value = _positive_int(info.get(key)) if isinstance(info, Mapping) else _positive_int(getattr(info, key, None))
        except Exception:
            value = None
        if value is None:
            for tool in ("click", "move", "drag", "scroll"):
                maximum = _axis_maximum(schemas, tool, axis)
                if maximum is not None and maximum >= 0:
                    value = maximum + 1
                    break
        dims.append(value if value is not None else default)
    return dims[0], dims[1]


def _axis_maximum(schemas: Mapping[str, Any], tool: str, axis: str) -> int | None:
    try:
        props = schemas.get(tool, {}).get("properties")
        maximum = props.get(axis, {}).get("maximum") if isinstance(props, Mapping) else None
        if isinstance(maximum, bool) or not isinstance(maximum, (int, float)) or not math.isfinite(maximum):
            return None
        return int(maximum)
    except Exception:
        return None


# --- keys -----------------------------------------------------------------------------------------------------------


def normalize_key(name: Any) -> str | None:
    """The kit's spelling of a key name, or None when `name` is not a string or longer than 32 characters."""
    if not isinstance(name, str) or len(name) > MAX_KEY_LENGTH or not name:
        return None
    if name in (" ", "\xa0"):
        return "Space"
    if name == "\t":
        return "Tab"
    if name in ("\n", "\r", "\r\n"):
        return "Enter"
    if len(name) == 1:
        return name.lower() if "A" <= name <= "Z" else name
    lower = name.lower()
    if lower in _KEY_ALIASES:
        return _KEY_ALIASES[lower]
    if len(lower) == 4 and lower.startswith("key") and "a" <= lower[3] <= "z":
        return lower[3]
    if len(lower) == 6 and lower.startswith("digit") and lower[5].isdigit() and lower[5].isascii():
        return lower[5]
    if lower.startswith("f") and lower[1:].isdigit() and 1 <= int(lower[1:]) <= 24:
        return "F" + str(int(lower[1:]))
    return _NAMED_BY_LOWER.get(lower, name)


def valid_key(name: Any) -> bool:
    key = normalize_key(name)
    if key is None:
        return False
    return (len(key) == 1 and " " <= key <= "~") or key in NAMED_KEYS


def _fix_key(value: Any) -> str:
    key = normalize_key(value)
    if key is None or not valid_key(key):
        raise _Illegal("key")
    return key


# --- official tool schemas (used when the live tool list gives names only) -------------------------------------------


def official_tool_schemas(width: int, height: int) -> dict[str, dict[str, Any]]:
    """The documented JSON schemas of the 11 tools for a viewport (mirror of the kit; fallback for bare tool names)."""
    key = {"type": "string", "maxLength": MAX_KEY_LENGTH}
    ms = {"type": "integer", "minimum": 1, "maximum": MAX_HOLD_MS}
    ms0 = {"type": "integer", "minimum": 0, "maximum": MAX_HOLD_MS}
    wheel = {"type": "integer", "minimum": -MAX_WHEEL, "maximum": MAX_WHEEL}
    xy = {
        "x": {"type": "integer", "minimum": 0, "maximum": max(0, width - 1)},
        "y": {"type": "integer", "minimum": 0, "maximum": max(0, height - 1)},
    }
    button = {"type": "string", "enum": list(BUTTONS)}
    keys = {"type": "array", "items": key, "maxItems": MAX_KEYS}

    def obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required}

    step = {
        "type": "object",
        "properties": {
            "keys": keys,
            "buttons": {"type": "array", "items": button, "maxItems": len(BUTTONS)},
            **xy,
            "duration_ms": ms0,
            "duration_frames": {"type": "integer", "minimum": 0, "maximum": MAX_FRAMES},
        },
        "required": [],
        "dependentRequired": {"x": ["y"], "y": ["x"]},
    }
    return {
        "click": obj({**xy, "button": button}, ["x", "y"]),
        "move": obj(dict(xy), ["x", "y"]),
        "drag": obj({**xy, "x2": xy["x"], "y2": xy["y"], "hold_ms": ms, "button": button}, ["x", "y", "x2", "y2"]),
        "scroll": obj({**xy, "dx": wheel, "dy": wheel}, ["x", "y", "dy"]),
        "press_key": obj({"key": key, "hold_ms": ms}, ["key"]),
        "hold_keys": obj({"keys": {**keys, "minItems": 1}, "duration_ms": ms}, ["keys", "duration_ms"]),
        "key_down": obj({"key": key}, ["key"]),
        "key_up": obj({"key": key}, ["key"]),
        "wait": obj({"duration_ms": ms, "release_inputs": {"type": "boolean"}}, ["duration_ms"]),
        "sequence": obj(
            {"steps": {"type": "array", "minItems": 1, "maxItems": MAX_STEPS, "items": step}}, ["steps"]
        ),
        "skip": obj({}, []),
    }


# --- small JSON-schema validator ------------------------------------------------------------------------------------


def _type_ok(kind: Any, value: Any) -> bool:
    if isinstance(kind, (list, tuple)):
        return any(_type_ok(k, value) for k in kind)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "array":
        return isinstance(value, list)
    if kind == "object":
        return isinstance(value, dict)
    if kind == "null":
        return value is None
    return True


def schema_error(schema: Any, value: Any, path: str = "params") -> str | None:
    """First violation of the supported JSON-schema subset, or None.

    Supported: type, enum, minimum, maximum, maxLength, minLength, minItems, maxItems, items, properties, required,
    dependentRequired. When a schema has `properties`, parameters it does not list are errors.
    """
    if not isinstance(schema, Mapping) or not schema:
        return None
    kind = schema.get("type")
    if kind is not None and not _type_ok(kind, value):
        return f"{path}: expected {kind}"
    if "enum" in schema and value not in list(schema["enum"]):
        return f"{path}: not one of {list(schema['enum'])}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            return f"{path}: below minimum {schema['minimum']}"
        if "maximum" in schema and value > schema["maximum"]:
            return f"{path}: above maximum {schema['maximum']}"
    if isinstance(value, str):
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return f"{path}: longer than {schema['maxLength']}"
        if "minLength" in schema and len(value) < schema["minLength"]:
            return f"{path}: shorter than {schema['minLength']}"
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            return f"{path}: fewer than {schema['minItems']} items"
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return f"{path}: more than {schema['maxItems']} items"
        items = schema.get("items")
        if isinstance(items, Mapping):
            for index, item in enumerate(value):
                error = schema_error(items, item, f"{path}[{index}]")
                if error:
                    return error
    if isinstance(value, dict):
        props = schema.get("properties")
        for name in schema.get("required") or []:
            if name not in value:
                return f"{path}: missing required {name}"
        for name, needed in (schema.get("dependentRequired") or {}).items():
            if name in value and any(other not in value for other in needed):
                return f"{path}: {name} needs {', '.join(needed)}"
        if isinstance(props, Mapping):
            for name, item in value.items():
                if name not in props:
                    return f"{path}: unknown parameter {name}"
                error = schema_error(props[name], item, f"{path}.{name}")
                if error:
                    return error
    return None


# --- repair (clamp / coerce) ----------------------------------------------------------------------------------------


def _coerce(value: Any) -> Any:
    if isinstance(value, float) and math.isfinite(value) and value == int(value):
        return int(value)
    return value


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _bound(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return int(value)


def _clamp(value: Any, prop: Any, low: int, high: int) -> Any:
    """Clamp an integer into the schema's bounds (or the given defaults); other values are left to the validator."""
    if not _is_int(value):
        return value
    if isinstance(prop, Mapping):
        low = _bound(prop.get("minimum"), low)
        high = _bound(prop.get("maximum"), high)
    return max(low, min(high, value))


def _props(schema: Any) -> Mapping[str, Any]:
    props = schema.get("properties") if isinstance(schema, Mapping) else None
    return props if isinstance(props, Mapping) else {}


def _fix_button(value: Any) -> str:
    button = value.lower() if isinstance(value, str) else value
    if button not in BUTTONS:
        raise _Illegal("button")
    return button


def _fix_keys(value: Any, minimum: int = 0) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_KEYS or len(value) < minimum:
        raise _Illegal("keys")
    return [_fix_key(item) for item in value]


def _fix_step(step: Any, step_schema: Any, width: int, height: int) -> dict[str, Any]:
    if not isinstance(step, Mapping):
        raise _Illegal("step")
    fixed = {name: _coerce(value) for name, value in step.items() if value is not None}
    if any(name not in _STEP_FIELDS for name in fixed):
        raise _Illegal("step field")
    if ("duration_ms" in fixed) == ("duration_frames" in fixed):
        raise _Illegal("step needs exactly one of duration_ms / duration_frames")
    if ("x" in fixed) != ("y" in fixed):
        raise _Illegal("x and y go together")
    props = _props(step_schema)
    if "keys" in fixed:
        fixed["keys"] = _fix_keys(fixed["keys"])
    if "buttons" in fixed:
        buttons = fixed["buttons"]
        if not isinstance(buttons, list) or len(buttons) > len(BUTTONS):
            raise _Illegal("buttons")
        fixed["buttons"] = [_fix_button(b) for b in buttons]
    if "x" in fixed:
        fixed["x"] = _clamp(fixed["x"], props.get("x"), 0, max(0, width - 1))
        fixed["y"] = _clamp(fixed["y"], props.get("y"), 0, max(0, height - 1))
    if "duration_ms" in fixed:
        fixed["duration_ms"] = _clamp(fixed["duration_ms"], props.get("duration_ms"), 0, MAX_HOLD_MS)
    if "duration_frames" in fixed:
        fixed["duration_frames"] = _clamp(fixed["duration_frames"], props.get("duration_frames"), 0, MAX_FRAMES)
    return fixed


def _repair_params(tool: str, params: dict[str, Any], schema: Any, width: int, height: int) -> dict[str, Any]:
    props = _props(schema)
    out: dict[str, Any] = {}
    for name, raw in params.items():
        value = _coerce(raw)
        prop = props.get(name)
        if name in ("x", "x2"):
            value = _clamp(value, prop, 0, max(0, width - 1))
        elif name in ("y", "y2"):
            value = _clamp(value, prop, 0, max(0, height - 1))
        elif name in ("hold_ms", "duration_ms"):
            value = _clamp(value, prop, 1, MAX_HOLD_MS)
        elif name in ("dx", "dy"):
            value = _clamp(value, prop, -MAX_WHEEL, MAX_WHEEL)
        elif name == "key":
            value = _fix_key(value)
        elif name == "keys":
            value = _fix_keys(value, minimum=1)
        elif name == "button":
            value = _fix_button(value)
        elif name == "steps":
            if not isinstance(value, list) or not value:
                raise _Illegal("steps")
            step_schema = prop.get("items") if isinstance(prop, Mapping) else None
            if not _props(step_schema):
                step_schema = official_tool_schemas(width, height)["sequence"]["properties"]["steps"]["items"]
            value = [_fix_step(step, step_schema, width, height) for step in value[:MAX_STEPS]]
        out[name] = value
    return out


# --- public conversion ----------------------------------------------------------------------------------------------

SKIP_WIRE: tuple[str, dict[str, Any], bool] = ("skip", {}, False)


def to_wire(
    flat_action: Any,
    tool_schemas: Mapping[str, Any] | None,
    width: int,
    height: int,
) -> tuple[str, dict[str, Any], bool]:
    """Split a flat action into `(tool, params, legal)` for the official `Action`.

    `tool_schemas` is the live tool list as `name -> schema` (see `normalize_tools`); None means "no list available":
    any of the 11 known tools may then be tried. Parameters are cleaned (None dropped, integral floats to ints, x/y/x2/y2,
    hold_ms, durations and wheel values clamped, key names normalised), then checked against the live JSON schema
    (the documented one when the live schema carries no `properties`). An unknown tool, a tool missing from the live list
    or an action that stays illegal becomes `("skip", {}, False)`. `legal` is False exactly when skip replaced the action.
    """
    try:
        return _to_wire(flat_action, tool_schemas, width, height)
    except Exception:
        return SKIP_WIRE


def _to_wire(flat: Any, tool_schemas: Mapping[str, Any] | None, width: int, height: int) -> tuple[str, dict, bool]:
    if not isinstance(flat, Mapping):
        return SKIP_WIRE
    tool = flat.get("tool")
    if not isinstance(tool, str) or tool not in TOOL_NAMES:
        return SKIP_WIRE
    params = {k: v for k, v in flat.items() if k not in ("tool", "meta") and v is not None}
    if tool == "skip":
        return ("skip", {}, not params)
    if tool_schemas is not None and tool not in tool_schemas:
        return SKIP_WIRE
    live = tool_schemas.get(tool) if tool_schemas is not None else None
    schema = live if _props(live) else official_tool_schemas(width, height)[tool]
    try:
        fixed = _repair_params(tool, params, schema, width, height)
    except _Illegal:
        return SKIP_WIRE
    if schema_error(schema, fixed) is not None:
        return SKIP_WIRE
    return (tool, fixed, True)


# --- JSON-only guard ------------------------------------------------------------------------------------------------


def is_json_value(value: Any, _depth: int = 0) -> bool:
    """True when `value` holds only str, int, finite float, bool, None, lists and dicts with str keys."""
    if _depth > 50:
        return False
    if value is None or isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(is_json_value(item, _depth + 1) for item in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and is_json_value(v, _depth + 1) for k, v in value.items())
    return False


def safe_wire(tool: Any, params: Any, meta: Any) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Final guard before building the official Action: params/meta must be JSON-only dicts.

    Bad params (or a non-string tool) give `("skip", {}, <meta if JSON-only else {}>)`; bad meta alone becomes `{}`.
    """
    safe_meta = meta if isinstance(meta, dict) and is_json_value(meta) else {}
    if not isinstance(tool, str) or not isinstance(params, dict) or not is_json_value(params):
        return "skip", {}, safe_meta
    return tool, params, safe_meta
