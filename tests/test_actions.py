import unittest

from agent.actions import (
    SKIP,
    clamp_to_viewport,
    make_sequence,
    should_skip,
    validate_action,
)


class SkipRuleTest(unittest.TestCase):
    def test_skip_while_sequence_running(self):
        self.assertTrue(should_skip(0.6, emergency=False))

    def test_no_skip_when_sequence_nearly_done(self):
        self.assertFalse(should_skip(0.25, emergency=False))
        self.assertFalse(should_skip(0.0, emergency=False))

    def test_emergency_interrupts_sequence(self):
        self.assertFalse(should_skip(1.2, emergency=True))


class ValidationTest(unittest.TestCase):
    def test_clamps_out_of_range_click(self):
        out = validate_action({"tool": "click", "x": 5000, "y": -20}, {"click": {}}, 1600, 900)
        self.assertEqual((out["x"], out["y"]), (1599, 0))

    def test_unknown_tool_becomes_skip(self):
        self.assertEqual(validate_action({"tool": "teleport"}, None, 1600, 900), SKIP)

    def test_tool_missing_from_live_schema_becomes_skip(self):
        self.assertEqual(validate_action({"tool": "drag"}, {"click": {}}, 1600, 900), SKIP)

    def test_non_dict_becomes_skip(self):
        self.assertEqual(validate_action("click", None, 1600, 900), SKIP)

    def test_sequence_steps_are_clamped(self):
        seq = make_sequence([{"tool": "click", "x": 9999, "y": 9999}])
        out = clamp_to_viewport(seq, 1600, 1000)
        self.assertEqual((out["steps"][0]["x"], out["steps"][0]["y"]), (1599, 999))

    def test_sequence_capped_at_200_steps(self):
        seq = make_sequence([{"tool": "wait"}] * 500)
        self.assertEqual(len(seq["steps"]), 200)


if __name__ == "__main__":
    unittest.main()
