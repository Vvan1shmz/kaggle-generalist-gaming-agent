import unittest

from agent.memory import META_PRIORS_PER_GENRE, Memory
from agent.review import ReviewLedger


class MemoryTierTest(unittest.TestCase):
    def test_death_keeps_game_rules_but_clears_steps(self):
        mem = Memory()
        mem.game.menu_exit_action = {"tool": "press_key", "key": "Space"}
        mem.step.record({"tool": "skip"}, False)
        mem.on_death_or_reload()
        self.assertEqual(len(mem.step.ticks), 0)
        self.assertIsNotNone(mem.game.menu_exit_action)

    def test_new_game_clears_game_rules_but_keeps_meta(self):
        mem = Memory()
        mem.game.menu_exit_action = {"tool": "press_key", "key": "Space"}
        mem.meta.add_prior("grid", "single press, not hold")
        mem.on_new_game()
        self.assertIsNone(mem.game.menu_exit_action)
        self.assertEqual(mem.meta.priors["grid"], ["single press, not hold"])

    def test_step_memory_is_bounded(self):
        mem = Memory()
        for _ in range(20):
            mem.step.record({"tool": "skip"}, True)
        self.assertEqual(len(mem.step.ticks), 5)

    def test_stuck_counter(self):
        mem = Memory()
        mem.step.record({"tool": "skip"}, False)
        mem.step.record({"tool": "skip"}, False)
        self.assertEqual(mem.step.stuck_count, 2)
        mem.step.record({"tool": "skip"}, True)
        self.assertEqual(mem.step.stuck_count, 0)

    def test_meta_priors_capped_and_deduplicated(self):
        mem = Memory()
        for i in range(10):
            mem.meta.add_prior("shooter", f"prior {i}")
        self.assertEqual(len(mem.meta.priors["shooter"]), META_PRIORS_PER_GENRE)
        self.assertFalse(mem.meta.add_prior("shooter", "prior 0"))


class ReviewDisciplineTest(unittest.TestCase):
    def test_only_one_variable_in_trial(self):
        ledger = ReviewLedger()
        ledger.start_trial("skip_threshold")
        with self.assertRaises(RuntimeError):
            ledger.start_trial("explore_window")

    def test_trial_resolution(self):
        ledger = ReviewLedger()
        ledger.start_trial("skip_threshold")
        self.assertEqual(ledger.resolve_trial(solved=False), "rollback")
        ledger.start_trial("explore_window")
        self.assertEqual(ledger.resolve_trial(solved=True), "merge")

    def test_top_error_is_single_worst(self):
        ledger = ReviewLedger()
        ledger.record_error("decide_mode", "did not restart after death", severity=3)
        ledger.record_error("choose_action", "hold swallowed animation", severity=1)
        top = ledger.top_error()
        self.assertEqual(top.stage, "decide_mode")

    def test_unknown_stage_rejected(self):
        with self.assertRaises(ValueError):
            ReviewLedger().record_error("vibes", "x")

    def test_micro_review_cadence(self):
        ledger = ReviewLedger()
        self.assertFalse(ledger.micro_review_due(5.0, stuck=False))
        self.assertTrue(ledger.micro_review_due(12.0, stuck=False))
        self.assertTrue(ledger.micro_review_due(1.0, stuck=True))


if __name__ == "__main__":
    unittest.main()
