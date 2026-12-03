"""scripts/replay_frames.py: the pure summary, the open-loop feeding, and the command line (no Pillow needed to pass)."""

import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent.official_action import Action
from agent.play_loop import PlayLoop
from scripts import replay_frames as rf
from scripts.replay_frames import StepRecord, action_seconds, replay, run_directory, summarize
from submission.agent import Agent
from tests.jpeg_fixtures import JPEG_BRIGHT, JPEG_DARK
from tests.synthetic import FrameBank, flat, living_game, noisy

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "replay_frames.py"


def rec(tool="skip", mode="explore", params=None, legal=True):
    return StepRecord(tool=tool, params=params or {}, mode=mode, legal=legal)


class ActionSecondsTest(unittest.TestCase):
    def test_sequence_sums_durations_and_frames(self):
        steps = [{"keys": ["a"], "duration_ms": 400}, {"keys": [], "duration_frames": 4}, {"keys": [], "duration_ms": 100}]
        self.assertAlmostEqual(action_seconds("sequence", {"steps": steps}), 0.7)

    def test_simple_tools(self):
        self.assertAlmostEqual(action_seconds("hold_keys", {"keys": ["a"], "duration_ms": 600}), 0.6)
        self.assertAlmostEqual(action_seconds("wait", {"duration_ms": 250}), 0.25)
        self.assertAlmostEqual(action_seconds("press_key", {"key": "Space"}), 0.1)
        self.assertAlmostEqual(action_seconds("press_key", {"key": "Space", "hold_ms": 300}), 0.3)
        self.assertAlmostEqual(action_seconds("click", {"x": 1, "y": 1}), 0.1)
        self.assertEqual(action_seconds("skip", {}), 0.0)
        self.assertEqual(action_seconds("move", {"x": 1, "y": 1}), 0.0)

    def test_malformed_params_are_zero_not_an_exception(self):
        self.assertEqual(action_seconds("sequence", {"steps": [{"duration_ms": "x"}]}), 0.0)
        self.assertEqual(action_seconds("sequence", {"steps": None}), 0.0)


class SummaryTest(unittest.TestCase):
    def test_empty_replay(self):
        s = summarize([])
        self.assertEqual((s["steps"], s["skip_ratio"], s["input_coverage"]), (0, 0.0, 0.0))
        self.assertIsNone(s["first_step_leaving_start_menu"])

    def test_counts_modes_skips_and_attempts(self):
        steps = (
            [rec("press_key", "start_menu", {"key": "Space"}), rec("skip", "start_menu"), rec("skip", "start_menu")]
            + [rec("click", "start_menu", {"x": 1, "y": 2}), rec("skip", "start_menu")]
            + [rec("skip", "explore"), rec("press_key", "explore", {"key": "ArrowUp"}), rec("skip", "score")]
        )
        s = summarize(steps)
        self.assertEqual(s["steps"], 8)
        self.assertEqual(s["first_step_leaving_start_menu"], 5)
        self.assertEqual(s["mode_histogram"], {"explore": 2, "score": 1, "start_menu": 5})
        self.assertEqual(s["skip_count"], 5)
        self.assertEqual(s["skip_ratio"], 0.625)
        self.assertEqual(s["actions_per_tool"], {"click": 1, "press_key": 2, "skip": 5})
        self.assertEqual((s["launch_attempts"], s["launch_clicks"]), (2, 1))
        self.assertFalse(s["start_menu_reentered"])

    def test_never_leaving_the_menu_is_null(self):
        s = summarize([rec("skip", "start_menu")] * 5)
        self.assertIsNone(s["first_step_leaving_start_menu"])
        self.assertFalse(s["start_menu_reentered"])

    def test_reentering_the_menu_is_reported(self):
        modes = ["start_menu", "start_menu", "explore", "stuck", "start_menu", "start_menu"]
        s = summarize([rec("skip", m) for m in modes])
        self.assertEqual(s["first_step_leaving_start_menu"], 2)
        self.assertTrue(s["start_menu_reentered"])

    def test_a_replay_that_never_saw_the_menu_has_no_leaving_step(self):
        s = summarize([rec("skip", "explore")] * 3)
        self.assertIsNone(s["first_step_leaving_start_menu"])

    def test_input_coverage_follows_program_durations(self):
        program = {"steps": [{"keys": ["a"], "duration_ms": 800}, {"keys": [], "duration_ms": 200}]}
        steps = [rec("sequence", "score", program)] + [rec("skip", "score")] * 9
        s = summarize(steps)
        self.assertAlmostEqual(s["input_seconds"], 1.0)
        self.assertAlmostEqual(s["input_coverage"], 1.0 / (10 * 0.2), places=3)

    def test_coverage_is_capped_by_the_run_length(self):
        program = {"steps": [{"keys": ["a"], "duration_ms": 10000}]}
        s = summarize([rec("sequence", "score", program)] + [rec("skip", "score")] * 4)
        self.assertEqual(s["input_coverage"], 1.0)

    def test_illegal_actions_are_counted_and_summary_is_json(self):
        s = summarize([rec("skip", "explore", legal=False), rec("skip", "explore")])
        self.assertEqual(s["illegal_actions"], 1)
        json.dumps(s)


class StubAgent:
    """Records the observations it is fed and answers with a scripted reply."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []
        self.tools = None

    def step(self, obs, tools):
        self.seen.append(obs)
        self.tools = tools
        tool, params, mode = self.replies[min(len(self.seen) - 1, len(self.replies) - 1)]
        return Action(tool, params, {"mode": mode, "legal": True})


class ReplayFeedTest(unittest.TestCase):
    def test_observations_are_spec_shaped_and_open_loop(self):
        seq = {"steps": [{"keys": ["a"], "duration_ms": 1000}]}
        agent = StubAgent([("press_key", {"key": "Space"}, "start_menu"), ("sequence", seq, "score"), ("skip", {}, "score")])
        records = replay([b"f0", b"f1", b"f2", b"f3", b"f4", b"f5"], agent, 640, 360, controls="Space", description="d")
        self.assertEqual(len(records), 6)
        self.assertEqual([o.elapsed_s for o in agent.seen], [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
        self.assertEqual([o.image for o in agent.seen][:2], [b"f0", b"f1"])
        self.assertEqual(agent.seen[0].last_action, {})
        self.assertEqual(agent.seen[1].last_action, {"tool": "press_key", "ok": True})
        self.assertEqual(agent.seen[0].info["width"], 640)
        self.assertEqual(agent.seen[0].info["controls"], "Space")
        names = {t.name for t in agent.tools}
        self.assertEqual(len(names), 11)
        self.assertIn("sequence", names)

    def test_program_left_is_simulated_from_the_emitted_programs(self):
        seq = {"steps": [{"keys": ["a"], "duration_ms": 1000}]}
        agent = StubAgent([("sequence", seq, "score")] + [("skip", {}, "score")] * 9)
        replay([b"x"] * 8, agent, 640, 360)
        left = [o.program_left_s for o in agent.seen]
        self.assertEqual(left[0], 0.0)
        self.assertAlmostEqual(left[1], 0.8)
        self.assertAlmostEqual(left[2], 0.6)
        self.assertAlmostEqual(left[5], 0.0)
        self.assertEqual(left[6], 0.0)

    def test_real_agent_on_decoded_frames_leaves_the_menu_and_reports_it(self):
        rng = random.Random(4)
        bank = FrameBank()
        menu = flat(40)
        frames = [bank.add(noisy(menu, 0.002, rng)) for _ in range(12)]
        frames += [bank.add(living_game(i, rng, base=menu, shift=0.05)) for i in range(60)]
        agent = Agent(step_log_path="", loop=PlayLoop(decoder=bank.decoder))
        records = replay(frames, agent, 1600, 900, controls="Press Space to start")
        summary = summarize(records)
        self.assertEqual(summary["steps"], 72)
        self.assertIsNotNone(summary["first_step_leaving_start_menu"])
        self.assertGreaterEqual(summary["first_step_leaving_start_menu"], 12)
        self.assertLessEqual(summary["first_step_leaving_start_menu"], 22)
        self.assertGreater(summary["skip_ratio"], 0.6)
        self.assertEqual(summary["illegal_actions"], 0)
        self.assertGreaterEqual(summary["launch_attempts"], 1)
        self.assertFalse(summary["start_menu_reentered"])

    def test_real_agent_on_undecodable_frames_never_leaves_the_menu(self):
        agent = Agent(step_log_path="", loop=PlayLoop(decoder=lambda data: None))
        frames = [b"frame-%d" % i for i in range(80)]
        summary = summarize(replay(frames, agent, 1600, 900))
        self.assertIsNone(summary["first_step_leaving_start_menu"])
        self.assertEqual(summary["mode_histogram"], {"start_menu": 80})
        self.assertGreater(summary["launch_attempts"], 3)


class DirectoryAndCliTest(unittest.TestCase):
    def make_dir(self, tmp, frames, suffix=".jpg"):
        directory = Path(tmp) / "frames"
        directory.mkdir()
        for i, data in enumerate(frames):
            (directory / f"f{i:03d}{suffix}").write_bytes(data)
        (directory / "notes.txt").write_text("ignored")
        return directory

    def test_run_directory_sorts_by_name_and_ignores_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self.make_dir(tmp, [JPEG_DARK, JPEG_BRIGHT, JPEG_DARK])
            agent = StubAgent([("skip", {}, "start_menu")])
            result = run_directory(directory, 800, 450, agent_factory=lambda: agent)
            self.assertEqual(result["steps"], 3)
            self.assertEqual([o.image for o in agent.seen], [JPEG_DARK, JPEG_BRIGHT, JPEG_DARK])
            self.assertIn(result["viewport"]["source"], ("frame", "arguments"))
            self.assertEqual(result["directory"], str(directory))

    def test_empty_directory_reports_an_error_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_directory(Path(tmp), agent_factory=lambda: StubAgent([("skip", {}, "x")]))
            self.assertEqual(result["steps"], 0)
            self.assertEqual(result["error"], "no frames")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=120, cwd=str(ROOT))

    def test_cli_with_no_pillow_and_no_pure_decoder_prints_one_json_line_per_directory_and_never_leaves_the_menu(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self.make_dir(tmp, [JPEG_DARK, JPEG_BRIGHT] * 20)
            other = Path(tmp) / "second"
            other.mkdir()
            for i, data in enumerate([JPEG_BRIGHT, JPEG_DARK] * 10):
                (other / f"g{i:03d}.jpg").write_bytes(data)
            proc = self.run_cli(str(a), str(other), "--no-pillow", "--no-pure-jpeg")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = proc.stdout.strip().splitlines()
            self.assertEqual(len(lines), 2)
            first, second = (json.loads(line) for line in lines)
            self.assertEqual((first["steps"], second["steps"]), (40, 20))
            self.assertIsNone(first["first_step_leaving_start_menu"])
            self.assertEqual(first["viewport"]["source"], "arguments")
            self.assertEqual(first["mode_histogram"], {"start_menu": 40})
            for key in ("skip_ratio", "input_coverage", "actions_per_tool", "launch_attempts", "start_menu_reentered"):
                self.assertIn(key, first)

    def test_cli_rejects_a_missing_directory_and_no_arguments(self):
        proc = self.run_cli("/nonexistent/frames")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not a directory", proc.stdout)
        self.assertNotEqual(self.run_cli().returncode, 0)

    def test_self_test_passes_with_and_without_pillow(self):
        proc = self.run_cli("--self-test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue("ok" in proc.stdout or "skipped" in proc.stdout)

    def test_documented_defaults(self):
        self.assertEqual(rf.TICK_S, 0.2)
        self.assertEqual(rf.MENU_MODE, "start_menu")


if __name__ == "__main__":
    unittest.main()
