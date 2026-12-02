import unittest
from types import SimpleNamespace

from agent import actions
from agent.explore import build_stuck_attempts, default_probes, parse_control_probe_items, parse_control_probes
from agent.launch import parse_launch_candidates
from agent.protocol_adapter import (
    NAMED_KEYS,
    is_json_value,
    normalize_key,
    normalize_tools,
    safe_wire,
    schema_error,
    to_wire,
    valid_key,
    viewport_from,
)
from tests.kit_mocks import ToolSpec, make_tools

SKIP_WIRE = ("skip", {}, False)


def wire(flat, width=1600, height=1000):
    return to_wire(flat, normalize_tools(make_tools(width, height)), width, height)


class NormalizeToolsTest(unittest.TestCase):
    def test_toolspec_list_gives_name_to_schema(self):
        out = normalize_tools(make_tools(640, 640))
        self.assertEqual(len(out), 11)
        self.assertEqual(out["click"]["properties"]["x"]["maximum"], 639)
        self.assertEqual(out["skip"]["properties"], {})

    def test_list_of_dicts(self):
        out = normalize_tools([{"name": "click", "parameters": {"type": "object"}}, {"name": "skip"}])
        self.assertEqual(out, {"click": {"type": "object"}, "skip": {}})

    def test_simple_namespace_items(self):
        out = normalize_tools([SimpleNamespace(name="wait", parameters={"type": "object"})])
        self.assertEqual(out, {"wait": {"type": "object"}})

    def test_mapping_name_to_schema(self):
        self.assertEqual(normalize_tools({"click": {}, "skip": {"type": "object"}}), {"click": {}, "skip": {"type": "object"}})

    def test_garbage_gives_empty_and_never_raises(self):
        for bad in (None, 42, "click", object(), [1, 2, None], [{"nope": 1}], [ToolSpec("", "", {})], {1: 2}):
            self.assertEqual(normalize_tools(bad), {}, repr(bad))

    def test_missing_parameters_is_empty_schema(self):
        self.assertEqual(normalize_tools([SimpleNamespace(name="skip")]), {"skip": {}})


class ViewportFromTest(unittest.TestCase):
    def test_info_wins(self):
        self.assertEqual(viewport_from({"width": 640, "height": 480}, normalize_tools(make_tools(100, 100))), (640, 480))

    def test_click_schema_maximum_plus_one(self):
        self.assertEqual(viewport_from({}, normalize_tools(make_tools(1600, 900))), (1600, 900))

    def test_each_axis_falls_back_independently(self):
        self.assertEqual(viewport_from({"width": 800}, normalize_tools(make_tools(1600, 900))), (800, 900))

    def test_defaults_without_anything(self):
        self.assertEqual(viewport_from({}, {}), (1600, 900))
        self.assertEqual(viewport_from(None, None), (1600, 900))
        self.assertEqual(viewport_from({"width": "wide", "height": -3}, {"click": {}}), (1600, 900))


class KeyNamesTest(unittest.TestCase):
    def test_normalisation(self):
        cases = {" ": "Space", "W": "w", "w": "w", "up": "ArrowUp", "Down": "ArrowDown", "left": "ArrowLeft",
                 "RIGHT": "ArrowRight", "space": "Space", "enter": "Enter", "esc": "Escape", "\n": "Enter",
                 "Space": "Space", "ArrowUp": "ArrowUp", "KeyW": "w", "Digit5": "5", "f4": "F4", "arrowleft": "ArrowLeft"}
        for raw, expected in cases.items():
            self.assertEqual(normalize_key(raw), expected, raw)

    def test_validity(self):
        for good in ("Space", "Enter", "ArrowUp", "a", "Z", "1", "/", "Shift", "space"):
            self.assertTrue(valid_key(good), good)
        for bad in ("", "Spacebarr", "ab", "é", "x" * 33, None, 5, "Key", "ArrowUpp"):
            self.assertFalse(valid_key(bad), repr(bad))

    def test_named_keys_constant_has_the_documented_core(self):
        for name in ("Space", "Enter", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Escape", "Tab"):
            self.assertIn(name, NAMED_KEYS)


class ToWireTest(unittest.TestCase):
    def test_skip(self):
        self.assertEqual(wire({"tool": "skip"}), ("skip", {}, True))

    def test_press_key_and_click_split_into_params(self):
        self.assertEqual(wire({"tool": "press_key", "key": "Space"}), ("press_key", {"key": "Space"}, True))
        self.assertEqual(wire({"tool": "click", "x": 3, "y": 4}), ("click", {"x": 3, "y": 4}, True))

    def test_meta_and_none_values_are_not_params(self):
        out = wire({"tool": "click", "x": 3, "y": 4, "button": None, "meta": {"a": 1}})
        self.assertEqual(out, ("click", {"x": 3, "y": 4}, True))

    def test_key_names_are_normalised(self):
        self.assertEqual(wire({"tool": "press_key", "key": " "})[:2], ("press_key", {"key": "Space"}))
        self.assertEqual(wire({"tool": "press_key", "key": "W"})[:2], ("press_key", {"key": "w"}))
        self.assertEqual(wire({"tool": "press_key", "key": "up"})[:2], ("press_key", {"key": "ArrowUp"}))

    def test_illegal_key_becomes_skip(self):
        for key in ("NotAKey", "", "ab", "k" * 40, 5, None):
            self.assertEqual(wire({"tool": "press_key", "key": key}), SKIP_WIRE, repr(key))

    def test_missing_required_param_becomes_skip(self):
        self.assertEqual(wire({"tool": "press_key"}), SKIP_WIRE)
        self.assertEqual(wire({"tool": "click", "x": 3}), SKIP_WIRE)
        self.assertEqual(wire({"tool": "wait"}), SKIP_WIRE)

    def test_hold_ms_is_clamped_into_range(self):
        self.assertEqual(wire({"tool": "press_key", "key": "a", "hold_ms": 99999})[1]["hold_ms"], 10000)
        self.assertEqual(wire({"tool": "press_key", "key": "a", "hold_ms": 0})[1]["hold_ms"], 1)
        self.assertEqual(wire({"tool": "press_key", "key": "a", "hold_ms": -5})[1]["hold_ms"], 1)
        self.assertEqual(wire({"tool": "press_key", "key": "a", "hold_ms": 250.0}), ("press_key", {"key": "a", "hold_ms": 250}, True))

    def test_hold_ms_of_wrong_type_is_illegal(self):
        for bad in ("200", True, 12.5, [100]):
            self.assertEqual(wire({"tool": "press_key", "key": "a", "hold_ms": bad}), SKIP_WIRE, repr(bad))

    def test_integral_float_coords_become_ints_and_fractions_are_illegal(self):
        tool, params, legal = wire({"tool": "click", "x": 10.0, "y": 20.0})
        self.assertEqual((tool, params, legal), ("click", {"x": 10, "y": 20}, True))
        self.assertIs(type(params["x"]), int)
        self.assertEqual(wire({"tool": "click", "x": 10.5, "y": 20.0}), SKIP_WIRE)
        self.assertEqual(wire({"tool": "click", "x": float("nan"), "y": 20}), SKIP_WIRE)

    def test_coordinates_are_clamped_to_the_schema_bounds(self):
        self.assertEqual(wire({"tool": "click", "x": 5000, "y": -20}, 640, 640)[1], {"x": 639, "y": 0})
        self.assertEqual(wire({"tool": "drag", "x": 0, "y": 0, "x2": 9999, "y2": 9999}, 1600, 900)[1]["x2"], 1599)

    def test_bounds_come_from_the_live_schema_not_from_the_viewport_argument(self):
        schemas = normalize_tools(make_tools(100, 50))
        self.assertEqual(to_wire({"tool": "click", "x": 500, "y": 500}, schemas, 1600, 1000)[1], {"x": 99, "y": 49})

    def test_button_must_be_one_of_three(self):
        self.assertEqual(wire({"tool": "click", "x": 1, "y": 1, "button": "right"})[1]["button"], "right")
        self.assertEqual(wire({"tool": "click", "x": 1, "y": 1, "button": "side"}), SKIP_WIRE)

    def test_unknown_extra_param_is_illegal(self):
        self.assertEqual(wire({"tool": "press_key", "key": "a", "speed": 3}), SKIP_WIRE)
        self.assertEqual(wire({"tool": "click", "x": 1, "y": 1, "double": True}), SKIP_WIRE)

    def test_unknown_tool_or_tool_missing_from_the_live_list_becomes_skip(self):
        self.assertEqual(wire({"tool": "teleport"}), SKIP_WIRE)
        only_click = normalize_tools([t for t in make_tools() if t.name == "click"])
        self.assertEqual(to_wire({"tool": "press_key", "key": "a"}, only_click, 1600, 1000), SKIP_WIRE)
        self.assertEqual(to_wire({"tool": "skip"}, {}, 1600, 1000), ("skip", {}, True))

    def test_no_tool_list_at_all_does_not_restrict_known_tools(self):
        self.assertEqual(to_wire({"tool": "press_key", "key": "Space"}, None, 1600, 900), ("press_key", {"key": "Space"}, True))

    def test_bare_tool_names_still_get_the_documented_checks(self):
        names_only = normalize_tools({name: {} for name in ("click", "press_key", "skip")})
        self.assertEqual(to_wire({"tool": "press_key"}, names_only, 1600, 900), SKIP_WIRE)
        self.assertEqual(to_wire({"tool": "click", "x": 99999, "y": 5}, names_only, 640, 640)[1], {"x": 639, "y": 5})

    def test_non_mapping_input_becomes_skip(self):
        for bad in (None, "click", 5, ["click"]):
            self.assertEqual(wire(bad), SKIP_WIRE)

    def test_wait_hold_keys_key_down_up(self):
        self.assertEqual(wire({"tool": "wait", "duration_ms": 300})[:2], ("wait", {"duration_ms": 300}))
        self.assertEqual(wire({"tool": "hold_keys", "keys": ["ArrowRight", "Space"], "duration_ms": 500}),
                         ("hold_keys", {"keys": ["ArrowRight", "Space"], "duration_ms": 500}, True))
        self.assertEqual(wire({"tool": "hold_keys", "keys": [], "duration_ms": 500}), SKIP_WIRE)
        self.assertEqual(wire({"tool": "hold_keys", "keys": list("abcdefghi"), "duration_ms": 500}), SKIP_WIRE)
        self.assertEqual(wire({"tool": "key_down", "key": "d"})[:2], ("key_down", {"key": "d"}))
        self.assertEqual(wire({"tool": "key_up", "key": "d"})[:2], ("key_up", {"key": "d"}))


class SequenceWireTest(unittest.TestCase):
    def seq(self, *steps):
        return {"tool": "sequence", "steps": list(steps)}

    def test_valid_sequence(self):
        step = {"keys": ["ArrowRight"], "buttons": ["left"], "x": 10, "y": 20, "duration_ms": 300}
        self.assertEqual(wire(self.seq(step)), ("sequence", {"steps": [step]}, True))

    def test_step_with_both_durations_is_illegal(self):
        self.assertEqual(wire(self.seq({"keys": ["a"], "duration_ms": 100, "duration_frames": 2})), SKIP_WIRE)

    def test_step_without_a_duration_is_illegal(self):
        self.assertEqual(wire(self.seq({"keys": ["a"]})), SKIP_WIRE)

    def test_duration_frames_step_and_clamps(self):
        out = wire(self.seq({"keys": ["A"], "duration_frames": 9999}, {"x": 99999, "y": -1, "duration_ms": 0}), 640, 640)
        self.assertEqual(out[0], "sequence")
        self.assertEqual(out[1]["steps"][0], {"keys": ["a"], "duration_frames": 200})
        self.assertEqual(out[1]["steps"][1], {"x": 639, "y": 0, "duration_ms": 0})

    def test_step_count_limits(self):
        step = {"keys": ["a"], "duration_ms": 50}
        self.assertEqual(wire(self.seq()), SKIP_WIRE)
        self.assertEqual(len(wire(self.seq(*[step] * 500))[1]["steps"]), 200)

    def test_step_shape_limits(self):
        self.assertEqual(wire(self.seq({"keys": list("abcdefghi"), "duration_ms": 50})), SKIP_WIRE)
        self.assertEqual(wire(self.seq({"buttons": ["left", "right", "middle", "left"], "duration_ms": 50})), SKIP_WIRE)
        self.assertEqual(wire(self.seq({"buttons": ["back"], "duration_ms": 50})), SKIP_WIRE)
        self.assertEqual(wire(self.seq({"x": 5, "duration_ms": 50})), SKIP_WIRE)
        self.assertEqual(wire(self.seq({"keys": ["a"], "duration_ms": 50, "tool": "wait"})), SKIP_WIRE)
        self.assertEqual(wire(self.seq("not a step")), SKIP_WIRE)
        self.assertEqual(wire({"tool": "sequence", "steps": "abc"}), SKIP_WIRE)

    def test_make_sequence_output_converts(self):
        flat = actions.make_sequence([{"keys": ["ArrowLeft"], "duration_ms": 200}] * 3)
        self.assertEqual(wire(flat)[2], True)


class SchemaErrorTest(unittest.TestCase):
    def test_supported_keywords(self):
        self.assertIsNone(schema_error({"type": "integer", "minimum": 1, "maximum": 3}, 2))
        self.assertIsNotNone(schema_error({"type": "integer", "minimum": 1}, 0))
        self.assertIsNotNone(schema_error({"type": "integer", "maximum": 1}, 2))
        self.assertIsNotNone(schema_error({"type": "integer"}, True))
        self.assertIsNotNone(schema_error({"type": "string", "maxLength": 2}, "abc"))
        self.assertIsNotNone(schema_error({"type": "string", "enum": ["a"]}, "b"))
        self.assertIsNotNone(schema_error({"type": "array", "minItems": 1}, []))
        self.assertIsNotNone(schema_error({"type": "array", "maxItems": 1}, [1, 2]))
        self.assertIsNotNone(schema_error({"type": "boolean"}, 1))
        self.assertIsNotNone(schema_error({"type": "object", "properties": {}, "required": ["a"]}, {}))
        self.assertIsNotNone(schema_error({"type": "object", "properties": {"a": {}}}, {"b": 1}))

    def test_empty_or_missing_schema_accepts_anything(self):
        self.assertIsNone(schema_error({}, {"anything": 1}))
        self.assertIsNone(schema_error(None, 5))


class JsonGuardTest(unittest.TestCase):
    def test_json_values(self):
        self.assertTrue(is_json_value({"a": [1, 2.5, "x", None, True, {"b": {}}]}))
        for bad in ({1: 2}, b"bytes", {"a": object()}, (1, 2), float("nan"), {"a": {"b": {1, 2}}}, [b"x"]):
            self.assertFalse(is_json_value(bad), repr(bad))

    def test_safe_wire_passes_clean_values(self):
        self.assertEqual(safe_wire("click", {"x": 1, "y": 2}, {"mode": "explore"}), ("click", {"x": 1, "y": 2}, {"mode": "explore"}))

    def test_bad_params_fall_back_to_skip(self):
        self.assertEqual(safe_wire("click", {"x": object()}, {"m": 1}), ("skip", {}, {"m": 1}))
        self.assertEqual(safe_wire("click", {"image": b"jpeg"}, {}), ("skip", {}, {}))
        self.assertEqual(safe_wire(None, {}, {}), ("skip", {}, {}))
        self.assertEqual(safe_wire("click", [1], {}), ("skip", {}, {}))

    def test_bad_meta_becomes_empty(self):
        self.assertEqual(safe_wire("skip", {}, {"image": b"jpeg"}), ("skip", {}, {}))
        self.assertEqual(safe_wire("skip", {}, "text"), ("skip", {}, {}))


class EveryProducerActionIsLegalTest(unittest.TestCase):
    """Whatever the launch/explore/stuck producers can emit must convert with legal=True against kit-shaped schemas."""

    VIEWPORTS = ((1600, 1000), (1600, 900), (640, 640), (800, 450), (1920, 1080))
    TEXTS = (
        "", "Press Space to start", "Hit Enter to begin", "Click Play", "Mouse to aim, click to shoot", "Press any key",
        "Arrow keys to move. Space to jump.", "WASD to move, left click to fire, Enter to pause",
        "Use up/down/left/right to steer; press space", "\u2190 \u2192 move, \u2191 jump", "tap to flap",
    )

    def assertLegal(self, flat, width, height, label):
        schemas = normalize_tools(make_tools(width, height))
        tool, params, legal = to_wire(flat, schemas, width, height)
        self.assertTrue(legal, f"{label}: {flat} -> {tool} {params}")
        self.assertEqual(tool, flat["tool"], label)
        expected = {k: v for k, v in flat.items() if k != "tool"}
        self.assertEqual(params, expected, f"{label}: producers must already use official names and ranges")
        for name in ("x", "y", "x2", "y2", "hold_ms"):
            if name in params:
                self.assertIs(type(params[name]), int, label)

    def test_launch_candidates(self):
        for width, height in self.VIEWPORTS:
            for text in self.TEXTS:
                for field in ("controls", "description"):
                    info = {"controls": "", "description": "", "width": width, "height": height, field: text}
                    for flat in parse_launch_candidates(info):
                        self.assertLegal(flat, width, height, f"launch {width}x{height} {text!r}")

    def test_explore_probes(self):
        for width, height in self.VIEWPORTS:
            for text in self.TEXTS:
                info = {"controls": text, "description": text, "width": width, "height": height}
                for flat in parse_control_probes(info):
                    self.assertLegal(flat, width, height, f"explore {width}x{height} {text!r}")
            for probe in default_probes(width, height):
                self.assertLegal(probe.action, width, height, "default probes")

    def test_stuck_ladder(self):
        for width, height in self.VIEWPORTS:
            for text in self.TEXTS:
                info = {"controls": text, "description": "", "width": width, "height": height}
                probes = parse_control_probe_items(info)
                for good, bad in ((set(), set()), ({"ArrowUp"}, {"Space", "ArrowLeft"})):
                    for probe in build_stuck_attempts(probes, good, bad, width, height):
                        self.assertLegal(probe.action, width, height, f"stuck {width}x{height} {text!r}")

    def test_producers_never_emit_float_coordinates(self):
        for flat in parse_launch_candidates({"controls": "click", "width": 1599, "height": 777}):
            for name in ("x", "y"):
                if name in flat:
                    self.assertIs(type(flat[name]), int)


class ValidateActionWithToolSpecsTest(unittest.TestCase):
    def test_toolspec_list_is_accepted(self):
        out = actions.validate_action({"tool": "click", "x": 5000, "y": -20}, make_tools(1600, 900), 1600, 900)
        self.assertEqual((out["x"], out["y"]), (1599, 0))

    def test_toolspec_list_without_the_tool_gives_skip(self):
        only_click = [t for t in make_tools() if t.name == "click"]
        self.assertEqual(actions.validate_action({"tool": "drag"}, only_click, 1600, 900), actions.SKIP)

    def test_mapping_and_none_work_as_before(self):
        self.assertEqual(actions.validate_action({"tool": "skip"}, None, 10, 10), actions.SKIP)
        self.assertEqual(actions.validate_action({"tool": "drag"}, {"click": {}}, 10, 10), actions.SKIP)
        self.assertEqual(actions.validate_action({"tool": "click", "x": 50, "y": 50}, {"click": {}}, 10, 10)["x"], 9)


if __name__ == "__main__":
    unittest.main()
