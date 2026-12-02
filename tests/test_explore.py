import unittest

from agent.explore import (
    ARROW_KEYS,
    MAX_PROBES,
    NOISE_MARGIN,
    ExplorePlan,
    Verdict,
    judge_probe,
    key_probe,
    parse_control_probe_items,
    parse_control_probes,
)
from agent.modes import EXPLORE_WINDOW_S, Mode
from agent.perception import FRAME_CHANGE_THRESHOLD
from agent.play_loop import PlayLoop
from tests.loop_driver import ALL_TOOLS, BIG, QUIET, SKIP, SPACE, Driver, is_key, key, quiet


def info(controls="", description="", width=1600, height=900):
    return {"controls": controls, "description": description, "width": width, "height": height}


def keys(actions):
    return [a.get("key", a["tool"]) for a in actions]


class ParseControlProbesTest(unittest.TestCase):
    def test_arrow_keys_cue_gives_the_four_arrows_as_press_key(self):
        out = parse_control_probes(info(controls="Use the arrow keys to move"))
        self.assertEqual(out, [key(k) for k in ARROW_KEYS])

    def test_wasd_cue(self):
        self.assertEqual(keys(parse_control_probes(info(controls="WASD to move"))), ["w", "a", "s", "d"])

    def test_space_and_enter_cues_use_launch_naming(self):
        out = parse_control_probes(info(controls="Space to jump, Enter to confirm"))
        self.assertEqual(out, [SPACE, key("Enter")])

    def test_click_cue_is_a_viewport_ratio_click_at_the_centre(self):
        out = parse_control_probes(info(controls="Click to shoot", width=1600, height=1000))
        self.assertEqual(out, [{"tool": "click", "x": round(0.5 * 1599), "y": round(0.5 * 999)}])

    def test_click_scales_with_the_viewport(self):
        small = parse_control_probes(info(controls="mouse", width=800, height=450))[0]
        large = parse_control_probes(info(controls="mouse", width=1600, height=900))[0]
        self.assertLess(small["x"], large["x"])
        self.assertLess(small["y"], large["y"])

    def test_bad_dimensions_fall_back_to_defaults_and_stay_in_range(self):
        out = parse_control_probes({"controls": "click", "width": "wide", "height": -5})
        self.assertEqual((out[0]["x"], out[0]["y"]), (round(0.5 * 1599), round(0.5 * 899)))

    def test_single_direction_words(self):
        out = parse_control_probes(info(controls="Left and right to steer"))
        self.assertEqual(out, [key("ArrowLeft"), key("ArrowRight")])

    def test_direction_words_that_are_not_controls_are_ignored(self):
        out = parse_control_probes(info(controls="Left click to pick up items; 3 lives left", description=""))
        self.assertEqual(keys(out), ["click"])

    def test_cues_come_first_in_order_of_appearance(self):
        out = parse_control_probes(info(controls="Press Enter, then Space, then click"))
        self.assertEqual(keys(out), ["Enter", "Space", "click"])

    def test_controls_cues_come_before_description_cues(self):
        out = parse_control_probes(info(controls="Space", description="Use arrow keys to dodge"))
        self.assertEqual(keys(out), ["Space"] + list(ARROW_KEYS))

    def test_description_is_used_when_controls_are_empty(self):
        self.assertEqual(parse_control_probes(info(description="Press Enter to dig")), [key("Enter")])

    def test_no_cue_uses_the_default_order_arrows_space_click(self):
        out = parse_control_probes(info(controls="", description="A calm puzzle."))
        self.assertEqual(keys(out), list(ARROW_KEYS) + ["Space", "click"])

    def test_missing_info_fields_use_the_default_order(self):
        self.assertEqual(keys(parse_control_probes({})), list(ARROW_KEYS) + ["Space", "click"])

    def test_no_duplicates_even_with_repeated_cues(self):
        out = parse_control_probes(info(controls="Arrow keys / left / right / arrows, Space, space bar, click, mouse"))
        self.assertEqual(len({tuple(sorted(a.items())) for a in out}), len(out))
        self.assertEqual(keys(out), list(ARROW_KEYS) + ["Space", "click"])

    def test_labels_are_stable_strings(self):
        labels = [p.label for p in parse_control_probe_items(info(controls="arrows, Space, click"))]
        self.assertEqual(labels, list(ARROW_KEYS) + ["Space", "click@0.50,0.50"])

    def test_game_id_in_info_changes_nothing(self):
        base = info(controls="arrows")
        self.assertEqual(parse_control_probes(base), parse_control_probes(dict(base, game_id="anything")))


class JudgeProbeTest(unittest.TestCase):
    def test_good_when_it_clears_the_threshold_and_the_noise_margin(self):
        self.assertIs(judge_probe(0.3, 0.0), Verdict.GOOD)
        self.assertIs(judge_probe(0.3, 0.01), Verdict.GOOD)

    def test_bad_when_nothing_happens_and_the_screen_is_quiet(self):
        self.assertIs(judge_probe(0.0, 0.0), Verdict.BAD)
        self.assertIs(judge_probe(FRAME_CHANGE_THRESHOLD / 2, FRAME_CHANGE_THRESHOLD / 4), Verdict.BAD)

    def test_inconclusive_when_the_noise_itself_is_a_change(self):
        self.assertIs(judge_probe(1.0, FRAME_CHANGE_THRESHOLD), Verdict.INCONCLUSIVE)
        self.assertIs(judge_probe(0.0, 0.5), Verdict.INCONCLUSIVE)

    def test_inconclusive_when_a_change_does_not_beat_the_noise_margin(self):
        noise = FRAME_CHANGE_THRESHOLD * 0.9
        self.assertIs(judge_probe(noise + NOISE_MARGIN / 2, noise), Verdict.INCONCLUSIVE)

    def test_no_pillow_case_only_zero_or_one(self):
        self.assertIs(judge_probe(1.0, 0.0), Verdict.GOOD)
        self.assertIs(judge_probe(0.0, 0.0), Verdict.BAD)
        self.assertIs(judge_probe(1.0, 1.0), Verdict.INCONCLUSIVE)
        self.assertIs(judge_probe(0.0, 1.0), Verdict.INCONCLUSIVE)


def run_plan(plan, response):
    """Drive a plan like the loop does: observe, peek, commit. `response(step)` is the difference seen next tick."""
    emitted, pending_difference, results = [], 0.0, []
    for _ in range(100):
        result = plan.observe(pending_difference)
        if result is not None:
            results.append(result)
        step = plan.peek()
        if step is None:
            break
        plan.commit(step)
        emitted.append(step)
        pending_difference = response(step)
    return emitted, results


class ExplorePlanTest(unittest.TestCase):
    def probes(self, n):
        return [key_probe(k) for k in ("a", "b", "c", "d", "e", "f", "g")[:n]]

    def test_schedule_alternates_probe_and_control_beat(self):
        emitted, _ = run_plan(ExplorePlan(self.probes(3)), lambda step: QUIET)
        self.assertEqual([s.kind for s in emitted], ["settle", "beat", "probe", "beat", "probe", "beat", "probe", "beat"])
        self.assertEqual([s.probe.label for s in emitted if s.probe], ["a", "b", "c"])

    def test_beats_are_skip_and_probes_are_the_probe_action(self):
        emitted, _ = run_plan(ExplorePlan(self.probes(1)), lambda step: QUIET)
        self.assertEqual([s.action for s in emitted], [SKIP, SKIP, key("a"), SKIP])

    def test_cap_keeps_the_schedule_inside_the_explore_window(self):
        plan = ExplorePlan(self.probes(7))
        emitted, _ = run_plan(plan, lambda step: QUIET)
        self.assertEqual(len(plan.probes), MAX_PROBES)
        self.assertEqual(sum(1 for s in emitted if s.kind == "probe"), MAX_PROBES)
        self.assertLessEqual(len(emitted) * 0.2, EXPLORE_WINDOW_S + 1e-9)

    def test_attribution_has_one_tick_latency(self):
        plan = ExplorePlan(self.probes(2))
        for _ in range(3):  # settle, beat, probe a committed; nothing observed for the probe yet
            plan.observe(QUIET)
            plan.commit(plan.peek())
        self.assertEqual(plan.results, {})
        result = plan.observe(BIG)  # the next tick's difference belongs to probe a
        self.assertEqual(result.probe.label, "a")
        self.assertIs(result.verdict, Verdict.GOOD)

    def test_each_probe_gets_its_own_difference(self):
        diffs = {"a": BIG, "b": QUIET, "c": BIG}
        plan = ExplorePlan(self.probes(3))
        run_plan(plan, lambda step: diffs.get(step.probe.label, QUIET) if step.probe else QUIET)
        verdicts = {label: r.verdict for label, r in plan.results.items()}
        self.assertEqual(verdicts, {"a": Verdict.GOOD, "b": Verdict.BAD, "c": Verdict.GOOD})

    def test_control_beat_differences_estimate_noise(self):
        plan = ExplorePlan(self.probes(2))
        run_plan(plan, lambda step: 0.05 if step.kind == "beat" else 0.5)
        self.assertEqual(plan.noise, 0.05)
        self.assertTrue(all(r.verdict is Verdict.INCONCLUSIVE for r in plan.results.values()))

    def test_animated_screen_without_pillow_makes_everything_inconclusive(self):
        plan = ExplorePlan(self.probes(3))
        run_plan(plan, lambda step: BIG)
        self.assertTrue(all(r.verdict is Verdict.INCONCLUSIVE for r in plan.results.values()))

    def test_afterglow_beat_after_a_good_probe_is_not_noise(self):
        diffs = {"a": BIG, "b": BIG}
        plan = ExplorePlan(self.probes(2))
        run_plan(plan, lambda step: BIG if step.kind == "probe" and diffs[step.probe.label] else QUIET)
        self.assertEqual(plan.noise, QUIET)
        self.assertEqual(plan.results["b"].verdict, Verdict.GOOD)
        self.assertEqual(plan.beat_differences, [QUIET])  # beats right after a good probe are not counted

    def test_blocked_step_is_simply_wanted_again(self):
        plan = ExplorePlan(self.probes(1))
        first = plan.peek()
        self.assertIs(plan.peek(), first)

    def test_drop_skips_the_probe_without_judging_it(self):
        plan = ExplorePlan(self.probes(2))
        for _ in range(2):
            plan.commit(plan.peek())
        self.assertEqual(plan.peek().probe.label, "a")
        plan.drop()
        self.assertEqual(plan.dropped, ["a"])
        self.assertEqual(plan.peek().probe.label, "b")
        plan.observe(BIG)
        self.assertEqual(plan.results, {})

    def test_done_after_the_last_step_is_observed(self):
        plan = ExplorePlan(self.probes(1))
        run_plan(plan, lambda step: QUIET)
        self.assertTrue(plan.done)

    def test_empty_probe_list_is_just_beats(self):
        emitted, results = run_plan(ExplorePlan([]), lambda step: BIG)
        self.assertEqual([s.kind for s in emitted], ["settle", "beat"])
        self.assertEqual(results, [])


def response_by_key(good, noise=QUIET):
    def respond(action):
        if action and action.get("tool") == "press_key" and action.get("key") in good:
            return BIG
        return noise

    return respond


class ExploreThroughPlayLoopTest(unittest.TestCase):
    """Goal card empty (no controls/description) keeps the loop in EXPLORE so the whole schedule can be seen."""

    def blank_driver(self, **kw):
        return Driver(controls="", description="", **kw)

    def test_first_two_ticks_after_the_menu_are_beats_then_probes_alternate_with_beats(self):
        d = self.blank_driver()
        d.enter_game()
        self.assertEqual(d.emitted[-1], SKIP)
        d.drive(12, quiet)
        names = [a.get("key", a["tool"]) for a in d.emitted[-13:]]
        self.assertEqual(
            names,
            ["skip", "skip", "ArrowUp", "skip", "ArrowDown", "skip", "ArrowLeft", "skip", "ArrowRight", "skip", "Space", "skip", "skip"],
        )

    def test_good_and_bad_keys_fill_and_controllable_becomes_known(self):
        d = self.blank_driver()
        d.enter_game()
        d.drive(13, response_by_key({"ArrowDown", "ArrowRight"}))
        game = d.loop.memory.game
        self.assertEqual(game.good_keys, {"Space", "ArrowDown", "ArrowRight"})  # Space: the menu-exit key
        self.assertEqual(game.bad_keys, {"ArrowUp", "ArrowLeft"})
        self.assertTrue(d.loop._controllable_known)

    def test_unchanging_screen_marks_probes_bad_and_never_controllable(self):
        d = self.blank_driver()
        d.enter_game()
        d.drive(13, quiet)
        game = d.loop.memory.game
        self.assertEqual(game.bad_keys, {"ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"})
        self.assertNotIn("Space", game.bad_keys)  # it already left the menu, so it stays good
        self.assertFalse(d.loop._controllable_known)

    def test_animated_screen_is_inconclusive_for_every_probe(self):
        d = self.blank_driver()
        d.enter_game()
        d.drive(13, lambda action: BIG)
        game = d.loop.memory.game
        self.assertEqual(game.bad_keys, set())
        self.assertEqual(game.good_keys, {"Space"})
        self.assertFalse(d.loop._controllable_known)

    def test_click_probe_label_is_stable(self):
        d = Driver(controls="Click to play", description="")
        d.new_game()
        d.tick(BIG)
        d.tick(BIG)
        d.drive(4, lambda a: BIG if a and a["tool"] == "click" else QUIET)
        self.assertIn("click@0.50,0.50", d.loop.memory.game.good_keys)

    def test_good_probe_before_goal_is_ready_moves_to_score(self):
        d = Driver()  # controls present: the goal card is ready
        d.enter_game()
        self.assertEqual(d.loop.mode, Mode.EXPLORE)
        d.drive(4, response_by_key({"ArrowUp"}))
        self.assertEqual(d.loop.mode, Mode.SCORE)
        self.assertTrue(d.loop._controllable_known)
        self.assertEqual(d.emitted[-1], SKIP)

    def test_explore_window_alone_also_hands_over_to_score(self):
        d = Driver()
        d.enter_game()
        d.drive(14, lambda action: 0.5)
        self.assertEqual(d.loop.mode, Mode.SCORE)
        self.assertFalse(d.loop._controllable_known)

    def test_probes_never_start_before_leaving_the_menu(self):
        d = self.blank_driver()
        d.new_game()
        for _ in range(4):
            action = d.tick(QUIET)
            self.assertEqual(d.loop.mode, Mode.START_MENU)
        self.assertEqual(d.loop.memory.game.bad_keys, set())

    def test_skip_rule_is_obeyed_and_the_blocked_probe_is_not_judged(self):
        d = self.blank_driver()
        d.enter_game()
        d.tick(QUIET)  # control beat
        self.assertEqual(d.tick(QUIET, program_left=0.8), SKIP)  # observes the beat; the probe is blocked
        for _ in range(3):
            self.assertEqual(d.tick(BIG, program_left=0.8), SKIP)
        self.assertEqual(d.loop.memory.game.good_keys, {"Space"})
        self.assertEqual(d.loop._explore_plan.results, {})
        action = d.tick(QUIET)
        self.assertTrue(is_key(action, "ArrowUp"))  # retried, not lost
        d.tick(BIG)
        self.assertEqual(d.loop.memory.game.good_keys, {"Space", "ArrowUp"})

    def test_tool_missing_from_the_schema_is_skip_dropped_and_not_judged(self):
        d = self.blank_driver()
        d.enter_game(tools=ALL_TOOLS)
        no_keys = {name: {} for name in ALL_TOOLS if name != "press_key"}
        for _ in range(14):
            action = d.tick(BIG, tools=no_keys)
            self.assertEqual(action, SKIP)
        game = d.loop.memory.game
        self.assertEqual(game.bad_keys, set())
        self.assertEqual(game.good_keys, {"Space"})
        self.assertEqual(d.loop._explore_plan.results, {})
        self.assertEqual(set(d.loop._explore_plan.dropped), {"ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Space"})

    def test_click_outside_viewport_is_clamped_by_validation(self):
        d = Driver(controls="click", description="", width=640, height=360)
        d.new_game()
        d.tick(BIG)
        d.tick(BIG)
        clicks = [a for a in d.drive(6, quiet) if a["tool"] == "click"]
        self.assertTrue(clicks)
        for c in clicks:
            self.assertTrue(0 <= c["x"] < 640 and 0 <= c["y"] < 360)

    def test_new_game_resets_explore_state(self):
        d = self.blank_driver()
        d.enter_game()
        d.drive(13, response_by_key({"ArrowUp"}))
        self.assertTrue(d.loop._controllable_known)
        d.new_game()
        game = d.loop.memory.game
        self.assertEqual(game.good_keys, set())
        self.assertEqual(game.bad_keys, set())
        self.assertFalse(d.loop._controllable_known)
        self.assertEqual(d.loop._explore_judged, set())
        d.tick(BIG)
        d.tick(BIG)
        d.drive(1, quiet)
        self.assertTrue(is_key(d.tick(QUIET), "ArrowUp"))  # the schedule starts over

    def test_reload_keeps_learned_keys_and_only_restarts_untried_probes(self):
        d = self.blank_driver()
        d.enter_game()
        d.drive(6, response_by_key({"ArrowUp"}))  # settle, beat, Up, beat, Down, beat: Up good, Down bad
        game = d.loop.memory.game
        self.assertEqual((game.good_keys & {"ArrowUp"}, game.bad_keys), ({"ArrowUp"}, {"ArrowDown"}))
        d.tick(QUIET, last_action={"tool": "skip", "dropped": "reload"})
        self.assertEqual(d.loop.mode, Mode.START_MENU)
        d.tick(BIG)
        d.tick(BIG)
        self.assertEqual(d.loop.mode, Mode.EXPLORE)
        self.assertEqual([p.label for p in d.loop._explore_plan.probes], ["ArrowLeft", "ArrowRight", "Space", "click@0.50,0.50"])
        self.assertIn("ArrowUp", d.loop.memory.game.good_keys)
        self.assertIn("ArrowDown", d.loop.memory.game.bad_keys)

    def test_perception_me_position_still_marks_controllable(self):
        class Locating(PlayLoop):
            def perceive(self, obs):
                p = super().perceive(obs)
                p.me_position = (1, 1) if not p.in_menu else None
                return p

        d = Driver(loop=Locating(difference_fn=lambda prev, cur: cur[1]))
        d.enter_game()
        self.assertFalse(d.loop._controllable_known)
        d.drive(3, quiet)
        self.assertEqual(d.loop.mode, Mode.SCORE)


if __name__ == "__main__":
    unittest.main()
