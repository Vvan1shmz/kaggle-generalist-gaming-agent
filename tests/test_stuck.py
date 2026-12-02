import unittest

from agent.explore import (
    ARROW_KEYS,
    EDGE_CLICK_RATIOS,
    MAX_DEATH_CAUSES,
    StuckLadder,
    build_stuck_attempts,
    key_probe,
    parse_control_probe_items,
)
from agent.launch import click_at_ratio
from agent.modes import STUCK_AFTER_S, Mode
from agent.perception import FRAME_CHANGE_THRESHOLD
from agent.play_loop import MAX_STUCK_REVIEW_ERRORS, MAX_STUCK_ROUNDS_REPORTED, PlayLoop
from tests.loop_driver import ALL_TOOLS, BIG, QUIET, SKIP, Driver, is_key, key, quiet

EDGES = [click_at_ratio(rx, ry, 1600, 900) for rx, ry in EDGE_CLICK_RATIOS]
# Arrow keys + Space named in the controls; ArrowRight is the only good probe, so exploration ends early.
LEARNED_ORDER = [key("ArrowRight"), key("ArrowUp"), key("ArrowDown"), key("ArrowLeft"), key("Space")] + EDGES


def labels(probes):
    return [p.label for p in probes]


class CountingLoop(PlayLoop):
    def __init__(self):
        super().__init__(difference_fn=lambda prev, cur: cur[1])
        self.goal_reads = 0

    def read_goal(self, info):
        self.goal_reads += 1
        return super().read_goal(info)


def explored_driver(loop=None, **info):
    """In the game body with ArrowRight learned as good (Up/Down/Left bad), then the screen freezes until STUCK."""
    d = Driver(loop=loop, **info)
    d.enter_game()
    d.drive_until(lambda: d.loop._controllable_known, lambda a: BIG if a and a.get("key") == "ArrowRight" else QUIET)
    assert d.loop.memory.game.good_keys == {"Space", "ArrowRight"}
    return d


def stuck_driver(**kw):
    d = explored_driver(**kw)
    d.drive_until(lambda: d.loop.mode == Mode.STUCK, quiet)
    return d


class BuildStuckAttemptsTest(unittest.TestCase):
    def build(self, controls="Arrow keys to move. Space to jump.", good=(), bad=(), width=1600, height=900):
        probes = parse_control_probe_items({"controls": controls, "description": "", "width": width, "height": height})
        return build_stuck_attempts(probes, set(good), set(bad), width, height)

    def test_direction_keys_first_then_other_keys_then_edge_clicks(self):
        out = self.build()
        self.assertEqual([p.action for p in out], [key(k) for k in ARROW_KEYS] + [key("Space")] + EDGES)

    def test_good_directions_first_and_bad_directions_last(self):
        out = self.build(good={"ArrowLeft"}, bad={"ArrowUp"})
        self.assertEqual(labels(out)[:4], ["ArrowLeft", "ArrowDown", "ArrowRight", "ArrowUp"])

    def test_bad_key_is_never_first_in_its_stage(self):
        out = self.build(controls="Space, Enter", bad={"Space"})
        self.assertEqual(labels(out)[4:6], ["Enter", "Space"])

    def test_arrows_are_alternatives_even_when_the_controls_name_only_wasd(self):
        out = self.build(controls="WASD")
        self.assertEqual(labels(out)[:8], ["w", "a", "s", "d"] + list(ARROW_KEYS))

    def test_control_click_probe_comes_before_the_edge_clicks_without_duplicates(self):
        out = self.build(controls="Click to play")
        self.assertEqual(labels(out)[4], "click@0.50,0.50")
        self.assertEqual(len(set(labels(out))), len(out))
        self.assertEqual(len(out), 4 + 1 + len(EDGE_CLICK_RATIOS))

    def test_edge_clicks_scale_with_the_viewport_and_stay_inside(self):
        for width, height in ((800, 450), (1600, 900), (320, 200)):
            for probe in self.build(width=width, height=height)[-4:]:
                self.assertTrue(0 <= probe.action["x"] < width and 0 <= probe.action["y"] < height)
        small = self.build(width=800, height=450)[-4]
        large = self.build(width=1600, height=900)[-4]
        self.assertLess(small.action["y"], large.action["y"])

    def test_edge_labels_are_ratio_strings(self):
        self.assertEqual(labels(self.build())[-4:], ["click@0.50,0.90", "click@0.90,0.50", "click@0.10,0.50", "click@0.50,0.10"])


class StuckLadderTest(unittest.TestCase):
    def ladder(self):
        return StuckLadder([key_probe("a"), key_probe("b"), key_probe("c")])

    def test_one_attempt_at_a_time_in_order(self):
        ladder = self.ladder()
        seen = []
        while ladder.peek() is not None:
            probe = ladder.peek()
            seen.append(probe.label)
            ladder.commit(probe)
            ladder.observe(QUIET)
        self.assertEqual(seen, ["a", "b", "c"])
        self.assertTrue(ladder.exhausted)
        self.assertEqual(ladder.tried, ["a", "b", "c"])

    def test_next_frame_difference_decides_success(self):
        ladder = self.ladder()
        ladder.commit(ladder.peek())
        probe, worked = ladder.observe(FRAME_CHANGE_THRESHOLD)
        self.assertEqual((probe.label, worked), ("a", True))

    def test_difference_below_the_threshold_is_a_failed_attempt(self):
        ladder = self.ladder()
        ladder.commit(ladder.peek())
        self.assertFalse(ladder.observe(FRAME_CHANGE_THRESHOLD / 2)[1])

    def test_nothing_pending_nothing_observed(self):
        self.assertIsNone(self.ladder().observe(BIG))

    def test_not_exhausted_while_the_last_attempt_is_unobserved(self):
        ladder = StuckLadder([key_probe("a")])
        ladder.commit(ladder.peek())
        self.assertFalse(ladder.exhausted)
        ladder.observe(QUIET)
        self.assertTrue(ladder.exhausted)

    def test_drop_skips_an_attempt_without_trying_it(self):
        ladder = self.ladder()
        ladder.drop()
        self.assertEqual(ladder.peek().label, "b")
        self.assertEqual(ladder.tried, [])


class StuckThroughPlayLoopTest(unittest.TestCase):
    def test_stuck_is_entered_after_the_stall_and_the_first_attempt_is_a_good_direction_key(self):
        d = stuck_driver()
        self.assertEqual(d.loop.mode, Mode.STUCK)
        self.assertGreaterEqual(d.loop._stalled_s, STUCK_AFTER_S)
        self.assertEqual(d.emitted[-1], key("ArrowRight"))

    def test_attempts_run_in_ladder_order_one_per_tick(self):
        d = stuck_driver()
        attempts = [d.emitted[-1]] + d.drive(len(LEARNED_ORDER) - 1, quiet)
        self.assertEqual(attempts, LEARNED_ORDER)

    def test_success_on_the_next_frame_records_a_good_key_and_resets_the_ladder(self):
        d = stuck_driver()
        self.assertEqual(d.emitted[-1], key("ArrowRight"))
        self.assertTrue(is_key(d.tick(QUIET), "ArrowUp"))  # Right changed nothing; the next alternative is tried
        action = d.tick(BIG)  # ... and this frame shows Up did something
        game = d.loop.memory.game
        self.assertIn("ArrowUp", game.good_keys)
        self.assertNotIn("ArrowUp", game.bad_keys)
        self.assertIsNone(d.loop._ladder)
        self.assertEqual(d.loop.mode, Mode.SCORE)
        self.assertEqual(action, SKIP)
        self.assertEqual(d.loop._stalled_s, 0.0)

    def test_after_a_success_the_next_stall_starts_with_the_learned_good_keys(self):
        d = stuck_driver()
        d.tick(QUIET)
        d.tick(BIG)
        d.drive_until(lambda: d.loop.mode == Mode.STUCK, quiet)
        second = d.drive(1, quiet)[0]
        self.assertEqual([d.emitted[-2], second], [key("ArrowUp"), key("ArrowRight")])

    def test_a_click_attempt_that_works_is_remembered_by_its_label(self):
        d = stuck_driver()
        d.drive(5, quiet)  # Right, Up, Down, Left, Space tried; the bottom-centre click is now emitted
        self.assertEqual(d.emitted[-1], EDGES[0])
        d.tick(BIG)
        self.assertIn("click@0.50,0.90", d.loop.memory.game.good_keys)

    def test_exhausted_ladder_rereads_the_goal_notes_the_cause_and_reports_to_review(self):
        loop = CountingLoop()
        d = stuck_driver(loop=loop)
        reads = loop.goal_reads
        d.drive(len(LEARNED_ORDER) - 1, quiet)  # all attempts emitted, the last one not observed yet
        self.assertEqual(loop.memory.game.death_causes, [])
        action = d.tick(QUIET)  # the last attempt shows no change: exhausted, new round starts
        game = loop.memory.game
        self.assertEqual(loop.goal_reads, reads + 1)
        self.assertEqual(game.death_causes, [f"stuck: no screen change after {len(LEARNED_ORDER)} alternatives (round 1)"])
        self.assertTrue(game.prohibition.startswith("do not repeat:"))
        self.assertNotIn("\n", game.prohibition)
        for label in ("ArrowRight", "ArrowUp", "Space", "click@0.50,0.90", "click@0.50,0.10"):
            self.assertIn(label, game.prohibition)
        self.assertEqual(len(loop.review.errors), 1)
        error = loop.review.errors[0]
        self.assertEqual(error.stage, "decide_mode")
        self.assertIn("stuck", error.note)
        self.assertEqual(loop.review.top_error(), error)
        self.assertEqual(action, key("ArrowRight"))  # a fresh ladder round begins on the same tick
        self.assertEqual(loop.mode, Mode.STUCK)

    def test_rounds_keep_going_but_the_records_stay_bounded(self):
        loop = CountingLoop()
        d = stuck_driver(loop=loop)
        rounds = 8
        d.drive(len(LEARNED_ORDER) * rounds, quiet)
        game = loop.memory.game
        self.assertEqual(len(game.death_causes), MAX_DEATH_CAUSES)
        self.assertIn(f"(round {rounds})", game.death_causes[-1])
        self.assertIn("(round 4)", game.death_causes[0])
        self.assertEqual(len(loop.review.errors), MAX_STUCK_ROUNDS_REPORTED)
        self.assertLessEqual(MAX_STUCK_ROUNDS_REPORTED, MAX_STUCK_REVIEW_ERRORS)

    def test_leaving_stuck_starts_the_next_stall_with_fresh_round_counting(self):
        loop = CountingLoop()
        d = stuck_driver(loop=loop)
        d.drive(len(LEARNED_ORDER) * 2, quiet)
        self.assertEqual(loop._ladder_round, 2)
        d.tick(BIG, last_action=SKIP)  # the screen moves by itself: stall over
        self.assertNotEqual(loop.mode, Mode.STUCK)
        self.assertEqual(loop._ladder_round, 0)
        self.assertIsNone(loop._ladder)

    def test_stuck_obeys_the_skip_rule_and_a_blocked_attempt_is_not_attributed(self):
        d = Driver()
        d.enter_game()
        body = len(d.emitted)
        d.drive_until(lambda: d.loop.mode == Mode.STUCK, quiet, program_left=0.8)
        self.assertTrue(all(a == SKIP for a in d.emitted[body:]))
        self.assertIsNone(d.loop._ladder)
        self.assertEqual(d.tick(QUIET, program_left=0.8), SKIP)  # a running sequence keeps its right of way
        self.assertEqual(d.loop.memory.game.good_keys, {"Space"})
        first = d.tick(QUIET)
        self.assertTrue(is_key(first, "ArrowUp"))
        self.assertEqual(d.loop._ladder.tried, ["ArrowUp"])

    def test_attempts_are_validated_against_the_live_schema_and_dropped_ones_are_not_attributed(self):
        d = Driver()
        d.enter_game(tools=ALL_TOOLS)
        no_click = {name: {} for name in ALL_TOOLS if name != "click"}
        d.drive_until(lambda: d.loop.mode == Mode.STUCK, quiet, tools=no_click)
        d.drive(15, quiet, tools=no_click)
        self.assertTrue(all(a["tool"] in ("press_key", "skip") for a in d.emitted[-16:]))
        game = d.loop.memory.game
        self.assertTrue(game.death_causes)
        self.assertNotIn("click@", game.prohibition)
        self.assertIn("ArrowUp", game.prohibition)
        self.assertIn("5 alternatives", game.death_causes[0])

    def test_without_press_key_only_edge_clicks_are_emitted(self):
        d = Driver()
        d.enter_game(tools=ALL_TOOLS)
        no_keys = {name: {} for name in ALL_TOOLS if name != "press_key"}
        d.drive_until(lambda: d.loop.mode == Mode.STUCK, quiet, tools=no_keys)
        d.drive(15, quiet, tools=no_keys)
        acted = [a for a in d.emitted[-16:] if a != SKIP]
        self.assertEqual(acted[:4], EDGES)
        self.assertEqual(set(d.loop.memory.game.good_keys), {"Space"})

    def test_edge_clicks_stay_inside_a_small_viewport(self):
        d = Driver(width=320, height=200)
        d.enter_game()
        d.drive_until(lambda: d.loop.mode == Mode.STUCK, quiet)
        clicks = [a for a in d.drive(8, quiet) if a["tool"] == "click"]
        self.assertEqual(len(clicks), 4)
        for c in clicks:
            self.assertTrue(0 <= c["x"] < 320 and 0 <= c["y"] < 200)

    def test_new_game_clears_the_stuck_state(self):
        d = stuck_driver()
        d.drive(len(LEARNED_ORDER), quiet)
        self.assertTrue(d.loop.memory.game.death_causes)
        d.new_game()
        game = d.loop.memory.game
        self.assertEqual((game.death_causes, game.prohibition), ([], ""))
        self.assertIsNone(d.loop._ladder)
        self.assertEqual(d.loop.mode, Mode.START_MENU)

    def test_reload_keeps_the_stuck_notes_but_not_the_ladder(self):
        d = stuck_driver()
        d.drive(len(LEARNED_ORDER), quiet)
        causes = list(d.loop.memory.game.death_causes)
        d.tick(QUIET, last_action={"tool": "skip", "dropped": "reload"})
        self.assertEqual(d.loop.memory.game.death_causes, causes)
        self.assertIsNone(d.loop._ladder)

    def test_stuck_never_leaves_the_menu_rule(self):
        d = Driver()
        d.new_game()
        for _ in range(40):
            d.tick(QUIET)
            self.assertEqual(d.loop.mode, Mode.START_MENU)
        self.assertIsNone(d.loop._ladder)


if __name__ == "__main__":
    unittest.main()
