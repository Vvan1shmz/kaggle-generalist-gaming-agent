"""Design-contract tests: they pin the approved play-loop design in docs/play-loop-design.md.

Changing an expected value here is a design change and needs Junjia's approval. Never loosen these to get green.
"""

import unittest

from agent import actions, memory, modes, review
from agent.modes import Mode, ModeSignals, decide_mode


class DesignContractTest(unittest.TestCase):
    def test_exactly_four_modes(self):
        self.assertEqual(
            {m.value for m in Mode}, {"start_menu", "explore", "score", "stuck"}
        )

    def test_eleven_official_tools(self):
        self.assertEqual(len(actions.ALL_TOOLS), 11)
        self.assertEqual(len(actions.MOUSE_TOOLS), 4)
        self.assertEqual(len(actions.KEYBOARD_TOOLS), 4)
        self.assertEqual(set(actions.PACING_TOOLS), {"wait", "sequence", "skip"})

    def test_program_commit_threshold(self):
        self.assertEqual(actions.PROGRAM_COMMIT_THRESHOLD_S, 0.25)

    def test_six_review_stages(self):
        self.assertEqual(len(review.STAGE_NAMES), 6)

    def test_memory_tier_sizes(self):
        self.assertEqual(memory.STEP_MEMORY_TICKS, 5)
        self.assertEqual(memory.META_PRIORS_PER_GENRE, 5)

    def test_micro_explore_window_is_two_to_three_seconds(self):
        self.assertGreaterEqual(modes.EXPLORE_WINDOW_S, 2.0)
        self.assertLessEqual(modes.EXPLORE_WINDOW_S, 3.0)

    def test_score_requires_goal_card_and_exploration(self):
        base = dict(in_menu=False, stalled_s=0.0)
        self.assertEqual(
            decide_mode(ModeSignals(goal_card_ready=False, explored_s=10.0, **base)),
            Mode.EXPLORE,
        )
        self.assertEqual(
            decide_mode(ModeSignals(goal_card_ready=True, explored_s=0.0, **base)),
            Mode.EXPLORE,
        )
        self.assertEqual(
            decide_mode(ModeSignals(goal_card_ready=True, explored_s=3.0, **base)),
            Mode.SCORE,
        )

    def test_menu_beats_everything(self):
        self.assertEqual(
            decide_mode(ModeSignals(in_menu=True, goal_card_ready=True, explored_s=9.0, stalled_s=9.0)),
            Mode.START_MENU,
        )

    def test_stuck_after_stall(self):
        sig = ModeSignals(in_menu=False, goal_card_ready=True, explored_s=9.0, stalled_s=modes.STUCK_AFTER_S)
        self.assertEqual(decide_mode(sig), Mode.STUCK)


if __name__ == "__main__":
    unittest.main()
