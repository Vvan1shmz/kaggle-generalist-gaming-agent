import pathlib
import re
import unittest

from agent.launch import CLICK_RATIOS, LaunchPlan, click_at_ratio, parse_launch_candidates

SPACE = {"tool": "press_key", "key": "Space"}
ENTER = {"tool": "press_key", "key": "Enter"}


def info(controls="", description="", width=1600, height=900):
    return {"controls": controls, "description": description, "width": width, "height": height}


class ParseLaunchCandidatesTest(unittest.TestCase):
    def test_space_cue_in_controls_comes_first(self):
        self.assertEqual(parse_launch_candidates(info(controls="Press Space to start; arrows move"))[0], SPACE)

    def test_enter_cue_comes_first(self):
        self.assertEqual(parse_launch_candidates(info(controls="Hit Enter to begin"))[0], ENTER)

    def test_click_cue_comes_first_and_is_viewport_relative(self):
        first = parse_launch_candidates(info(controls="Click Play", width=1600, height=1000))[0]
        self.assertEqual(first["tool"], "click")
        self.assertEqual((first["x"], first["y"]), (round(0.5 * 1599), round(0.5 * 999)))

    def test_click_coordinates_scale_with_viewport(self):
        small = parse_launch_candidates(info(controls="click", width=800, height=450))
        large = parse_launch_candidates(info(controls="click", width=1600, height=900))
        self.assertLess(small[1]["y"], large[1]["y"])
        self.assertLess(small[1]["x"], large[1]["x"])

    def test_lower_centre_band_is_a_generic_ratio_candidate(self):
        ys = [c["y"] for c in parse_launch_candidates(info(controls="click", height=1000)) if c["tool"] == "click"]
        self.assertTrue(any(680 <= y <= 760 for y in ys))

    def test_cue_order_follows_text_order(self):
        kinds = [c.get("key", c["tool"]) for c in parse_launch_candidates(info(controls="Mouse to aim", description="Press Enter"))]
        self.assertLess(kinds.index("click"), kinds.index("Enter"))

    def test_controls_cue_beats_description_cue(self):
        out = parse_launch_candidates(info(controls="Enter", description="Click the button to play"))
        self.assertEqual(out[0], ENTER)

    def test_no_cue_uses_fallback_order(self):
        out = parse_launch_candidates(info())
        self.assertEqual(out[0], SPACE)
        self.assertEqual(out[1], ENTER)
        self.assertEqual(out[2]["tool"], "click")

    def test_any_key_cue_maps_to_space(self):
        self.assertEqual(parse_launch_candidates(info(controls="Press any key"))[0], SPACE)

    def test_all_candidates_present_and_deduplicated(self):
        out = parse_launch_candidates(info(controls="Space, Enter, click"))
        self.assertEqual(len(out), 2 + len(CLICK_RATIOS))
        self.assertEqual(len({tuple(sorted(c.items())) for c in out}), len(out))

    def test_missing_or_bad_dimensions_default(self):
        out = parse_launch_candidates({"controls": "click", "width": "wide", "height": None})
        self.assertEqual((out[0]["x"], out[0]["y"]), (round(0.5 * 1599), round(0.5 * 899)))

    def test_click_at_ratio_stays_in_viewport(self):
        c = click_at_ratio(1.5, -0.5, 1600, 900)
        self.assertEqual((c["x"], c["y"]), (1599, 0))

    def test_plan_wraps_around(self):
        plan = LaunchPlan([SPACE, ENTER])
        self.assertEqual(plan.current, SPACE)
        plan.advance()
        self.assertEqual(plan.current, ENTER)
        plan.advance()
        self.assertEqual(plan.current, SPACE)

    def test_empty_plan_rejected(self):
        with self.assertRaises(ValueError):
            LaunchPlan([])


class NoGameSpecificLogicTest(unittest.TestCase):
    SAMPLE_IDS = ("off_line", "blarglike", "cavebots", "asteroid_capitalist")

    def test_agent_source_has_no_sample_game_ids(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        for path in list((root / "agent").glob("*.py")) + [root / "submission" / "agent.py"]:
            text = path.read_text()
            for game_id in self.SAMPLE_IDS:
                self.assertIsNone(
                    re.search(re.escape(game_id), text, re.IGNORECASE), f"{game_id} referenced in {path.name}"
                )

    def test_game_id_in_info_changes_nothing(self):
        base = info(controls="Click Play")
        tagged = dict(base, game_id="asteroid_capitalist")
        self.assertEqual(parse_launch_candidates(base), parse_launch_candidates(tagged))


if __name__ == "__main__":
    unittest.main()
