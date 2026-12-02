import json
import os
import tempfile
import unittest
from unittest import mock

from submission.agent import STEP_LOG_ENV, Agent
from submission.step_log import StepLogger
from tests.kit_mocks import check_official_action, make_observation, make_tools


def read_lines(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle.read().splitlines()]


class StepLogTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "steps.jsonl")
        self.tools = make_tools()

    def obs(self, elapsed, **kwargs):
        return make_observation(elapsed, image=b"\xff\xd8 raw jpeg bytes \xff\xd9", **kwargs)

    def test_off_by_default_writes_nothing(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(STEP_LOG_ENV, None)
            agent = Agent()
        agent.step(self.obs(0.0), self.tools)
        self.assertFalse(agent._step_log.enabled)
        self.assertEqual(os.listdir(self.dir.name), [])

    def test_env_var_enables_logging_and_is_read_at_construction(self):
        with mock.patch.dict(os.environ, {STEP_LOG_ENV: self.path}):
            agent = Agent()
        agent.step(self.obs(0.0), self.tools)
        self.assertEqual(len(read_lines(self.path)), 1)

        later = os.path.join(self.dir.name, "later.jsonl")
        with mock.patch.dict(os.environ, {STEP_LOG_ENV: later}):
            agent.step(self.obs(0.2), self.tools)
        self.assertFalse(os.path.exists(later), "the variable is read once, when the Agent is built")

    def test_empty_env_var_is_off(self):
        with mock.patch.dict(os.environ, {STEP_LOG_ENV: ""}):
            agent = Agent()
        self.assertFalse(agent._step_log.enabled)

    def test_constructor_argument_wins_over_env(self):
        other = os.path.join(self.dir.name, "env.jsonl")
        with mock.patch.dict(os.environ, {STEP_LOG_ENV: other}):
            agent = Agent(step_log_path=self.path)
        agent.step(self.obs(0.0), self.tools)
        self.assertTrue(os.path.exists(self.path))
        self.assertFalse(os.path.exists(other))

    def test_one_valid_json_line_per_step_with_required_keys(self):
        agent = Agent(step_log_path=self.path)
        last = {}
        for i in range(4):
            action = agent.step(self.obs(0.2 * i, last_action=last, game_id="g_1"), self.tools)
            last = {"tool": action.tool, "ok": True, "error": None}
        records = read_lines(self.path)
        self.assertEqual(len(records), 4)
        for index, record in enumerate(records):
            for key in ("game_id", "step", "global_step", "elapsed_s", "action", "legal", "mode", "last_ok"):
                if key == "last_ok" and index == 0:
                    continue
                self.assertIn(key, record, key)
            self.assertEqual(set(record["action"]), {"tool", "params"})
            self.assertIsInstance(record["elapsed_s"], float)
            self.assertIsInstance(record["legal"], bool)
            self.assertIsInstance(record["mode"], str)
            self.assertEqual(record["game_id"], "g_1")
        self.assertEqual([r["step"] for r in records], [0, 1, 2, 3])
        self.assertEqual([r["global_step"] for r in records], [0, 1, 2, 3])
        self.assertEqual(records[0]["action"], {"tool": "press_key", "params": {"key": "Space"}})
        self.assertIs(records[1]["last_ok"], True)

    def test_game_id_is_omitted_when_info_has_none_and_last_ok_when_no_last_action(self):
        agent = Agent(step_log_path=self.path)
        agent.step(self.obs(0.0), self.tools)
        record = read_lines(self.path)[0]
        self.assertNotIn("game_id", record)
        self.assertNotIn("last_ok", record)

    def test_last_ok_false_is_logged(self):
        agent = Agent(step_log_path=self.path)
        agent.step(self.obs(0.0), self.tools)
        agent.step(self.obs(0.2, last_action={"tool": "press_key", "ok": False, "error": "refused"}), self.tools)
        self.assertIs(read_lines(self.path)[1]["last_ok"], False)

    def test_step_counter_resets_on_a_new_game_but_global_does_not(self):
        agent = Agent(step_log_path=self.path)
        for i in range(3):
            agent.step(self.obs(10.0 + 0.2 * i, last_action={"tool": "skip", "ok": True} if i else {}), self.tools)
        for i in range(2):
            agent.step(self.obs(0.0 + 0.2 * i, last_action={"tool": "skip", "ok": True} if i else {}), self.tools)
        records = read_lines(self.path)
        self.assertEqual([r["step"] for r in records], [0, 1, 2, 0, 1])
        self.assertEqual([r["global_step"] for r in records], [0, 1, 2, 3, 4])

    def test_ended_episode_observation_does_not_reset_the_counter(self):
        agent = Agent(step_log_path=self.path)
        agent.step(self.obs(5.0), self.tools)
        agent.step(self.obs(5.2, last_action={"tool": "skip", "ok": True}), self.tools)
        agent.step(self.obs(5.2, last_action={}, remaining_s=0.0), self.tools)
        self.assertEqual([r["step"] for r in read_lines(self.path)], [0, 1, 2])

    def test_no_image_bytes_in_the_log(self):
        agent = Agent(step_log_path=self.path)
        image = b"\xff\xd8SECRETPIXELS\xff\xd9"
        agent.step(make_observation(0.0, image=image), self.tools)
        with open(self.path, "rb") as handle:
            raw = handle.read()
        self.assertNotIn(b"SECRETPIXELS", raw)
        self.assertNotIn(b"image", raw)

    def test_logger_never_writes_bytes_even_if_handed_some(self):
        StepLogger(self.path).write({"action": {"tool": "x", "params": {"blob": b"SECRETPIXELS"}}})
        with open(self.path, "rb") as handle:
            raw = handle.read()
        self.assertNotIn(b"SECRETPIXELS", raw)
        self.assertEqual(len(read_lines(self.path)), 1)

    def test_unwritable_paths_do_not_raise_and_step_still_returns_an_action(self):
        for bad in (self.dir.name, "/proc/nonexistent/x", os.path.join(self.dir.name, "no", "such", "dir", "f.jsonl"),
                    "\0bad"):
            agent = Agent(step_log_path=bad)
            for i in range(3):
                action = agent.step(self.obs(0.2 * i), self.tools)
                check_official_action(self, action)
            self.assertFalse(agent._step_log.enabled, "logging disables itself after the first failure")

    def test_failures_while_formatting_are_swallowed(self):
        agent = Agent(step_log_path=self.path)
        with mock.patch.object(Agent, "_log_step", side_effect=RuntimeError("boom")):
            action = agent.step(self.obs(0.0), self.tools)
        self.assertEqual(action.tool, "press_key")
        with mock.patch("submission.step_log.json.dumps", side_effect=ValueError("bad")):
            action = agent.step(self.obs(0.2, last_action={"tool": "skip", "ok": True}), self.tools)
        check_official_action(self, action)

    def test_logging_never_changes_the_returned_actions(self):
        plain, logged = Agent(step_log_path=""), Agent(step_log_path=self.path)
        last = {}
        for i in range(12):
            obs_a = make_observation(0.2 * i, image=b"f%d" % i, last_action=last)
            a, b = plain.step(obs_a, self.tools), logged.step(obs_a, self.tools)
            self.assertEqual((a.tool, a.params, a.meta), (b.tool, b.params, b.meta))
            last = {"tool": a.tool, "ok": True, "error": None}

    def test_appends_across_agents(self):
        for _ in range(2):
            Agent(step_log_path=self.path).step(self.obs(0.0), self.tools)
        self.assertEqual(len(read_lines(self.path)), 2)


if __name__ == "__main__":
    unittest.main()
