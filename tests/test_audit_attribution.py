"""F5: the control audit must not withdraw a genuine game that only reacts to input.

A turn-based game is static until an accepted input changes a handful of cells; a key that runs into a wall changes nothing;
the response may take 0.8 - 3 s, and the game may ignore every input for several seconds just after the launch. Everything the
screen does there is caused by the loop's own inputs (explore probes, SCORE programs, trial presses), so it must never count as
"the screen moves by itself" (agent/play_loop.py, AUDIT_*; helper in agent/audit.py). A menu region that animates by itself and
ignores input (F4) must still end unverified, after two failed control rounds, and the audit never presses Enter, Escape or a
click at the launch position into a verified game, never more than AUDIT_MAX_PRESSES times.
"""

from __future__ import annotations

import random
import unittest

from agent import play_loop
from agent.audit import FAIL, PASS, VOID, ControlRound
from agent.explore import Probe
from agent.play_loop import Mode
from tests.synthetic import H, W, Sim, living_game, noisy, pattern, rect
from tests.test_animated_menu import textured
from tests.test_block_menu_and_audit import block_cells, block_menu

TICKS = 600


def block_menu_after_launch(seed, share, period, images=None, settle_ticks=20):
    """A verified launch on a turn-based board, then the screen becomes the self-animating block menu (unresponsive).

    F31 arms the post-leave ban on the first leave, so a carousel that never verifies a launch is Escape-only and the
    control audit can never run on it pre-verification. The audit scenario is therefore reached the real-world way:
    a static turn-based board verifies the launch via control hits (and keeps the audit's quiet-tick sample honest —
    a constantly-moving living phase would trip the near-constant-motion keep rule), then the self-moving block
    appears while the launch is still provisional. Its static gaps (period ticks) exceed STUCK_AFTER_S, so the loop's
    STUCK pauses give the audit its quiet ticks.
    """
    game = TurnBasedGame(seed, latency=1)
    rng = random.Random(seed + 1000)
    base = textured(seed + 500)
    cells = block_cells(share)
    switched = []

    def scene(i, sim):
        if not switched and sim.loop._verified_launch:
            switched.append(i)
        if not switched:
            return game.scene(i, sim)
        grid = noisy(base, 0.002, rng)
        t = i - switched[0] - settle_ticks
        if t < 0:
            return grid
        step = t // period if images is None else (t // period) % images
        image = pattern(seed * 100 + step)
        for c in cells:
            grid[c] = image[c]
        return grid

    return Sim(scene, controls="Press Space to start. Arrow keys move.")


TICKS = 600
FORBIDDEN_KEYS = {"Enter", "Escape"}


def keys_of(action):
    tool = action.get("tool")
    if tool == "press_key":
        return [action.get("key")]
    if tool == "sequence":
        return [k for step in action.get("steps") or [] for k in step.get("keys") or []]
    return []


def program_seconds(action):
    if action.get("tool") == "sequence":
        return sum((step.get("duration_ms") or 0) / 1000.0 for step in action.get("steps") or [])
    if action.get("tool") == "press_key":
        return (action.get("hold_ms") or 50) / 1000.0
    return 0.0


class TurnBasedGame:
    """Menu until the first input; then a static board with a 4x4 sprite that steps on accepted keys, with walls.

    `accepts`: key -> (dx, dy). Presses are applied `latency` ticks after they were sent, in order; a press inside the
    `ignore` window (ticks since the launch) is dropped. A step into a wall changes nothing, so repeating one key stops
    changing the screen. Nothing else on the screen ever moves (only the sensor noise)."""

    ACCEPTS = {"ArrowLeft": (-4, 0), "ArrowRight": (4, 0), "ArrowUp": (0, -3), "ArrowDown": (0, 3), "Space": (0, 0)}

    def __init__(self, seed=1, accepts=None, latency=1, ignore=None, noise=0.002, wrap=False):
        self.rng = random.Random(seed)
        self.menu = textured(seed)
        self.board = pattern(seed + 77)
        self.accepts = dict(self.ACCEPTS if accepts is None else accepts)
        self.latency = latency
        self.ignore = ignore
        self.noise = noise
        self.wrap = wrap
        self.t0 = None
        self.sim: Sim | None = None

    def position(self, tick):
        x, y = 14, 6
        launch = self.t0 - 2
        for t, action in enumerate(self.sim.actions):
            if t <= launch or t > tick - self.latency:
                continue
            if self.ignore is not None and self.ignore[0] <= t - self.t0 < self.ignore[1]:
                continue
            for key in keys_of(action):
                dx, dy = self.accepts.get(key, (0, 0))
                if self.wrap:
                    x, y = (x + dx) % (W - 3), 1 + (y - 1 + dy) % (H - 5)
                else:
                    x, y = max(0, min(W - 4, x + dx)), max(1, min(H - 5, y + dy))
        return x, y

    def scene(self, i, sim):
        self.sim = sim
        if self.t0 is None and sim.input_ticks():
            self.t0 = sim.input_ticks()[0] + 2
        if self.t0 is None or i < self.t0:
            return noisy(self.menu, self.noise, self.rng)
        x, y = self.position(i)
        return rect(noisy(self.board, self.noise, self.rng), x, y, x + 4, y + 4, 250.0)


class SelfMovingGame(TurnBasedGame):
    """A responsive game that also moves by itself: a 5x3 sprite that jumps every `scroll` ticks and a corner clock that flips
    every `clock` ticks. `kind` "walls": the 4x4 player steps by the key and a step into a wall changes nothing; "toggle":
    every accepted press changes the board (a tile appears or disappears)."""

    KEYS = {"ArrowLeft": (-4, 0), "ArrowRight": (4, 0), "ArrowUp": (0, -3), "ArrowDown": (0, 3), "Space": (4, 0)}

    def __init__(self, seed=1, scroll=0, clock=0, kind="walls", **kwargs):
        kwargs.setdefault("accepts", self.KEYS)
        super().__init__(seed, **kwargs)
        self.scroll, self.clock, self.kind = scroll, clock, kind

    def accepted_presses(self, tick):
        count = 0
        for t, action in enumerate(self.sim.actions):
            if t <= self.t0 - 2 or t > tick - self.latency:
                continue
            if self.ignore is not None and self.ignore[0] <= t - self.t0 < self.ignore[1]:
                continue
            count += sum(1 for key in keys_of(action) if key in self.accepts)
        return count

    def scene(self, i, sim):
        self.sim = sim
        if self.t0 is None and sim.input_ticks():
            self.t0 = sim.input_ticks()[0] + 2
        if self.t0 is None or i < self.t0:
            return noisy(self.menu, self.noise, self.rng)
        grid = noisy(self.board, self.noise, self.rng)
        if self.kind == "toggle":
            n = self.accepted_presses(i)
            x, y = (n * 5) % (W - 3), 4 + (n // 6 * 4) % 10
            grid = rect(grid, x, y, x + 2, y + 2, 250.0 if n % 2 else 10.0)
        else:
            x, y = self.position(i)
            grid = rect(grid, x, y, x + 4, y + 4, 250.0)
        if self.scroll:
            ax = ((i - self.t0) // self.scroll * 2) % (W - 6)
            grid = rect(grid, ax, 14, ax + 5, 17, 30.0)
        if self.clock and ((i - self.t0) // self.clock) % 2 == 0:
            grid = rect(grid, W - 3, 0, W - 1, 1, 255.0)
        return grid


def run_game(game, ticks=TICKS, controls="Press Space to start. Arrow keys move."):
    """Run a game on the real loop with a realistic `program_left_s`; returns (sim, record of what the loop did)."""
    sim = Sim(game.scene, controls=controls)
    loop = sim.loop
    record = {
        "verified_at": None,
        "withdrawn": 0,
        "cleared": [],
        "audit_presses": [],
        "max_audit_presses": 0,
        "rounds": [],
        "starts": [],
    }
    verify, withdraw, clear, commit = loop._verify_launch, loop._withdraw_launch, loop._audit_clear, loop._commit_trial
    start_round, finish_round = loop._start_round, loop._finish_round

    def starting():
        record["starts"].append((len(sim.actions), loop._audit_quiet_ticks, loop._audit_fails))
        return start_round()

    def finishing():
        trial = loop._trial
        finish_round()
        if trial is not None:
            record["rounds"].append((len(sim.actions), trial.verdict, trial.hits, len(trial.presses), trial.delay))

    def verifying(*args, **kwargs):
        if record["verified_at"] is None:
            record["verified_at"] = len(sim.actions)
        return verify(*args, **kwargs)

    def withdrawing(*args, **kwargs):
        record["withdrawn"] += 1
        record["fails_at_withdrawal"] = getattr(loop, "_audit_fails", None)
        return withdraw(*args, **kwargs)

    def clearing(proven, *args, **kwargs):
        record["cleared"].append((proven, getattr(loop, "_audit_alive", None), getattr(loop, "_audit_quiet_ticks", None)))
        return clear(proven, *args, **kwargs)

    def committing(action):
        before = getattr(loop, "_audit_presses", 0)
        commit(action)
        if getattr(loop, "_audit_presses", 0) > before:
            record["audit_presses"].append(action)

    loop._verify_launch, loop._withdraw_launch, loop._audit_clear, loop._commit_trial = (
        verifying,
        withdrawing,
        clearing,
        committing,
    )
    loop._start_round, loop._finish_round = starting, finishing
    left = 0.0
    for _ in range(ticks):
        action = sim.step(program_left=round(left, 2))
        record["max_audit_presses"] = max(record["max_audit_presses"], getattr(loop, "_audit_presses", 0))
        left = max(0.0, left - 0.2)
        if action["tool"] != "skip":
            left = max(left, program_seconds(action))
    return sim, record


class StillPlayed:
    """After 120 s a genuine game must still be played, never relaunched, never fed a menu key."""

    def assertStillPlayed(self, sim, record, label):
        loop = sim.loop
        self.assertIsNotNone(record["verified_at"], f"{label}: the launch was never verified")
        self.assertEqual(record["withdrawn"], 0, f"{label}: the verified launch was withdrawn")
        self.assertTrue(loop._verified_launch, label)
        self.assertIsNotNone(loop.memory.game.menu_exit_action, label)
        self.assertNotIn(Mode.START_MENU.value, sim.modes[-100:], f"{label}: back in the menu")
        later = sim.actions[record["verified_at"] :]
        sent = [k for a in later for k in keys_of(a) if k in FORBIDDEN_KEYS]
        self.assertEqual(sent, [], f"{label}: menu keys pressed into the live game")
        self.assertEqual([a for a in later if a.get("tool") == "click"], [], f"{label}: clicks into the live game")
        self.assertEqual(
            [a for a in record["audit_presses"] if FORBIDDEN_KEYS & set(keys_of(a)) or a.get("tool") == "click"], []
        )


class FalseWithdrawalTest(StillPlayed, unittest.TestCase):
    """Static turn-based games (F5): everything the screen does is caused by the loop's own inputs."""

    def test_a_static_turn_based_game_with_walls(self):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                sim, record = run_game(TurnBasedGame(seed))
                self.assertStillPlayed(sim, record, f"seed {seed}")

    def test_response_latency_of_a_few_seconds(self):
        for latency in (4, 6, 8, 10, 15):
            for seed in (1, 2):
                with self.subTest(latency=latency, seed=seed):
                    sim, record = run_game(TurnBasedGame(seed, latency=latency))
                    self.assertStillPlayed(sim, record, f"latency {latency}")

    def test_an_input_ignoring_pause_shortly_after_the_launch(self):
        for start_s, length_s in ((2, 4), (5, 4), (3, 6), (5, 8), (2, 8)):
            for seed in (1, 2):
                with self.subTest(start_s=start_s, length_s=length_s, seed=seed):
                    ticks = (int(start_s * 5), int((start_s + length_s) * 5))
                    sim, record = run_game(TurnBasedGame(seed, ignore=ticks))
                    self.assertStillPlayed(sim, record, f"pause {start_s}+{length_s}")

    def test_latency_and_a_pause_together(self):
        for latency, start_s, length_s in ((6, 2, 4), (10, 5, 6), (15, 3, 4)):
            with self.subTest(latency=latency, start_s=start_s, length_s=length_s):
                ticks = (int(start_s * 5), int((start_s + length_s) * 5))
                sim, record = run_game(TurnBasedGame(1, latency=latency, ignore=ticks))
                self.assertStillPlayed(sim, record, f"latency {latency} pause {start_s}+{length_s}")

    def test_the_only_answered_key_is_not_the_launch_key(self):
        accepts = {"ArrowLeft": (-4, 0), "ArrowRight": (4, 0), "ArrowUp": (0, -3), "ArrowDown": (0, 3)}
        for latency in (1, 6):
            for seed in (1, 2):
                with self.subTest(latency=latency, seed=seed):
                    sim, record = run_game(TurnBasedGame(seed, accepts=accepts, latency=latency))
                    self.assertStillPlayed(sim, record, f"arrows only, latency {latency}")

    def test_a_game_that_answers_one_key_only(self):
        for key in ("ArrowRight", "ArrowDown"):
            for latency in (1,):
                with self.subTest(key=key, latency=latency):
                    step = (4, 0) if key == "ArrowRight" else (0, 3)
                    game = TurnBasedGame(1, accepts={key: step}, latency=latency, wrap=True)
                    sim, record = run_game(game, controls="Press Space to start. " + key + " moves.")
                    self.assertStillPlayed(sim, record, f"{key} only, latency {latency}")

    def test_a_game_without_modelled_program_time_is_kept_too(self):
        for latency in (1, 6, 15):
            with self.subTest(latency=latency):
                game = TurnBasedGame(1, latency=latency)
                sim = Sim(game.scene)
                verified = []
                original = sim.loop._verify_launch
                sim.loop._verify_launch = lambda: (verified.append(len(sim.actions)), original())[1]
                sim.run(TICKS)
                self.assertTrue(verified)
                self.assertTrue(sim.loop._verified_launch)
                self.assertNotIn(Mode.START_MENU.value, sim.modes[-100:])
                self.assertEqual([k for a in sim.actions[verified[0] :] for k in keys_of(a) if k in FORBIDDEN_KEYS], [])


class AttributionTest(unittest.TestCase):
    """Activity that follows the loop's own inputs is never counted as the screen moving by itself."""

    def test_a_static_game_shows_no_self_motion_on_quiet_ticks(self):
        for latency in (1, 6, 15):
            with self.subTest(latency=latency):
                sim, record = run_game(TurnBasedGame(1, latency=latency), ticks=300)
                self.assertTrue(record["cleared"], "the audit ended")
                for proven, alive, quiet in record["cleared"]:
                    self.assertLess(alive, play_loop.AUDIT_BURSTS, "no separate bursts that no press can explain")

    def test_the_audit_holds_input_so_that_quiet_ticks_exist(self):
        sim, record = run_game(TurnBasedGame(1, latency=6), ticks=300)
        verified = record["verified_at"]
        longest = run = 0
        for action in sim.actions[verified:]:
            run = run + 1 if action["tool"] == "skip" else 0
            longest = max(longest, run)
        self.assertGreater(longest, play_loop.AUDIT_ANSWER_TICKS, "a gap longer than the answer window follows the launch")

    def test_the_constants(self):
        self.assertEqual(play_loop.AUDIT_ANSWER_TICKS, 16)
        self.assertGreaterEqual(play_loop.AUDIT_ANSWER_TICKS * 0.2, 3.0, "latencies of 3 s are attributed")
        self.assertEqual(play_loop.AUDIT_FAILED_ROUNDS, 2)
        self.assertLessEqual(play_loop.AUDIT_TRIAL_DELAY_TICKS, play_loop.AUDIT_ANSWER_TICKS)
        self.assertGreaterEqual(play_loop.AUDIT_MAX_PRESSES, play_loop.AUDIT_FAILED_ROUNDS * (1 + play_loop.AUDIT_FOLLOWUPS))


class CarouselStillWithdrawnTest(unittest.TestCase):
    """F4 guards: a self-moving block that ignores input ends unverified, after two failed rounds, with few audit presses."""

    def run_menu(self, sim, ticks=600):
        record = {"withdrawn": 0, "fails": [], "presses": [], "max_presses": 0}
        loop = sim.loop
        withdraw, commit = loop._withdraw_launch, loop._commit_trial

        def withdrawing(*args, **kwargs):
            record["withdrawn"] += 1
            record["fails"].append(loop._audit_fails)
            return withdraw(*args, **kwargs)

        def committing(action):
            before = loop._audit_presses
            commit(action)
            if loop._audit_presses > before:
                record["presses"].append(action)

        loop._withdraw_launch, loop._commit_trial = withdrawing, committing
        for _ in range(ticks):
            sim.step()
            record["max_presses"] = max(record["max_presses"], loop._audit_presses)
        return record

    def test_a_carousel_that_never_verifies_is_escape_only_under_the_f31_arm(self):
        """The first leave arms the post-leave ban even though it reverts: no candidate plan walk, no audit, Escape only."""
        sim = block_menu(1, 0.3, 15)
        sim.run(300)
        loop = sim.loop
        self.assertTrue(loop._has_left_start_menu, "the reverted first leave still arms the ban")
        self.assertIsNone(loop.memory.game.menu_exit_action)
        first_leave = next((i for i, m in enumerate(sim.modes) if m != "start_menu"), None)
        self.assertIsNotNone(first_leave)
        later = [sim.actions[i] for i in sim.attempts() if i >= first_leave]
        self.assertTrue(later)
        # F32: Escape first, then the generic edge/button clicks — never the launch candidates.
        for a in later:
            if a == {"tool": "press_key", "key": "Escape"}:
                continue
            self.assertEqual(a.get("tool"), "click", a)
            self.assertNotEqual(
                (round(a.get("x", 0) / 1599, 2), round(a.get("y", 0) / 899, 2)), (0.5, 0.5), "never the centre click"
            )
            self.assertFalse(a.get("key") in ("Space", "Enter"), a)

    def test_a_carousel_is_withdrawn_only_after_two_failed_rounds(self):
        # Post-F31 the audit can only judge a post-verification carousel on its STUCK/cooldown quiet windows, which
        # need the static gaps between block swaps to exceed STUCK_AFTER_S (3 s): periods of 20 ticks (4 s gaps).
        for share, period, seed in ((0.2, 20, 1), (0.1, 20, 3), (0.3, 20, 1), (0.3, 24, 1)):
            with self.subTest(share=share, period=period):
                sim = block_menu_after_launch(seed, share, period)
                record = self.run_menu(sim)
                self.assertGreaterEqual(record["withdrawn"], 1)
                self.assertTrue(all(f >= play_loop.AUDIT_FAILED_ROUNDS for f in record["fails"]), record["fails"])
                self.assertFalse(sim.loop._verified_launch)

    def test_the_audit_never_presses_menu_keys_or_more_than_its_cap(self):
        for kind in ("new", "eight"):
            for share, period in ((0.1, 20), (0.3, 20), (0.2, 24)):
                with self.subTest(kind=kind, share=share, period=period):
                    sim = block_menu_after_launch(3, share, period, images=8 if kind == "eight" else None)
                    record = self.run_menu(sim)
                    self.assertLessEqual(record["max_presses"], play_loop.AUDIT_MAX_PRESSES)
                    for action in record["presses"]:
                        self.assertNotIn(action.get("tool"), ("click",), action)
                        self.assertFalse(FORBIDDEN_KEYS & set(keys_of(action)), action)
                    self.assertGreater(len(record["presses"]), 0, "the audit did press controls")

    def test_the_audit_presses_per_verified_launch_are_capped(self):
        sim = block_menu(3, 0.1, 6, images=8)
        loop = sim.loop
        begun = []
        original = loop._begin_audit

        def beginning(tentative, carried=None, replay=True):
            begun.append(len(sim.actions))
            return original(tentative, carried, replay)

        loop._begin_audit = beginning
        record = self.run_menu(sim)
        self.assertGreaterEqual(len(begun), 2, "the audit was interrupted and resumed by a return to the menu")
        self.assertLessEqual(record["max_presses"], play_loop.AUDIT_MAX_PRESSES)

    def test_no_label_to_press_means_no_trial_and_no_withdrawal(self):
        rng = random.Random(7)
        base = textured(7)
        cells = block_cells(0.1)

        def scene(i, sim):
            grid = noisy(base, 0.002, rng)
            image = pattern(700 + i // 12)
            first = sim.first_input()
            if first is not None and i >= first + 2:
                grid = noisy([min(255.0, c + 12.0) for c in base], 0.002, rng)
            for c in cells:
                grid[c] = image[c]
            return grid

        sim = Sim(scene, controls="Click to start", description="")
        record = self.run_menu(sim, ticks=500)
        loop = sim.loop
        launch = loop.memory.game.menu_exit_action or {}
        self.assertEqual(record["presses"], [], "a click at the launch position is never an audit press")
        if launch.get("tool") == "click":
            self.assertEqual(record["withdrawn"], 0, "no label, no withdrawal on trial evidence")

    def test_labels_exclude_enter_escape_and_the_launch_click(self):
        sim = block_menu(1, 0.1, 12)
        for _ in range(400):
            sim.step()
            if sim.loop._audit is not None:
                break
        loop = sim.loop
        self.assertIsNotNone(loop._audit)
        loop._audit_actions.update(
            {
                "Enter": {"tool": "press_key", "key": "Enter"},
                "Escape": {"tool": "press_key", "key": "Escape"},
                "ArrowLeft": {"tool": "press_key", "key": "ArrowLeft"},
                "click@0.50,0.50": {"tool": "click", "x": 800, "y": 450},
            }
        )
        loop._probes = [Probe("Return", {"tool": "press_key", "key": "Return"})] + list(loop._probes)
        labels = [p.label for p in loop._audit_probes()]
        self.assertIn("ArrowLeft", labels)
        for banned in ("Enter", "Escape", "Return"):
            self.assertNotIn(banned, labels)
        self.assertLessEqual(len(labels), play_loop.AUDIT_MAX_LABELS)


class SelfMovingGameTest(StillPlayed, unittest.TestCase):
    """F6/F7/F9: a responsive game that also moves by itself (a jumping sprite, a clock) is judgeable, so trials really run."""

    def test_a_sprite_that_jumps_every_few_ticks_does_not_withdraw_a_responsive_game(self):
        for scroll in (3, 4, 5, 6):
            for latency in (1, 4):
                for seed in (1, 2):
                    with self.subTest(scroll=scroll, latency=latency, seed=seed):
                        sim, record = run_game(SelfMovingGame(seed, scroll=scroll, kind="toggle", latency=latency))
                        self.assertStillPlayed(sim, record, f"scroll {scroll} latency {latency}")

    def test_presses_absorbed_by_walls_do_not_withdraw_a_self_moving_game(self):
        for kwargs in (
            dict(latency=4, scroll=12),
            dict(latency=1, clock=5),
            dict(latency=1, clock=10),
            dict(latency=8, clock=10),
            dict(latency=1, scroll=7),
            dict(latency=4, scroll=7),
        ):
            for seed in (1, 2, 3):
                with self.subTest(seed=seed, **kwargs):
                    sim, record = run_game(SelfMovingGame(seed, **kwargs))
                    self.assertStillPlayed(sim, record, str(kwargs))

    def test_latency_one_to_eight_with_a_sprite_and_a_clock(self):
        for latency in (1, 4, 8):
            for seed in (1, 2):
                with self.subTest(latency=latency, seed=seed):
                    sim, record = run_game(SelfMovingGame(seed, scroll=12, clock=10, kind="toggle", latency=latency))
                    self.assertStillPlayed(sim, record, f"sprite+clock latency {latency}")

    def test_an_input_ignoring_pause_with_a_self_moving_screen(self):
        for start_s, length_s in ((2, 4), (3, 8), (5, 10)):
            for seed in (1, 2):
                with self.subTest(start_s=start_s, length_s=length_s, seed=seed):
                    ticks = (int(start_s * 5), int((start_s + length_s) * 5))
                    sim, record = run_game(SelfMovingGame(seed, scroll=12, kind="toggle", latency=2, ignore=ticks))
                    self.assertStillPlayed(sim, record, f"pause {start_s}+{length_s}")

    def test_the_answer_window_follows_the_measured_latency(self):
        for latency in (4, 6, 8):
            with self.subTest(latency=latency):
                sim, record = run_game(SelfMovingGame(1, scroll=12, kind="toggle", latency=latency))
                passed = [r for r in record["rounds"] if r[1] == PASS]
                self.assertTrue(passed, f"a round ran and proved the controls: {record['rounds']}")
                self.assertEqual(passed[0][4], latency, "the measured delay is the game's latency")

    def test_the_share_of_the_screen_is_not_estimated_from_a_short_sample(self):
        for kwargs in (dict(scroll=6, kind="toggle"), dict(scroll=12, latency=4), dict(clock=5, latency=1)):
            with self.subTest(**kwargs):
                sim, record = run_game(SelfMovingGame(3, **kwargs))
                self.assertTrue(record["starts"], "a round was started")
                for tick, quiet, fails in record["starts"]:
                    self.assertGreaterEqual(quiet, 30, "at least 30 quiet ticks before the first press")

    def test_a_screen_too_busy_to_judge_ends_void_and_keeps_the_launch(self):
        sim, record = run_game(SelfMovingGame(1, scroll=3, kind="toggle", latency=1))
        self.assertStillPlayed(sim, record, "scroll 3")
        self.assertEqual([r for r in record["rounds"] if r[1] == FAIL], [])


class IndependentRoundsTest(unittest.TestCase):
    """Two trials are two measurements: the second has its own lead press and starts after a fresh quiet gap."""

    def test_the_second_failed_round_starts_after_a_gap_with_its_own_lead(self):
        for share, period, seed in ((0.2, 20, 1), (0.1, 20, 3), (0.3, 20, 1)):
            with self.subTest(share=share, period=period):
                sim = block_menu_after_launch(seed, share, period)
                loop = sim.loop
                events = []
                start, finish = loop._start_round, loop._finish_round

                def starting():
                    start()
                    if loop._trial is not None:
                        events.append(("start", len(sim.actions), loop._trial))

                def finishing():
                    trial = loop._trial
                    finish()
                    events.append(("end", len(sim.actions), trial))

                loop._start_round, loop._finish_round = starting, finishing
                sim.run(600)
                starts = [e for e in events if e[0] == "start"]
                self.assertTrue(starts)
                for kind, tick, trial in starts:
                    self.assertIsNone(trial.delay if not trial.presses else None, "the round measures its own delay")
                    self.assertTrue(trial._lead, "every round has a lead press of its own")
                for (k1, t1, _), (k2, t2, _) in zip(events, events[1:]):
                    if k1 == "end" and k2 == "start":
                        self.assertGreaterEqual(t2 - t1, 3, "a fresh quiet gap separates two rounds")

    def test_the_audit_keeps_its_failed_rounds_across_a_menu_return_and_a_new_verification(self):
        sim = block_menu(1, 0.1, 15, images=8)
        loop = sim.loop
        begun = []
        original = loop._begin_audit

        restored = []

        def beginning(tentative, carried=None, replay=True):
            begun.append((carried, replay))
            result = original(tentative, carried, replay)
            if carried is not None:
                restored.append((carried[6], carried[7], loop._audit_fails, loop._audit_presses))
            return result

        loop._begin_audit = beginning
        withdrawn = []
        withdraw = loop._withdraw_launch
        loop._withdraw_launch = lambda: (withdrawn.append(loop._audit_fails), withdraw())[1]
        sim.run(600)
        carried = [c for c, _ in begun if c is not None]
        self.assertTrue(carried, "the second verification inherits the interrupted audit")
        self.assertTrue(any(c[6] >= 1 or c[7] > 0 for c in carried), "failed rounds or presses are carried")
        self.assertTrue(restored)
        for fails, presses, now_fails, now_presses in restored:
            self.assertEqual((fails, presses), (now_fails, now_presses), "the new audit starts with what was carried")
        self.assertTrue(withdrawn and all(f >= 2 for f in withdrawn), withdrawn)
        self.assertFalse(loop._verified_launch, "the periodic carousel is withdrawn although every audit was interrupted")


class PressCapTest(unittest.TestCase):
    def test_the_cap_ends_the_audit_before_a_round_that_would_exceed_it(self):
        sim, _ = None, None
        game = SelfMovingGame(1, scroll=6, kind="toggle")
        sim = Sim(game.scene, controls="Press Space to start. Arrow keys move.")
        loop = sim.loop
        start = loop._start_round
        seen = []

        def starting():
            loop._audit_presses = 29
            start()
            seen.append((loop._trial is None, loop._audit is None))

        loop._start_round = starting
        left = 0.0
        for _ in range(300):
            action = sim.step(program_left=round(left, 2))
            left = max(0.0, left - 0.2)
            if action["tool"] != "skip":
                left = max(left, program_seconds(action))
        self.assertTrue(seen)
        self.assertEqual(seen[0], (True, True), "no round starts and the audit ends when the next round could exceed the cap")
        self.assertTrue(sim.loop._verified_launch, "the launch is kept")

    def test_the_constants_bound_the_presses(self):
        self.assertLessEqual(play_loop.AUDIT_MAX_PRESSES, 40)
        self.assertGreaterEqual(play_loop.AUDIT_MAX_PRESSES, 2 * (1 + play_loop.AUDIT_FOLLOWUPS_MAX))

    def test_interrupted_carousel_audits_stay_below_the_cap(self):
        for images in (None, 8):
            for share, period in ((0.1, 15), (0.2, 12), (0.3, 6)):
                with self.subTest(images=images, share=share, period=period):
                    sim = block_menu(1, share, period, images=images)
                    loop = sim.loop
                    most = 0
                    for _ in range(600):
                        sim.step()
                        most = max(most, loop._audit_presses)
                    self.assertLessEqual(most, 32)


class UnreliableFramesTest(unittest.TestCase):
    """F8: unreliable frames after the verification neither hold the input forever nor leave the audit open."""

    def run_unreliable(self, start, stop, ticks=900):
        game = SelfMovingGame(1, kind="toggle")
        flag = {"bad": False}
        ref = {}

        def decoder(data):
            return None if flag["bad"] else ref["bank"]._grids.get(data)

        loop = play_loop.PlayLoop(decoder=decoder)
        sim = Sim(game.scene, controls="Press Space to start. Arrow keys move.", loop=loop)
        ref["bank"] = sim.bank
        left = 0.0
        for i in range(ticks):
            flag["bad"] = start <= i < stop
            action = sim.step(program_left=round(left, 2))
            left = max(0.0, left - 0.2)
            if action["tool"] != "skip":
                left = max(left, program_seconds(action))
        return sim, loop

    def test_a_long_unreliable_stretch_does_not_hold_the_input_forever(self):
        sim, loop = self.run_unreliable(24, 900)
        sent = [a for a in sim.actions[300:] if a["tool"] != "skip"]
        self.assertGreater(len(sent), 100, "the loop keeps playing")
        self.assertIsNone(loop._audit, "the audit ended (the launch is kept)")
        self.assertTrue(loop._verified_launch)

    def test_the_hold_is_bounded_by_the_audit_window(self):
        for start, stop in ((24, 900), (24, 300), (60, 200)):
            with self.subTest(start=start, stop=stop):
                sim, loop = self.run_unreliable(start, stop)
                longest = run = 0
                for action in sim.actions:
                    run = run + 1 if action["tool"] == "skip" else 0
                    longest = max(longest, run)
                self.assertLessEqual(longest * 0.2, 20.0, "no hold longer than AUDIT_WINDOW_S")

    def test_the_input_is_not_held_while_the_last_ticks_were_unreliable(self):
        sim, loop = self.run_unreliable(10**6, 10**6, ticks=60)
        self.assertIsNotNone(loop._audit)
        loop._audit_launch_s = loop._now_s - 100.0
        loop._audit_since_unreliable = 1
        self.assertFalse(loop._audit_holding())
        loop._audit_since_unreliable = 10
        self.assertTrue(loop._audit_holding())


class ControlRoundTest(unittest.TestCase):
    """The pure round (agent/audit.py): lead press, jittered follow-ups, answer at the measured delay."""

    PROBES = [
        Probe("ArrowLeft", {"tool": "press_key", "key": "ArrowLeft"}),
        Probe("Space", {"tool": "press_key", "key": "Space"}),
    ]

    def play(self, screen, followups=4, delay=None, event_rate=0.0, null=0.0, reliable=lambda t: True, limit=200, pass_hits=4):
        """`screen(press_ticks, tick)` says whether the screen is active at `tick` given the press ticks so far."""
        round_ = ControlRound(self.PROBES, followups, 8, pass_hits, (0, 2, 1, 3), null, event_rate, delay=delay)
        pressed: list[int] = []
        for tick in range(1, limit):
            round_.observe(screen(pressed, tick), reliable(tick))
            if round_.done:
                break
            if round_.peek() is not None:
                round_.commit()
                pressed.append(tick)
        return round_, pressed

    def test_a_consistent_response_delay_passes_whatever_the_delay(self):
        for latency in (1, 3, 6, 8):
            with self.subTest(latency=latency):
                round_, pressed = self.play(lambda p, t, d=latency: any(t - x == d for x in p))
                self.assertEqual(round_.verdict, PASS)
                self.assertEqual(round_.delay, latency)
                self.assertEqual(len(pressed), 5)

    def test_a_screen_that_ignores_the_presses_fails_without_pressing_everything(self):
        round_, pressed = self.play(lambda p, t: t in (7, 19, 31, 43))
        self.assertEqual(round_.verdict, FAIL)
        self.assertLessEqual(len(pressed), 5)

    def test_presses_never_overlap_their_answer_windows(self):
        round_, pressed = self.play(lambda p, t: any(t - x == 4 for x in p))
        gaps = [b - a for a, b in zip(pressed, pressed[1:])]
        self.assertTrue(all(g >= 3 for g in gaps), gaps)
        self.assertGreater(len(set(gaps)), 1, "the spacing is not periodic")

    def test_an_unreliable_tick_voids_the_round(self):
        round_, _ = self.play(lambda p, t: any(t - x == 1 for x in p), reliable=lambda t: t != 6)
        self.assertEqual(round_.verdict, VOID)

    def test_a_frozen_screen_is_void_not_a_failure(self):
        round_, _ = self.play(lambda p, t: False, event_rate=0.5)
        self.assertEqual(round_.verdict, VOID)
        round_, _ = self.play(lambda p, t: False, event_rate=0.0)
        self.assertEqual(round_.verdict, FAIL)

    def test_a_known_delay_skips_the_lead_press(self):
        round_, pressed = self.play(lambda p, t: any(t - x == 5 for x in p), delay=5)
        self.assertEqual(round_.verdict, PASS)
        self.assertEqual(len(pressed), 4)

    def test_a_round_that_cannot_pass_even_with_every_hit_is_void_before_any_press(self):
        round_, pressed = self.play(lambda p, t: t % 3 == 0, null=0.9)
        self.assertEqual(round_.verdict, VOID)
        self.assertFalse(round_.can_pass)
        self.assertEqual(pressed, [], "nothing is pressed into a screen that cannot be judged")

    def test_coincidences_the_screen_predicts_do_not_pass(self):
        round_, _ = self.play(
            lambda p, t: any(t - x == 2 for k, x in enumerate(p) if k in (0, 1, 3, 5)), followups=6, null=0.4, pass_hits=4
        )
        self.assertEqual(round_.hits, 3)
        self.assertEqual(round_.verdict, FAIL)

    def test_three_of_four_answers_pass_a_quiet_screen(self):
        presses = []

        def screen(pressed, tick):
            presses[:] = pressed
            return any(tick - x == 2 for k, x in enumerate(pressed) if k != 3)

        round_, pressed = self.play(screen, null=0.05, pass_hits=3)
        self.assertEqual(round_.verdict, PASS)
        self.assertEqual(round_.hits, 3)

    def test_one_or_two_answers_above_chance_are_void_not_a_failure(self):
        for answered, expected in (((0, 1, 2), VOID), ((0, 1), FAIL)):
            with self.subTest(answered=answered):
                round_, _ = self.play(
                    lambda p, t, a=answered: any(t - x == 2 for k, x in enumerate(p) if k in a),
                    followups=6, null=0.05, pass_hits=4,
                )
                self.assertEqual(round_.verdict, expected)

    def test_a_zero_answer_fails_even_on_a_busy_screen(self):
        round_, _ = self.play(lambda p, t: False, followups=6, null=0.4, pass_hits=4)
        self.assertEqual(round_.verdict, FAIL)

    def test_the_labels_alternate(self):
        round_, _ = self.play(lambda p, t: any(t - x == 2 for x in p))
        self.assertEqual([p.label for p in round_.presses], ["ArrowLeft", "Space", "ArrowLeft", "Space", "ArrowLeft"])


def animated_menu(seed, share, period, ticker=0, cursor=False):
    """A menu that ignores input: a block that shows another image every `period` ticks, optionally a one-row ticker that
    scrolls every `ticker` ticks and a 2x2 cursor that blinks every 3 ticks (a window of any press then shows activity)."""
    rng = random.Random(seed)
    base = textured(seed + 500)
    cells = block_cells(share)

    def scene(i, sim):
        grid = noisy(base, 0.002, rng)
        image = pattern(seed * 100 + i // period)
        for c in cells:
            grid[c] = image[c]
        if ticker:
            for x in range(W):
                grid[x] = 40.0 + 180.0 * (((x + i // ticker) % 5) == 0)
        if cursor and (i // 3) % 2 == 0:
            for c in (W * 15 + 3, W * 15 + 4, W * 16 + 3, W * 16 + 4):
                grid[c] = 255.0
        return grid

    return Sim(scene)


def capture_rounds(sim):
    """Every round the loop starts, with what it knew then: (round, independent null estimate, measured window share)."""
    loop = sim.loop
    start = loop._start_round
    got = []

    def starting():
        quiet = loop._audit_quiet_ticks
        share = loop._audit_quiet_active / quiet if quiet else 0.0
        before = (1.0 - (1.0 - share) ** 3, loop._audit_window_share())
        start()
        if loop._trial is not None:
            got.append((loop._trial, *before))

    loop._start_round = starting
    return got


class SelfAnimatingMenuTest(unittest.TestCase):
    """F11: a menu that animates by itself and ignores input stays unverified even when every press window shows activity."""

    def withdrawn_after(self, sim, ticks=600):
        record = {"withdrawn": 0, "verified": 0}
        loop = sim.loop
        withdraw, verify = loop._withdraw_launch, loop._verify_launch

        def withdrawing(*args, **kwargs):
            record["withdrawn"] += 1
            return withdraw(*args, **kwargs)

        def verifying(*args, **kwargs):
            record["verified"] += 1
            return verify(*args, **kwargs)

        loop._withdraw_launch, loop._verify_launch = withdrawing, verifying
        sim.run(ticks)
        return record

    def test_a_blinking_cursor_does_not_keep_a_false_launch(self):
        for share, period in ((0.1, 12), (0.2, 12), (0.3, 15), (0.1, 6), (0.2, 6)):
            for seed in (1, 2):
                with self.subTest(share=share, period=period, seed=seed):
                    sim = animated_menu(seed, share, period, cursor=True)
                    rounds = capture_rounds(sim)
                    record = self.withdrawn_after(sim)
                    self.assertGreaterEqual(record["withdrawn"], 1)
                    self.assertFalse(sim.loop._verified_launch)
                    self.assertTrue(any(trial.footprint for trial, _, _ in rounds), "judged by footprint")
                    self.assertTrue(all(trial.verdict == FAIL for trial, _, _ in rounds[:2]), [t.verdict for t, _, _ in rounds])

    def test_a_ticker_that_repeats_every_few_ticks_does_not_pass_a_round_by_coincidence(self):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                sim = animated_menu(seed, 0.1, 12, ticker=4)
                record = self.withdrawn_after(sim)
                self.assertGreaterEqual(record["withdrawn"], 1)
                self.assertFalse(sim.loop._verified_launch)

    def test_every_window_busy_by_itself_is_judged_by_the_cells_that_move(self):
        sim = animated_menu(1, 0.1, 12, cursor=True)
        rounds = capture_rounds(sim)
        sim.run(300)
        first = rounds[0][0]
        self.assertTrue(first.footprint)
        self.assertGreater(rounds[0][2], 0.9, "the cursor fills every 3-tick window")
        self.assertLess(first.null_hit_prob, 0.5, "the cells that move by themselves are known by then")
        self.assertTrue(first.can_pass)

    def test_a_sprite_that_scrolls_every_few_ticks_passes_by_the_cells_the_player_changes(self):
        for seed in (1, 2):
            with self.subTest(seed=seed):
                game = SelfMovingGame(seed, scroll=6, kind="toggle", latency=1)
                sim = Sim(game.scene, controls="Press Space to start. Arrow keys move.")
                game.sim = sim
                rounds = capture_rounds(sim)
                left = 0.0
                for _ in range(400):
                    action = sim.step(program_left=round(left, 2))
                    left = max(0.0, left - 0.2)
                    if action["tool"] != "skip":
                        left = max(left, program_seconds(action))
                self.assertTrue(sim.loop._verified_launch)
                self.assertIn(PASS, [trial.verdict for trial, _, _ in rounds])
                self.assertTrue(all(trial.footprint for trial, _, _ in rounds), "every window is busy: judged by footprint")

    def test_the_cells_that_moved_by_themselves_are_carried_across_a_menu_return(self):
        sim = block_menu(1, 0.1, 15, images=8)
        loop = sim.loop
        restored = []
        original = loop._begin_audit

        def beginning(tentative, carried=None, replay=True):
            result = original(tentative, carried, replay)
            if carried is not None:
                restored.append((set(carried[11]), list(carried[12]), set(loop._audit_self_cells), list(loop._audit_novel_log)))
            return result

        loop._begin_audit = beginning
        sim.run(600)
        self.assertTrue(restored)
        for cells, novel, now_cells, now_novel in restored:
            self.assertEqual(cells, now_cells)
            self.assertEqual(novel, now_novel)
        self.assertTrue(any(cells for cells, _, _, _ in restored), "the block's cells were seen moving before the return")


class RoundParametersTest(unittest.TestCase):
    """F12: what the loop builds a round from (pass bar, follow-ups, null rate) is pinned by behaviour, not only by constants."""

    PROBES = ControlRoundTest.PROBES

    def loop_round(self, null, footprint=False):
        sim = Sim(lambda i, s: [100.0] * (W * H))
        loop = sim.loop
        loop._audit_alive, loop._audit_quiet_ticks = 6, 60
        return loop, loop._make_round(self.PROBES, null, footprint)

    def play(self, round_, answered):
        pressed: list[int] = []
        for tick in range(1, 200):
            round_.observe(any(tick - x == 2 for k, x in enumerate(pressed) if k in answered), True, False)
            if round_.done:
                break
            if round_.peek() is not None:
                round_.commit()
                pressed.append(tick)
        return round_

    def test_a_quiet_screen_is_four_presses_and_three_must_be_answered(self):
        _, round_ = self.loop_round(0.0)
        self.assertEqual((round_.followups, round_.pass_hits), (4, 3))
        passed = self.play(round_, {0, 1, 2, 3})
        self.assertEqual((passed.verdict, passed.hits), (PASS, 3))

    def test_two_of_four_answers_on_a_quiet_screen_are_void(self):
        two = self.play(self.loop_round(0.0)[1], {0, 1, 2})
        self.assertEqual((two.verdict, two.hits), (VOID, 2))

    def test_a_busy_screen_gets_more_presses_up_to_ten(self):
        for null, expected in ((0.3, 6), (0.5, 6), (0.7, 10), (0.69, 10)):
            with self.subTest(null=null):
                _, round_ = self.loop_round(null)
                self.assertEqual(round_.followups, expected)
                self.assertEqual(round_.pass_hits, play_loop.AUDIT_ROUND_PASS_BUSY)
        self.assertGreater(play_loop.AUDIT_FOLLOWUPS_MAX, play_loop.AUDIT_FOLLOWUPS_BUSY)

    def test_a_screen_that_cannot_be_judged_gets_no_round(self):
        for footprint in (False, True):
            _, round_ = self.loop_round(0.95, footprint)
            self.assertIsNone(round_)

    def test_periodic_activity_is_judged_by_the_measured_share_of_busy_windows(self):
        sim = Sim(lambda i, s: [100.0] * (W * H), controls="Press Space to start. Arrow keys move.")
        loop = sim.loop
        loop._audit_quiet_log = [True, False, False] * 30
        loop._audit_quiet_ticks, loop._audit_quiet_active, loop._audit_alive = 90, 30, 30
        self.assertAlmostEqual(loop._audit_window_share(), 1.0)
        loop._audit_actions = {"Space": {"tool": "press_key", "key": "Space"}}
        loop._start_round()
        self.assertIsNone(loop._trial, "every window is busy: independent ticks of this share (0.7) would still allow a round")

    def test_a_sparse_screen_is_judged_by_the_independent_estimate(self):
        sim = Sim(lambda i, s: [100.0] * (W * H), controls="Press Space to start. Arrow keys move.")
        loop = sim.loop
        loop._audit_quiet_log = ([True] + [False] * 19) * 3
        loop._audit_quiet_ticks, loop._audit_quiet_active, loop._audit_alive = 60, 3, 3
        loop._audit_actions = {"Space": {"tool": "press_key", "key": "Space"}}
        loop._start_round()
        self.assertIsNotNone(loop._trial)
        self.assertEqual((loop._trial.followups, loop._trial.pass_hits), (4, 3))

    def test_a_footprint_round_that_cannot_pass_falls_back_to_the_activity_round(self):
        sim = Sim(lambda i, s: [100.0] * (W * H), controls="Press Space to start. Arrow keys move.")
        loop = sim.loop
        loop._audit_quiet_log = ([True] + [False] * 4) * 12
        loop._audit_quiet_ticks, loop._audit_quiet_active, loop._audit_alive = 60, 12, 12
        loop._audit_self_cells = {5, 6}
        loop._audit_novel_log = [True] * 60
        loop._audit_prev_thumb = [100.0] * (W * H)
        loop._audit_actions = {"Space": {"tool": "press_key", "key": "Space"}}
        loop._start_round()
        self.assertIsNotNone(loop._trial, "the new cells keep appearing, the activity round is still possible")
        self.assertFalse(loop._trial.footprint)

    def test_a_busy_screen_with_known_cells_is_judged_by_footprint(self):
        sim = Sim(lambda i, s: [100.0] * (W * H), controls="Press Space to start. Arrow keys move.")
        loop = sim.loop
        loop._audit_quiet_log = ([True] + [False] * 4) * 12
        loop._audit_quiet_ticks, loop._audit_quiet_active, loop._audit_alive = 60, 12, 12
        loop._audit_self_cells = {5, 6}
        loop._audit_novel_log = [False] * 60
        loop._audit_prev_thumb = [100.0] * (W * H)
        loop._audit_actions = {"Space": {"tool": "press_key", "key": "Space"}}
        loop._start_round()
        self.assertTrue(loop._trial.footprint)
        self.assertEqual((loop._trial.followups, loop._trial.pass_hits), (4, 3))

    def test_the_second_round_presses_another_label_first(self):
        sim = block_menu(1, 0.1, 20)
        rounds = capture_rounds(sim)
        sim.run(600)
        self.assertGreaterEqual(len(rounds), 2)
        first, second = rounds[0][0], rounds[1][0]
        self.assertGreaterEqual(len({p.label for p in first.probes}), 2)
        self.assertNotEqual(first.probes[0].label, second.probes[0].label)
        self.assertNotEqual(first.presses[0].label, second.presses[0].label)


class FootprintRoundTest(unittest.TestCase):
    """The pure round judged by `fresh` activity (cells the screen never moved by itself on)."""

    PROBES = ControlRoundTest.PROBES

    def play(self, screen, followups=4, event_rate=0.3, null=0.0, pass_hits=3, limit=200):
        round_ = ControlRound(self.PROBES, followups, 8, pass_hits, (0, 2, 1, 3), null, event_rate, footprint=True)
        pressed: list[int] = []
        for tick in range(1, limit):
            active, fresh = screen(pressed, tick)
            round_.observe(active, True, fresh)
            if round_.done:
                break
            if round_.peek() is not None:
                round_.commit()
                pressed.append(tick)
        return round_, pressed

    def test_a_screen_that_blinks_by_itself_and_ignores_the_presses_fails(self):
        round_, _ = self.play(lambda p, t: (t % 3 == 0, False))
        self.assertEqual(round_.verdict, FAIL)

    def test_the_delay_and_the_hits_come_from_the_fresh_cells_not_from_the_blinking(self):
        round_, pressed = self.play(lambda p, t: (t % 3 == 0 or any(t - x == 5 for x in p), any(t - x == 5 for x in p)))
        self.assertEqual(round_.verdict, PASS)
        self.assertEqual(round_.delay, 5)
        self.assertEqual(len(pressed), 5)

    def test_activity_on_cells_the_screen_already_moved_on_is_no_answer(self):
        round_, _ = self.play(lambda p, t: (any(t - x == 4 for x in p), False))
        self.assertEqual(round_.verdict, FAIL)

    def test_a_frozen_screen_is_void_whatever_the_cells_say(self):
        round_, _ = self.play(lambda p, t: (False, False))
        self.assertEqual(round_.verdict, VOID)
        round_, _ = self.play(lambda p, t: (False, False), event_rate=0.0)
        self.assertEqual(round_.verdict, FAIL)

    def test_the_footprint_flag_is_off_by_default(self):
        round_ = ControlRound(self.PROBES, 4, 8, 3, (0,), 0.0, 0.0)
        self.assertFalse(round_.footprint)
        round_.observe(True, True, False)
        round_.peek()
        round_.commit()
        round_.observe(True, True, False)
        self.assertEqual(round_.delay, 1, "without the flag, activity alone is the answer")


def hover_menu(seed, period):
    """A menu that ignores input: a 3x3 highlight jumps among 6 slots every `period` ticks and follows nothing (the next slot
    equals the current one one time in six, so a stretch of quiet ticks may show no jump at all)."""
    rng = random.Random(seed * 7 + 1)
    base = textured(seed + 500)

    def scene(i, sim):
        grid = noisy(base, 0.002, rng)
        x0 = 2 + random.Random(seed * 1000 + i // period).randrange(6) * 5
        for y in range(10, 13):
            for x in range(x0, x0 + 3):
                grid[y * W + x] = 255.0
        return grid

    return Sim(scene)


class FalseLaunchChainTest(unittest.TestCase):
    """F14: the evidence of an audit belongs to the page, not to the label that happened to be verified last."""

    CASES = ((15, 2), (18, 5), (12, 29), (20, 4), (15, 9))

    def test_a_hover_menu_that_follows_nothing_ends_unverified(self):
        for period, seed in self.CASES:
            with self.subTest(period=period, seed=seed):
                sim = hover_menu(seed, period)
                sim.run(600)
                self.assertFalse(sim.loop._verified_launch)

    def test_a_withdrawal_also_condemns_the_earlier_launches_whose_evidence_it_inherited(self):
        for period, seed in ((15, 2), (12, 29)):
            with self.subTest(period=period, seed=seed):
                sim = hover_menu(seed, period)
                loop = sim.loop
                seen = []
                withdraw = loop._withdraw_launch

                def withdrawing():
                    seen.append([loop._label(a) for a in loop._audit_chain])
                    return withdraw()

                loop._withdraw_launch = withdrawing
                sim.run(600)
                self.assertTrue(seen and seen[0], "the withdrawn audit had inherited an earlier launch")
                for labels in seen:
                    for label in labels:
                        self.assertIn(label, loop.memory.game.bad_keys)
                exit_action = loop.memory.game.menu_exit_action
                self.assertTrue(exit_action is None or loop._label(exit_action) not in seen[-1], "no replay of a condemned launch")

    def test_the_chain_is_carried_across_a_menu_return_and_empty_for_a_new_audit(self):
        sim = hover_menu(2, 15)
        loop = sim.loop
        begun = []
        original = loop._begin_audit

        def beginning(tentative, carried=None, replay=True):
            result = original(tentative, carried, replay)
            begun.append((None if carried is None else list(carried[13]), list(loop._audit_chain)))
            return result

        loop._begin_audit = beginning
        sim.run(600)
        self.assertTrue(begun)
        self.assertTrue(any(carried for carried, _ in begun), "an audit was resumed with a chain")
        for carried, now in begun:
            self.assertEqual(now, [] if carried is None else carried)


class AuditStateTest(unittest.TestCase):
    """F16: a new audit starts empty, the novelty window is the last AUDIT_NOVEL_TICKS quiet ticks, the window ends the hold."""

    def fresh_loop(self):
        return Sim(lambda i, s: [100.0] * (W * H), controls="Press Space to start. Arrow keys move.").loop

    def test_a_new_audit_starts_with_an_empty_footprint(self):
        loop = self.fresh_loop()
        loop._audit_self_cells = {1, 2, 3}
        loop._audit_novel_log = [True, False]
        loop._audit_prev_thumb = [1.0, 2.0]
        loop._audit_chain = [{"tool": "press_key", "key": "Space"}]
        loop._begin_audit(play_loop._Tentative({"tool": "press_key", "key": "Enter"}, 0.0, set(), set(), False, [], ""))
        self.assertEqual(loop._audit_self_cells, set())
        self.assertEqual(loop._audit_novel_log, [])
        self.assertIsNone(loop._audit_prev_thumb)
        self.assertEqual(loop._audit_chain, [])

    def footprint_null(self, novel_log):
        loop = self.fresh_loop()
        loop._audit_quiet_log = ([True] + [False] * 4) * 12
        loop._audit_quiet_ticks, loop._audit_quiet_active, loop._audit_alive = 60, 12, 12
        loop._audit_self_cells = {5, 6}
        loop._audit_novel_log = novel_log
        loop._audit_prev_thumb = [100.0] * (W * H)
        loop._audit_actions = {"Space": {"tool": "press_key", "key": "Space"}}
        loop._start_round()
        self.assertTrue(loop._trial is not None and loop._trial.footprint)
        return loop._trial.null_hit_prob

    def test_novelty_older_than_the_window_is_forgotten(self):
        self.assertEqual(self.footprint_null([True] * 40 + [False] * play_loop.AUDIT_NOVEL_TICKS), 0.0)

    def test_novelty_inside_the_window_counts_even_when_the_last_tick_is_quiet(self):
        log = [False] * 40 + [True] + [False] * (play_loop.AUDIT_NOVEL_TICKS - 1)
        self.assertGreater(self.footprint_null(log), 0.1)

    def test_the_hold_of_a_rarely_moving_screen_ends_at_the_window(self):
        for scroll in (40, 60):
            with self.subTest(scroll=scroll):
                sim, record = run_game(SelfMovingGame(1, scroll=scroll, kind="toggle", latency=1), 900)
                run = longest = 0
                for action in sim.actions[record["verified_at"] :]:
                    run = run + 1 if action["tool"] == "skip" else 0
                    longest = max(longest, run)
                self.assertLessEqual(longest, int(play_loop.AUDIT_WINDOW_S * 5) + 5, "held longer than the window")
                self.assertGreater(longest, 40, "the screen was judged for a while before it was kept")


class DyingGame(SelfMovingGame):
    """A responsive self-moving game that ends `life` ticks after each launch: the screen returns to the menu picture (a whole
    screen change), and the next launch input starts a new life."""

    def __init__(self, *args, life=50, **kwargs):
        super().__init__(*args, **kwargs)
        self.life, self.dead_since, self.deaths = life, None, 0

    def scene(self, i, sim):
        self.sim = sim
        if self.t0 is not None and i >= self.t0 + self.life:
            if self.dead_since is None:
                self.dead_since, self.deaths = i, self.deaths + 1
            fresh = [t for t in sim.input_ticks() if t > self.dead_since]
            if not fresh:
                return noisy(self.menu, self.noise, self.rng)
            self.t0, self.dead_since = fresh[0] + 2, None
        return super().scene(i, sim)


class SceneCutTest(unittest.TestCase):
    """F21/F18: a whole-screen change (a death, a game-over page) is neither something the screen moves on by itself, nor a
    reason to keep holding the input once the page it leads to is static."""

    CELLS = W * H

    def audited_loop(self):
        loop = Sim(lambda i, s: [100.0] * (W * H), controls="Press Space to start. Arrow keys move.").loop
        loop._begin_audit(play_loop._Tentative({"tool": "press_key", "key": "Space"}, 0.0, set(), set(), False, [], ""))
        loop._in_menu = False
        loop._tentative = None
        loop._last_thumb = [0.0] * self.CELLS
        loop._audit_launch_s = loop._now_s - 10.0
        loop._since_busy = 100
        return loop

    def tick(self, loop, changed=0, busy=100):
        loop._since_busy = busy
        cells = frozenset(range(changed))
        return loop._audit_observe_tick(play_loop.Perception(frame_changed=changed > 0), cells)

    def cut_cells(self):
        return int(play_loop.AUDIT_PAGE_CUT_SHARE * self.CELLS) + 5

    def test_a_whole_screen_change_is_not_learned_as_the_cells_the_screen_moves_on(self):
        loop = self.audited_loop()
        self.tick(loop, 12)
        self.assertEqual(len(loop._audit_self_cells), 12)
        self.tick(loop, int(self.CELLS * 0.9))
        self.assertEqual(len(loop._audit_self_cells), 12)

    def test_the_share_of_cells_that_may_be_learned_is_a_fraction_of_the_screen(self):
        loop = self.audited_loop()
        limit = int(play_loop.AUDIT_SELF_CELL_SHARE * self.CELLS)
        self.tick(loop, limit + 1)
        self.assertEqual(loop._audit_self_cells, set())
        self.tick(loop, limit)
        self.assertEqual(len(loop._audit_self_cells), limit)
        loop = self.audited_loop()
        self.tick(loop, int(0.4 * self.CELLS))
        self.assertEqual(loop._audit_self_cells, set(), "two fifths of the screen is a scene change, not a cursor")

    def test_the_hold_ends_once_the_page_after_a_whole_screen_change_stays_static(self):
        for busy in (100, 3):
            with self.subTest(busy=busy):
                loop = self.audited_loop()
                self.tick(loop, self.cut_cells(), busy)
                for _ in range(play_loop.AUDIT_PAGE_STATIC_TICKS - 1):
                    self.tick(loop)
                    self.assertTrue(loop._audit_holding())
                self.tick(loop)
                self.assertFalse(loop._audit_holding())

    def test_a_page_that_moves_again_is_held_again(self):
        loop = self.audited_loop()
        self.tick(loop, self.cut_cells())
        for _ in range(play_loop.AUDIT_PAGE_STATIC_TICKS):
            self.tick(loop)
        self.assertFalse(loop._audit_holding())
        self.tick(loop, 12)
        self.assertTrue(loop._audit_holding())
        for _ in range(3 * play_loop.AUDIT_PAGE_STATIC_TICKS):
            self.tick(loop)
        self.assertTrue(loop._audit_holding(), "no whole-screen change since: a still screen is not a reason to release")

    def test_a_change_of_a_part_of_the_screen_never_releases_the_hold(self):
        loop = self.audited_loop()
        self.tick(loop, int(play_loop.AUDIT_PAGE_CUT_SHARE * self.CELLS))
        for _ in range(3 * play_loop.AUDIT_PAGE_STATIC_TICKS):
            self.tick(loop)
        self.assertTrue(loop._audit_holding())

    def test_a_new_audit_does_not_start_released(self):
        loop = self.audited_loop()
        self.tick(loop, self.cut_cells())
        for _ in range(play_loop.AUDIT_PAGE_STATIC_TICKS):
            self.tick(loop)
        loop._begin_audit(play_loop._Tentative({"tool": "press_key", "key": "Space"}, 0.0, set(), set(), False, [], ""))
        loop._in_menu, loop._tentative = False, None
        loop._audit_launch_s = loop._now_s - 10.0
        self.assertTrue(loop._audit_holding())

    def test_a_game_that_dies_during_its_audit_is_not_withdrawn_when_it_is_launched_again(self):
        for seed, life in ((1, 50), (2, 50), (3, 40), (2, 45)):
            with self.subTest(seed=seed, life=life):
                game = DyingGame(seed, scroll=6, kind="toggle", latency=1, life=life)
                sim = Sim(game.scene, controls="Press Space to start. Arrow keys move.")
                loop = sim.loop
                widest, withdrawn = [0], []
                observe, withdraw = loop._audit_observe_tick, loop._withdraw_launch

                def observing(perception, cells, observe=observe):
                    result = observe(perception, cells)
                    widest[0] = max(widest[0], len(loop._audit_self_cells))
                    return result

                def withdrawing(withdraw=withdraw):
                    withdrawn.append(len(sim.actions))
                    return withdraw()

                loop._audit_observe_tick, loop._withdraw_launch = observing, withdrawing
                sim.run(900)
                self.assertGreaterEqual(game.deaths, 2, "the game was launched again after dying")
                self.assertEqual(withdrawn, [])
                self.assertLessEqual(widest[0], play_loop.AUDIT_SELF_CELL_SHARE * W * H)

    def test_the_input_is_not_held_for_a_static_game_over_page(self):
        from tests.test_replay_relaunch import Episode

        for latency, game_ticks in ((2, 12), (2, 15), (4, 10)):
            with self.subTest(latency=latency, game_ticks=game_ticks):
                episode = Episode(0.08, latency, game_ticks=game_ticks, static_over=True, ticks=400).run()
                self.assertLessEqual(episode.second_left() - episode.returned_at, 70)


class AuditChainStateTest(unittest.TestCase):
    """F19: which launches join the chain, and what a withdrawal does to them."""

    EARLIER = {"tool": "press_key", "key": "ArrowUp"}
    LAUNCH = {"tool": "press_key", "key": "Space"}

    def loop(self):
        return Sim(lambda i, s: [100.0] * (W * H), controls="Press Space to start. Arrow keys move.").loop

    def tentative(self, action):
        return play_loop._Tentative(dict(action), 0.0, set(), set(), False, [], "")

    def carried(self, loop, age_s):
        fields = (0.0, 0, 0, 0, 0, 0, 0, 0, [], loop._now_s - age_s, [], set(), [], [])
        return (self.tentative(self.EARLIER), fields)

    def verified(self, age_s):
        loop = self.loop()
        loop._tentative = self.tentative(self.LAUNCH)
        loop._audit_carry = self.carried(loop, age_s)
        loop._verify_launch()
        return loop

    def test_an_interrupted_launch_joins_the_chain_of_a_fresh_verification(self):
        loop = self.verified(1.0)
        self.assertEqual([loop._label(a) for a in loop._audit_chain], [loop._label(self.EARLIER)])

    def test_evidence_older_than_the_limit_is_not_inherited_so_its_launch_is_not_chained(self):
        loop = self.verified(play_loop.AUDIT_MAX_S + 1.0)
        self.assertEqual(loop._audit_chain, [])

    def test_a_withdrawal_adds_every_chained_label_to_the_failed_labels(self):
        loop = self.verified(1.0)
        loop._withdraw_launch()
        name = loop._label(self.EARLIER)
        self.assertIn(name, loop._failed_labels)
        self.assertIn(name, loop.memory.game.bad_keys)
        self.assertIn(loop._label(self.LAUNCH), loop._failed_labels)


if __name__ == "__main__":
    unittest.main()
