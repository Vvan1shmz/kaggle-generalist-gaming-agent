"""The Kaggle build artifact imports and behaves like the repository entry from an otherwise empty directory."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from scripts.pack_kaggle_agent import build_bundle

ROOT = Path(__file__).resolve().parent.parent

FIXTURE = r"""
import json


def wire(action):
    return {
        "type": type(action).__name__,
        "tool": action.tool,
        "params": action.params,
        "meta": action.meta,
    }


def first_legal(Agent):
    agent = Agent()
    tools = {
        "press_key": {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": ["key"],
        },
        "click": {
            "type": "object",
            "properties": {
                "x": {"type": "integer", "minimum": 0, "maximum": 1599},
                "y": {"type": "integer", "minimum": 0, "maximum": 899},
            },
            "required": ["x", "y"],
        },
    }
    last = None
    for i in range(40):
        obs = {
            "image": b"frame-%02d" % i,
            "elapsed_s": i * 0.2,
            "last_action": last,
            "program_left_s": 0.0,
            "info": {
                "controls": "Press Space to start",
                "description": "",
                "width": 1600,
                "height": 900,
            },
        }
        action = agent.step(obs, tools)
        if action.tool != "skip":
            return wire(action)
        last = {"tool": action.tool, "ok": True}
    return None


def exercise(Agent):
    agent = Agent()
    skip = wire(agent.step({"image": None}, None))
    garbage = wire(agent.step(object(), object()))

    agent = Agent()
    def boom(*args, **kwargs):
        raise RuntimeError("boom")
    agent.loop.tick = boom
    caught = wire(agent.step({"image": b"x"}, None))
    return {"skip": skip, "garbage": garbage, "legal": first_legal(Agent), "caught": caught}
"""


def _run(source: str, cwd: Path) -> dict:
    env = os.environ.copy()
    env.pop("GGA_STEP_LOG", None)
    env["PYTHONPATH"] = ""
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(source)],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        timeout=60,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout.strip().splitlines()[-1])


def _packaged_source() -> str:
    return (
        FIXTURE
        + f"""
# The subprocess cwd is the bundle directory and PYTHONPATH is empty.
import agent
print(json.dumps(exercise(agent.Agent), sort_keys=True))
"""
    )


def _repository_source() -> str:
    return FIXTURE + """
from submission.agent import Agent
print(json.dumps(exercise(Agent), sort_keys=True))
"""


class PackagedAgentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls._temporary.name)
        cls.bundle = build_bundle(cls.directory / "agent.py")
        cls.initial_files = [path.name for path in cls.directory.iterdir()]

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def test_the_build_is_one_standalone_agent_file(self):
        self.assertEqual(self.initial_files, ["agent.py"])
        self.assertEqual(self.bundle.name, "agent.py")

    def test_import_from_an_empty_directory_matches_the_repository_agent(self):
        packaged = _run(_packaged_source(), self.directory)
        repository = _run(_repository_source(), ROOT)
        self.assertEqual(packaged, repository)
        self.assertEqual(packaged["skip"]["tool"], "skip")
        self.assertEqual(packaged["garbage"]["tool"], "skip")
        self.assertEqual(packaged["caught"]["tool"], "skip")
        self.assertIsNotNone(packaged["legal"])
        self.assertNotEqual(packaged["legal"]["tool"], "skip")
        self.assertTrue(packaged["legal"]["meta"]["legal"])

    def test_official_gga_action_wins_when_the_kit_protocol_is_available(self):
        source = f"""
import sys
import types

gga = types.ModuleType("gga")
gga.__path__ = []
protocol = types.ModuleType("gga.protocol")

class OfficialAction:
    def __init__(self, tool, params, meta):
        self.tool = tool
        self.params = params
        self.meta = meta

OfficialAction.__module__ = "gga.protocol"
protocol.Action = OfficialAction
sys.modules["gga"] = gga
sys.modules["gga.protocol"] = protocol

import agent
action = agent.Agent().step({{"image": None}}, None)
print(type(action).__module__ + "." + type(action).__name__)
"""
        env = os.environ.copy()
        env.pop("GGA_STEP_LOG", None)
        env["PYTHONPATH"] = ""
        result = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(source)],
            cwd=self.directory,
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "gga.protocol.OfficialAction")


if __name__ == "__main__":
    unittest.main()
