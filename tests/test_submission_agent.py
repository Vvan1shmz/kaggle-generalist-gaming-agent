import unittest
from types import SimpleNamespace

from submission.agent import Agent

TOOLS = {name: {} for name in ("click", "move", "drag", "scroll", "press_key", "hold_keys",
                               "key_down", "key_up", "wait", "sequence", "skip")}


def make_obs(elapsed, program_left=0.0, last_action=None, image=b"a"):
    return SimpleNamespace(
        image=image,
        elapsed_s=elapsed,
        program_left_s=program_left,
        last_action=last_action,
        info={"description": "Dodge rocks.", "controls": "Arrows move", "width": 1600, "height": 900},
    )


class AgentStubTest(unittest.TestCase):
    def test_step_returns_legal_action(self):
        agent = Agent()
        action = agent.step(make_obs(0.0), TOOLS)
        self.assertIn(action.tool, TOOLS)

    def test_step_never_raises_on_garbage(self):
        agent = Agent()
        for bad in (None, 42, object(), {"elapsed_s": "x"}):
            action = agent.step(bad, TOOLS)
            self.assertEqual((action.tool, action.params), ("skip", {}))

    def test_skips_while_sequence_running(self):
        agent = Agent()
        agent.step(make_obs(0.0), TOOLS)
        action = agent.step(make_obs(0.2, program_left=0.8, last_action={"tool": "sequence"}), TOOLS)
        self.assertEqual((action.tool, action.params), ("skip", {}))

    def test_new_game_detected_when_elapsed_drops(self):
        agent = Agent()
        agent.step(make_obs(30.0), TOOLS)
        agent.loop.memory.game.menu_exit_action = {"tool": "press_key", "key": "Space"}
        agent.step(make_obs(0.0), TOOLS)
        self.assertIsNone(agent.loop.memory.game.menu_exit_action)

    def test_reload_keeps_game_rules(self):
        agent = Agent()
        agent.step(make_obs(10.0), TOOLS)
        agent.loop.memory.game.menu_exit_action = {"tool": "press_key", "key": "Space"}
        agent.step(make_obs(10.2, last_action={"tool": "skip", "dropped": "reload"}), TOOLS)
        self.assertIsNotNone(agent.loop.memory.game.menu_exit_action)

    def test_menu_exit_action_replayed_after_reload(self):
        agent = Agent()
        agent.step(make_obs(10.0), TOOLS)
        agent.loop.memory.game.menu_exit_action = {"tool": "press_key", "key": "Space"}
        action = agent.step(make_obs(10.2, last_action={"tool": "skip", "dropped": "relaunch"}), TOOLS)
        self.assertEqual((action.tool, action.params), ("press_key", {"key": "Space"}))


if __name__ == "__main__":
    unittest.main()
