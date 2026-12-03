"""Without Pillow the agent now decodes the kit's JPEG frames itself and leaves START_MENU on a real scene change.

Frames are baseline JPEGs written by tests/mini_jpeg.py (no Pillow needed, so this runs in both flavours): 256x144 images
whose 8x8 luma blocks are exactly the 32x18 cells of a synthetic scene (tests/synthetic.py scenes), with random AC and chroma
payload. The loop is replayed open-loop in a SUBPROCESS with the PIL import blocked (`scripts/replay_frames.py --no-pillow`,
the way the Kaggle image without Pillow behaves) and compared with an oracle run that gets the exact thumbnails through the
decoder hook; with Pillow installed, the same frames are also replayed with real Pillow.

Frames the agent cannot decode (progressive JPEG, truncated bytes, or `--no-pure-jpeg`) keep the unchanged policy: byte
equality is unreliable, never leaves START_MENU, and the actions stay legal.

All sequences are open loop (the recorded frames do not react to the agent's inputs): they test detection, not play.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent.perception as perception
from agent.play_loop import PlayLoop
from scripts import replay_frames as rf
from submission.agent import Agent
from tests.jpeg_fixtures import PROGRESSIVE_BRIGHT, PROGRESSIVE_DARK
from tests.kit_mocks import check_official_action, make_observation, make_tools
from tests.mini_jpeg import encode_jpeg
from tests.synthetic import W, flat, living_game, noisy, rect

try:
    import PIL  # noqa: F401

    HAVE_PILLOW = True
except Exception:
    HAVE_PILLOW = False

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "replay_frames.py"
CONTROLS = "Press Space to start"
WIDTH, HEIGHT = 256, 144

_cache: dict[str, tuple[list[bytes], list[list[float]]]] = {}


def jpeg_of(grid, seed: int) -> bytes:
    return encode_jpeg(WIDTH, HEIGHT, lambda bx, by: grid[by * W + bx], seed=seed, ac_density=0.2, ac_max=4, chroma_dc=3)


def menu_grid():
    return rect(flat(40), 10, 6, 22, 11, 200)


def scene_change_sequence(menu_frames: int = 12, total: int = 60) -> tuple[list[bytes], list[list[float]]]:
    """A quiet menu, then a different living scene (a sprite that moves every tick)."""
    key = f"change-{menu_frames}-{total}"
    if key not in _cache:
        rng = random.Random(5)
        menu = menu_grid()
        grids = [noisy(menu, 0.002, rng) for _ in range(menu_frames)]
        grids += [living_game(i, rng) for i in range(total - menu_frames)]
        _cache[key] = ([jpeg_of(g, i) for i, g in enumerate(grids)], grids)
    return _cache[key]


def noisy_menu_sequence(total: int = 80) -> tuple[list[bytes], list[list[float]]]:
    """A menu that only idles: every frame is the same content re-encoded with a little noise and a new AC payload."""
    if "idle" not in _cache:
        rng = random.Random(8)
        menu = menu_grid()
        grids = [noisy(menu, 0.006, rng) for _ in range(total)]
        _cache["idle"] = ([jpeg_of(g, 100 + i) for i, g in enumerate(grids)], grids)
    return _cache["idle"]


def write_frames(directory: Path, frames: list[bytes]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for i, data in enumerate(frames):
        (directory / f"f{i:03d}.jpg").write_bytes(data)
    return directory


def replay_subprocess(frames: list[bytes], *flags: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        directory = write_frames(Path(tmp) / "frames", frames)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(directory), *flags, "--controls", CONTROLS, "--width", "1600", "--height", "900"],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(ROOT),
        )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def oracle_summary(frames: list[bytes], grids: list[list[float]]) -> dict:
    """The same replay in-process with the exact thumbnails handed to the decoder hook (no JPEG decoding at all)."""
    lookup = {data: grid for data, grid in zip(frames, grids)}
    agent = Agent(step_log_path="", loop=PlayLoop(decoder=lookup.get))
    return rf.summarize(rf.replay(frames, agent, 1600, 900, CONTROLS, ""))


class LeavesTheMenuWithoutPillowTest(unittest.TestCase):
    def test_scene_change_leaves_start_menu_within_two_steps_of_the_oracle_run(self):
        frames, grids = scene_change_sequence()
        oracle = oracle_summary(frames, grids)
        blind = replay_subprocess(frames, "--no-pillow")
        self.assertIsNotNone(oracle["first_step_leaving_start_menu"])
        self.assertIsNotNone(blind["first_step_leaving_start_menu"], "the pure decoder must let the loop leave START_MENU")
        self.assertLessEqual(abs(blind["first_step_leaving_start_menu"] - oracle["first_step_leaving_start_menu"]), 2)
        self.assertGreaterEqual(blind["first_step_leaving_start_menu"], 12, "not before the scene changed")
        self.assertEqual(blind["illegal_actions"], 0)
        self.assertEqual(blind["steps"], 60)
        self.assertIn("explore", blind["mode_histogram"])

    def test_a_later_scene_change_is_found_later(self):
        early, early_grids = scene_change_sequence(12, 60)
        late, late_grids = scene_change_sequence(25, 70)
        first_early = replay_subprocess(early, "--no-pillow")["first_step_leaving_start_menu"]
        first_late = replay_subprocess(late, "--no-pillow")["first_step_leaving_start_menu"]
        self.assertIsNotNone(first_late)
        self.assertGreater(first_late, first_early + 8)
        self.assertGreaterEqual(first_late, 25)

    @unittest.skipUnless(HAVE_PILLOW, "needs Pillow for the comparison run")
    def test_same_first_step_as_the_run_with_real_pillow(self):
        frames, _ = scene_change_sequence()
        with_pillow = replay_subprocess(frames)
        without = replay_subprocess(frames, "--no-pillow")
        self.assertEqual(with_pillow["viewport"]["source"], "frame")
        self.assertEqual(without["viewport"]["source"], "arguments")
        self.assertIsNotNone(with_pillow["first_step_leaving_start_menu"])
        self.assertLessEqual(abs(with_pillow["first_step_leaving_start_menu"] - without["first_step_leaving_start_menu"]), 2)

    @unittest.skipUnless(HAVE_PILLOW, "needs Pillow to write the frames")
    def test_pillow_written_frames_leave_the_menu_alike_with_and_without_pillow(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "synthetic"
            rf.write_synthetic_frames(directory)
            frames = [p.read_bytes() for p in sorted(directory.glob("*.jpg"))]
        with_pillow = replay_subprocess(frames)
        without = replay_subprocess(frames, "--no-pillow")
        self.assertIsNotNone(with_pillow["first_step_leaving_start_menu"])
        self.assertIsNotNone(without["first_step_leaving_start_menu"])
        self.assertLessEqual(abs(with_pillow["first_step_leaving_start_menu"] - without["first_step_leaving_start_menu"]), 2)

    def test_official_agent_step_leaves_start_menu_with_the_pil_import_blocked_in_process(self):
        frames, _ = scene_change_sequence()
        with mock.patch.object(perception, "Image", None):
            agent = Agent(step_log_path="")
            tools = make_tools(1600, 900)
            modes, last = [], {}
            for i, frame in enumerate(frames):
                action = agent.step(make_observation(round(0.2 * i, 2), image=frame, last_action=last, controls=CONTROLS, width=1600, height=900), tools)
                check_official_action(self, action, 1600, 900)
                self.assertTrue(action.meta["legal"])
                modes.append(action.meta["mode"])
                last = {"tool": action.tool, "ok": True}
        self.assertEqual(set(modes[:10]), {"start_menu"})
        self.assertNotEqual(set(modes), {"start_menu"}, "the agent left START_MENU")


class IdleAndUndecodableMenusNeverLeaveTest(unittest.TestCase):
    def test_menu_that_only_idles_with_jpeg_noise_never_leaves(self):
        frames, grids = noisy_menu_sequence()
        self.assertEqual(oracle_summary(frames, grids)["mode_histogram"], {"start_menu": 80})
        blind = replay_subprocess(frames, "--no-pillow")
        self.assertIsNone(blind["first_step_leaving_start_menu"])
        self.assertEqual(blind["mode_histogram"], {"start_menu": 80})
        self.assertEqual(blind["illegal_actions"], 0)

    def test_progressive_jpeg_frames_stay_undecodable_and_never_leave(self):
        frames = [PROGRESSIVE_DARK, PROGRESSIVE_BRIGHT] * 20
        blind = replay_subprocess(frames, "--no-pillow")
        self.assertIsNone(blind["first_step_leaving_start_menu"])
        self.assertEqual(blind["mode_histogram"], {"start_menu": 40})
        self.assertEqual(blind["illegal_actions"], 0)
        self.assertGreater(blind["launch_attempts"], 0, "the launch candidates are still tried, slowly")

    def test_truncated_frames_stay_undecodable_and_never_leave(self):
        frames, _ = scene_change_sequence()
        truncated = [data[: len(data) * 6 // 10] for data in frames]
        blind = replay_subprocess(truncated, "--no-pillow")
        self.assertIsNone(blind["first_step_leaving_start_menu"])
        self.assertEqual(blind["mode_histogram"], {"start_menu": 60})
        self.assertEqual(blind["illegal_actions"], 0)

    def test_the_scene_change_is_not_used_when_the_pure_decoder_is_switched_off(self):
        frames, _ = scene_change_sequence()
        blind = replay_subprocess(frames, "--no-pillow", "--no-pure-jpeg")
        self.assertIsNone(blind["first_step_leaving_start_menu"])
        self.assertEqual(blind["mode_histogram"], {"start_menu": 60})

    def test_in_process_undecodable_frames_keep_legal_actions_and_the_menu(self):
        frames, _ = scene_change_sequence()
        with mock.patch.object(perception, "Image", None):
            agent = Agent(step_log_path="")
            tools = make_tools(1600, 900)
            last, modes = {}, []
            for i, frame in enumerate(data[: len(data) // 2] for data in frames):
                action = agent.step(make_observation(round(0.2 * i, 2), image=frame, last_action=last, controls=CONTROLS, width=1600, height=900), tools)
                check_official_action(self, action, 1600, 900)
                self.assertTrue(action.meta["legal"])
                modes.append(action.meta["mode"])
                last = {"tool": action.tool, "ok": True}
        self.assertEqual(set(modes), {"start_menu"})


if __name__ == "__main__":
    unittest.main()
