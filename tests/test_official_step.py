"""Agent.step against mocks shaped like the real kit: Observation dataclass, ToolSpec list, official Action result."""

import unittest
from types import SimpleNamespace
from unittest import mock

import agent.perception as perception
from agent.launch import LaunchPolicy
from agent.modes import Mode
from agent.perception import MENU_EXIT_DIFF, frame_difference
from agent.play_loop import PlayLoop
from submission.agent import Action, Agent
from tests.jpeg_fixtures import JPEG_BRIGHT, JPEG_DARK, PROGRESSIVE_BRIGHT, PROGRESSIVE_DARK
from tests.kit_mocks import Observation, ToolSpec, check_official_action, make_info, make_observation, make_tools

RELOAD = {"tool": "skip", "ok": True, "error": None, "dropped": [{"tool": None, "code": "reload", "reason": "page left"}]}
RELAUNCH = {"tool": "skip", "ok": True, "error": None, "dropped": [{"tool": "sequence", "code": "relaunch", "reason": "crash"}]}
INPUT_FAILED = {"tool": "skip", "ok": True, "error": None,
                "dropped": [{"tool": "sequence", "code": "input_failed", "reason": "an input failed"}]}
RELEASE_FAILED = {"tool": "skip", "ok": True, "error": None,
                  "dropped": [{"tool": None, "code": "release_failed", "reason": "releasing the held state failed"}]}


def echo(action):
    """What the harness reports about the reply it just played."""
    return {"tool": action.tool, "ok": True, "error": None, "frame": 1}


class Run:
    """Drives an Agent one observation per call with realistic last_action feedback."""

    def __init__(self, width=1600, height=1000, agent=None, tools=None, **info):
        self.agent = agent or Agent(step_log_path="", loop=PlayLoop(difference_fn=lambda a, b: 0.0 if a == b else 1.0))
        self.width, self.height, self.info = width, height, info
        self.tools = tools if tools is not None else make_tools(width, height)
        self.t = 0.0
        self.last = {}
        self.actions = []
        self.n = 0

    def step(self, image=None, last_action=None, program_left=0.0, remaining_s=600.0, tools=None):
        self.n += 1
        obs = make_observation(
            self.t, image=image if image is not None else b"img%d" % self.n, program_left=program_left,
            last_action=self.last if last_action is None else last_action, width=self.width, height=self.height,
            remaining_s=remaining_s, **self.info,
        )
        action = self.agent.step(obs, self.tools if tools is None else tools)
        self.t = round(self.t + 0.2, 2)
        self.last = echo(action)
        self.actions.append(action)
        return action

    def static(self, count, image=b"still"):
        return [self.step(image=image) for _ in range(count)]

    def enter_game(self):
        """Launch (changing frames) until the menu is left; the game body then shows `still`."""
        for _ in range(3):
            self.step()
        assert self.agent.loop.mode == Mode.EXPLORE, self.agent.loop.mode
        assert not self.agent.loop._in_menu


class ReturnShapeTest(unittest.TestCase):
    def test_step_returns_an_action_instance_not_a_dict(self):
        action = Agent(step_log_path="").step(make_observation(0.0), make_tools())
        self.assertIsInstance(action, Action)
        self.assertNotIsInstance(action, dict)
        check_official_action(self, action)
        self.assertEqual((action.tool, action.params), ("press_key", {"key": "Space"}))

    def test_meta_is_json_only_with_mode_and_legal(self):
        action = Agent(step_log_path="").step(make_observation(0.0), make_tools())
        self.assertEqual(action.meta, {"mode": "start_menu", "legal": True})

    def test_skip_has_empty_params(self):
        run = Run()
        run.step()
        action = run.step(program_left=0.8)
        self.assertEqual((action.tool, action.params), ("skip", {}))
        check_official_action(self, action)

    def test_click_params_are_ints_inside_the_viewport(self):
        for width, height in ((1600, 1000), (640, 640), (1600, 900)):
            run = Run(width, height, controls="Click Play")
            first = run.step()
            self.assertEqual(first.tool, "click")
            check_official_action(self, first, width, height)
            self.assertEqual(first.params, {"x": round(0.5 * (width - 1)), "y": round(0.5 * (height - 1))})

    def test_every_action_over_a_long_game_is_a_legal_action(self):
        for width, height, controls in ((1600, 1000, "Arrow keys move. Space jumps."), (640, 640, "Click Play"),
                                         (1600, 900, "WASD to move, click to shoot")):
            run = Run(width, height, controls=controls)
            for _ in range(30):
                run.step()
            run.static(80)
            for action in run.actions:
                check_official_action(self, action, width, height)
                self.assertTrue(action.meta["legal"], action)
            self.assertEqual(run.agent.loop.mode, Mode.STUCK)
            self.assertTrue({a.tool for a in run.actions} - {"skip"})

    def test_tools_as_toolspec_list_dict_list_and_mapping(self):
        specs = make_tools(640, 640)
        variants = (specs, [{"name": t.name, "parameters": t.parameters} for t in specs],
                    {t.name: t.parameters for t in specs}, {t.name: {} for t in specs})
        for tools in variants:
            action = Agent(step_log_path="").step(make_observation(0.0, width=640, height=640), tools)
            self.assertEqual((action.tool, action.params), ("press_key", {"key": "Space"}))

    def test_tool_missing_from_the_live_list_gives_skip(self):
        tools = [t for t in make_tools() if t.name != "press_key"]
        action = Agent(step_log_path="").step(make_observation(0.0), tools)
        self.assertEqual((action.tool, action.params), ("skip", {}))

    def test_viewport_comes_from_the_schema_when_info_has_no_size(self):
        obs = Observation(image=b"x", elapsed_s=0.0, info={"description": "d", "controls": "Click Play"})
        action = Agent(step_log_path="").step(obs, make_tools(640, 640))
        self.assertEqual(action.tool, "click")
        self.assertEqual(action.params, {"x": round(0.5 * 639), "y": round(0.5 * 639)})

    def test_garbage_observation_gives_skip_action(self):
        agent = Agent(step_log_path="")
        for bad in (None, 42, object(), {"elapsed_s": "x"}, {"image": b"a", "elapsed_s": "x"},
                    Observation(image=b"a", elapsed_s="bad", info="not a dict")):
            action = agent.step(bad, make_tools())
            self.assertIsInstance(action, Action, repr(bad))
            self.assertEqual((action.tool, action.params), ("skip", {}), repr(bad))
            check_official_action(self, action)

    def test_non_dict_info_still_gives_a_well_formed_action(self):
        for info in (5, "text", None, []):
            obs = SimpleNamespace(image=b"a", elapsed_s=0.0, info=info, last_action={}, program_left_s=0.0)
            check_official_action(self, Agent(step_log_path="").step(obs, make_tools()))

    def test_garbage_tools_give_skip_action(self):
        for bad in (42, "click", object(), [1, 2], [{"nope": 1}], [], {}):
            action = Agent(step_log_path="").step(make_observation(0.0), bad)
            self.assertIsInstance(action, Action, repr(bad))
            self.assertEqual((action.tool, action.params), ("skip", {}), repr(bad))

    def test_exception_inside_the_loop_gives_skip_action(self):
        agent = Agent(step_log_path="")
        with mock.patch.object(PlayLoop, "tick", side_effect=RuntimeError("boom")):
            action = agent.step(make_observation(0.0), make_tools())
        self.assertEqual((action.tool, action.params, action.meta), ("skip", {}, {}))

    def test_params_with_non_json_values_fall_back_to_skip(self):
        agent = Agent(step_log_path="")
        with mock.patch.object(PlayLoop, "tick", return_value={"tool": "press_key", "key": b"bytes"}):
            action = agent.step(make_observation(0.0), make_tools())
        self.assertEqual((action.tool, action.params), ("skip", {}))

    def test_illegal_flat_action_never_reaches_the_wire(self):
        agent = Agent(step_log_path="")
        with mock.patch.object(PlayLoop, "tick", return_value={"tool": "press_key", "key": "NotAKey"}):
            action = agent.step(make_observation(0.0), make_tools())
        self.assertEqual((action.tool, action.params), ("skip", {}))
        self.assertIs(action.meta["legal"], False)


class RemainingTimeTest(unittest.TestCase):
    def test_remaining_zero_is_skip_and_not_a_new_game(self):
        run = Run()
        run.step()
        run.agent.loop.memory.game.menu_exit_action = {"tool": "press_key", "key": "Space"}
        games = run.agent.loop.game_count
        # same elapsed as the previous observation and an empty last_action: not a new game (only a backwards clock is)
        obs = make_observation(0.0, last_action={}, remaining_s=0.0)
        action = run.agent.step(obs, run.tools)
        self.assertEqual((action.tool, action.params), ("skip", {}))
        self.assertEqual(run.agent.loop.game_count, games)
        self.assertIsNotNone(run.agent.loop.memory.game.menu_exit_action)

    def test_remaining_zero_on_a_first_observation_is_skip(self):
        action = Agent(step_log_path="").step(make_observation(0.0, remaining_s=0.0), make_tools())
        self.assertEqual((action.tool, action.params), ("skip", {}))

    def test_negative_remaining_is_skip(self):
        action = Agent(step_log_path="").step(make_observation(0.0, remaining_s=-0.5), make_tools())
        self.assertEqual(action.tool, "skip")

    def test_remaining_none_plays_normally(self):
        action = Agent(step_log_path="").step(make_observation(0.0, remaining_s=None), make_tools())
        self.assertEqual((action.tool, action.params), ("press_key", {"key": "Space"}))

    def test_small_positive_remaining_plays_normally(self):
        action = Agent(step_log_path="").step(make_observation(0.0, remaining_s=0.05), make_tools())
        self.assertEqual(action.tool, "press_key")

    def test_next_game_after_an_ended_one_is_a_new_game(self):
        run = Run()
        run.step()
        run.step()  # the old game ran to a nonzero clock before ending
        run.step(remaining_s=0.0)
        games = run.agent.loop.game_count
        run.t = 0.0
        run.last = {}
        action = run.step()  # the new episode's clock restarts from 0: strictly backwards
        self.assertEqual(run.agent.loop.game_count, games + 1)
        self.assertEqual(action.tool, "press_key")

    def test_info_without_remaining_key_works(self):
        info = make_info()
        del info["remaining_s"]
        action = Agent(step_log_path="").step(Observation(image=b"a", elapsed_s=0.0, info=info), make_tools())
        self.assertEqual(action.tool, "press_key")


class DroppedCodesTest(unittest.TestCase):
    def in_game_run(self):
        run = Run()
        run.enter_game()
        run.agent.loop.memory.step.record({"tool": "skip"}, True)
        return run

    def test_reload_and_relaunch_codes_return_to_the_menu(self):
        for dropped in (RELOAD, RELAUNCH):
            run = self.in_game_run()
            self.assertEqual(run.agent.loop.memory.game.menu_exit_action, {"tool": "press_key", "key": "Space"})
            action = run.step(last_action=dropped)
            self.assertEqual(run.agent.loop.mode, Mode.START_MENU, dropped)
            self.assertEqual(len(run.agent.loop.memory.step.ticks), 1, "step memory reset, then this tick recorded")
            self.assertIsNotNone(run.agent.loop.memory.game.menu_exit_action, "game rules survive a reload")

    def test_soft_page_reload_uses_escape_and_only_a_hard_relaunch_replays(self):
        run = self.in_game_run()
        action = run.step(last_action=RELOAD)
        self.assertEqual((action.tool, action.params), ("press_key", {"key": "Escape"}), "a page-left reload is a post-leave return")
        self.assertTrue(run.agent.loop._post_leave_escape_only)
        run = self.in_game_run()
        action = run.step(last_action=RELAUNCH)
        self.assertEqual((action.tool, action.params), ("press_key", {"key": "Space"}), "a hard relaunch may replay")
        self.assertFalse(run.agent.loop._post_leave_escape_only)

    def test_input_failed_and_release_failed_are_not_reloads(self):
        for dropped in (INPUT_FAILED, RELEASE_FAILED):
            run = self.in_game_run()
            run.step(last_action=dropped)
            self.assertFalse(run.agent.loop._in_menu, dropped)
            self.assertNotEqual(run.agent.loop.mode, Mode.START_MENU, dropped)

    def test_relaunch_reason_text_alone_does_not_trigger(self):
        """The 'reason' strings mention reload/relaunch words; only the code decides."""
        run = self.in_game_run()
        odd = {"tool": "skip", "ok": True, "error": None,
               "dropped": [{"tool": None, "code": "input_failed", "reason": "the browser was relaunched, reload everything"}]}
        run.step(last_action=odd)
        self.assertFalse(run.agent.loop._in_menu)

    def test_mixed_list_with_one_reload_entry_triggers(self):
        run = self.in_game_run()
        run.step(last_action={"tool": "skip", "ok": True, "dropped": [INPUT_FAILED["dropped"][0], RELOAD["dropped"][0]]})
        self.assertTrue(run.agent.loop._in_menu)

    def test_legacy_string_form_still_works(self):
        run = self.in_game_run()
        run.step(last_action={"tool": "skip", "dropped": "reload"})
        self.assertTrue(run.agent.loop._in_menu)


class RefusedActionTest(unittest.TestCase):
    REFUSED = {"tool": "press_key", "ok": False, "error": "key not allowed right now"}

    def test_refused_launch_is_not_credited_as_a_menu_exit(self):
        for ok, expect_confirming in ((True, True), (False, False)):
            run = Run()
            run.step()
            run.step(last_action=dict(self.REFUSED, ok=ok), image=b"a completely different frame")
            self.assertEqual(run.agent.loop._confirm_action is not None, expect_confirming, ok)

    def test_refused_probe_is_not_judged_and_nothing_bad_is_recorded(self):
        def probe_then_quiet_frame(ok):
            run = Run()
            run.enter_game()
            memory = run.agent.loop.memory.game
            probe = None
            for _ in range(10):
                action = run.step(image=b"still")
                if action.tool != "skip":
                    probe = action
                    break
            self.assertIsNotNone(probe)
            key = probe.params["key"]
            run.step(image=b"still", last_action={"tool": probe.tool, "ok": ok, "error": None if ok else "refused"})
            return key, memory, run

        key, memory, _ = probe_then_quiet_frame(True)
        self.assertIn(key, memory.bad_keys, "control: an accepted probe with no effect is judged bad")
        key, memory, run = probe_then_quiet_frame(False)
        self.assertNotIn(key, memory.bad_keys)
        self.assertNotIn(key, memory.good_keys - {"Space"})
        self.assertIn(key, run.agent.loop._explore_plan.dropped)
        self.assertNotIn(key, run.agent.loop._explore_plan.results)

    def test_refused_stuck_attempt_is_not_judged(self):
        run = Run()
        run.enter_game()
        run.static(40)
        loop = run.agent.loop
        self.assertEqual(loop.mode, Mode.STUCK)
        ladder = loop._ladder
        self.assertIsNotNone(ladder)
        for _ in range(10):
            action = run.step(image=b"still")
            if action.tool != "skip" and ladder._pending is not None:
                break
        before = list(ladder.tried)
        self.assertTrue(before)
        label = before[-1]
        run.step(image=b"changed frame!", last_action={"tool": "press_key", "ok": False, "error": "refused"})
        self.assertNotIn(label, loop.memory.game.good_keys - {"Space"}, "a refused attempt must not count as working")
        self.assertNotIn(label, loop.memory.game.bad_keys)
        self.assertNotIn(label, ladder.tried, "a refused attempt is not counted as tried")

    def test_refused_without_ok_key_is_the_normal_case(self):
        run = Run()
        run.step()
        run.step(last_action={"tool": "press_key"}, image=b"another")
        self.assertIsNotNone(run.agent.loop._confirm_action)


class JpegFrameTest(unittest.TestCase):
    def leave_menu_with_jpegs(self, loop_agent=None):
        run = Run(agent=loop_agent)
        frames = [JPEG_DARK, JPEG_BRIGHT, JPEG_DARK]
        for frame in frames:
            run.step(image=frame)
        return run

    def test_jpeg_bytes_drive_menu_exit(self):
        def decoder(data):
            return [255] * 32 * 18 if data == JPEG_BRIGHT else [0] * 32 * 18

        run = self.leave_menu_with_jpegs(
            Agent(step_log_path="", loop=PlayLoop(decoder=decoder, policy=LaunchPolicy(idle_ticks=0)))
        )
        self.assertEqual(run.agent.loop.mode, Mode.EXPLORE)

    def test_identical_jpegs_do_not_leave_the_menu(self):
        run = Run()
        for _ in range(6):
            run.step(image=JPEG_DARK)
        self.assertTrue(run.agent.loop._in_menu)

    def test_difference_between_the_two_fixtures(self):
        self.assertEqual(frame_difference(JPEG_DARK, JPEG_DARK), 0.0)
        self.assertGreaterEqual(frame_difference(JPEG_DARK, JPEG_BRIGHT), MENU_EXIT_DIFF)

    def test_without_pillow_undecodable_frames_fall_back_to_byte_comparison(self):
        with mock.patch.object(perception, "Image", None):
            self.assertIsNone(perception.decode_thumbnail(PROGRESSIVE_DARK))
            self.assertEqual(frame_difference(PROGRESSIVE_DARK, PROGRESSIVE_DARK), 0.0)
            self.assertEqual(frame_difference(PROGRESSIVE_DARK, PROGRESSIVE_BRIGHT), 1.0)
            run = Run(agent=Agent(step_log_path=""))
            for frame in (PROGRESSIVE_DARK, PROGRESSIVE_BRIGHT) * 3:
                action = run.step(image=frame)
                check_official_action(self, action, run.width, run.height)
                self.assertTrue(action.meta["legal"])
                self.assertTrue(run.agent.loop._in_menu)
                self.assertNotEqual(run.agent.loop.mode, Mode.EXPLORE)

    def test_without_pillow_baseline_jpegs_are_decoded_by_the_pure_decoder(self):
        with mock.patch.object(perception, "Image", None):
            self.assertEqual(len(perception.decode_thumbnail(JPEG_DARK)), 32 * 18)
            self.assertEqual(frame_difference(JPEG_DARK, JPEG_DARK), 0.0)
            self.assertGreaterEqual(frame_difference(JPEG_DARK, JPEG_BRIGHT), MENU_EXIT_DIFF)
            self.assertTrue(perception.compare_frames(JPEG_DARK, JPEG_BRIGHT).reliable)
            run = Run(agent=Agent(step_log_path=""))
            for frame in (JPEG_DARK, JPEG_BRIGHT) * 3:
                action = run.step(image=frame)
                check_official_action(self, action, run.width, run.height)
                self.assertTrue(action.meta["legal"])
                self.assertTrue(run.agent.loop._last_thumb is not None)

    def test_decoder_hook_replaces_pillow(self):
        def decoder(data):
            return [255] * 32 * 18 if data == JPEG_BRIGHT else [0] * 32 * 18

        self.assertEqual(frame_difference(JPEG_DARK, JPEG_BRIGHT, decoder=decoder), 1.0)
        self.assertEqual(frame_difference(JPEG_DARK, JPEG_DARK, decoder=decoder), 0.0)
        agent = Agent(step_log_path="")
        agent.loop = PlayLoop(difference_fn=lambda a, b: frame_difference(a, b, decoder=decoder))
        run = self.leave_menu_with_jpegs(agent)
        self.assertEqual(run.agent.loop.mode, Mode.EXPLORE)

    def test_undecodable_decoder_falls_back_to_bytes(self):
        self.assertEqual(frame_difference(JPEG_DARK, JPEG_BRIGHT, decoder=lambda data: None), 1.0)
        self.assertEqual(frame_difference(JPEG_DARK, JPEG_DARK, decoder=lambda data: None), 0.0)


if __name__ == "__main__":
    unittest.main()
