"""Synthetic frames for the perception/launch tests: no Pillow and no real JPEG needed.

A frame is a tiny byte token; `FrameBank.decoder` maps it back to a 32x18 grayscale grid (the shape of the real thumbnail),
so a test drives `PlayLoop(decoder=bank.decoder)` through exactly the code path real frames take (decoded thumbnails,
reliable differences, the scene tracker). `Sim` plays a scripted screen against the loop: the scene function gets the tick
number and the sim (with the actions emitted so far), so a scenario can react to the loop's inputs with a chosen latency.

Numbers in the scenarios are generic examples, not game data. `launch_diff` values 0.02-0.07 and idle noise 0-0.01 mirror
the range measured on real frames (a sanity example, not a fitted constant).
"""

from __future__ import annotations

import random
from typing import Callable

from agent.play_loop import PlayLoop
from tests.kit_mocks import make_tools

W, H = 32, 18
CELLS = W * H


class FrameBank:
    def __init__(self) -> None:
        self._grids: dict[bytes, list[float]] = {}
        self._n = 0

    def add(self, grid) -> bytes:
        self._n += 1
        token = b"T%d" % self._n
        self._grids[token] = list(grid)
        return token

    def decoder(self, data):
        return self._grids.get(data)


def flat(level: float) -> list[float]:
    return [float(level)] * CELLS


def offset(grid, delta: float) -> list[float]:
    """Every cell moved by `delta` (normalised): the mean difference to `grid` is exactly |delta|."""
    return [min(255.0, max(0.0, c + delta * 255.0)) for c in grid]


def noisy(grid, noise: float, rng: random.Random) -> list[float]:
    """Independent per-cell noise; two such frames of one scene differ by about `noise` (normalised mean)."""
    amp = 1.5 * noise * 255.0
    return [min(255.0, max(0.0, c + rng.uniform(-amp, amp))) for c in grid]


def rect(grid, x0: int, y0: int, x1: int, y1: int, level: float) -> list[float]:
    out = list(grid)
    for y in range(max(0, y0), min(H, y1)):
        for x in range(max(0, x0), min(W, x1)):
            out[y * W + x] = float(level)
    return out


def pattern(seed: int) -> list[float]:
    """A busy, reproducible 'other scene'."""
    rng = random.Random(seed)
    return [rng.uniform(30, 220) for _ in range(CELLS)]


class Sim:
    """Drives a PlayLoop with a scripted screen. `scene(i, sim)` returns the thumbnail grid shown at tick i."""

    def __init__(
        self,
        scene: Callable[[int, "Sim"], list[float]],
        controls: str = "Press Space to start",
        description: str = "Dodge the rocks.",
        width: int = 1600,
        height: int = 900,
        loop: PlayLoop | None = None,
        tools=None,
    ) -> None:
        self.bank = FrameBank()
        self.loop = loop if loop is not None else PlayLoop(decoder=self.bank.decoder)
        self.scene = scene
        self.info = {"controls": controls, "description": description, "width": width, "height": height}
        self.tools = tools if tools is not None else make_tools(width, height)
        self.actions: list[dict] = []
        self.modes: list[str] = []
        self.last: dict = {}
        self.program_left = 0.0

    def step(self, program_left: float = 0.0, elapsed: float | None = None) -> dict:
        """One observation. `elapsed` overrides the auto-advancing clock, so a test can freeze it (a page reload
        whose observation stalls the harness) or rewind it (a new game)."""
        i = len(self.actions)
        token = self.bank.add(self.scene(i, self))
        obs = {
            "image": token,
            "elapsed_s": round(i * 0.2, 2) if elapsed is None else elapsed,
            "program_left_s": program_left,
            "last_action": self.last,
            "info": self.info,
        }
        action = self.loop.tick(obs, self.tools)
        self.actions.append(action)
        self.modes.append(self.loop.mode.value)
        self.last = {"tool": action["tool"], "ok": True}
        return action

    def run(self, ticks: int) -> list[dict]:
        return [self.step() for _ in range(ticks)]

    def input_ticks(self) -> list[int]:
        return [i for i, a in enumerate(self.actions) if a["tool"] != "skip"]

    def attempts(self) -> list[int]:
        """Ticks at which a launch attempt (an input emitted in START_MENU) went out."""
        return [i for i in self.input_ticks() if self.modes[i] == "start_menu"]

    def first_input(self, after: int = -1) -> int | None:
        for i in self.input_ticks():
            if i > after:
                return i
        return None

    def first_mode_tick(self, mode: str, after: int = -1) -> int | None:
        for i, m in enumerate(self.modes):
            if i > after and m == mode:
                return i
        return None


def living_game(i: int, rng: random.Random, base=None, shift: float = 0.0) -> list[float]:
    """A 'game scene': offset from the menu, a little noise and a sprite that moves every tick (activity without input)."""
    scene = pattern(7) if base is None else offset(base, shift)
    scene = noisy(scene, 0.004, rng)
    x = (i * 2) % (W - 4)
    return rect(scene, x, 5, x + 3, 9, 250)
