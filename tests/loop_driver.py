"""Shared helper for the explore/stuck integration tests: drives PlayLoop with scripted frame differences.

Each fake frame carries the difference it should show against the previous frame, so a test decides what the screen
does in response to the action emitted on the previous tick (one-tick latency, as in the real game).
"""

from agent.modes import Mode
from agent.play_loop import PlayLoop

SPACE = {"tool": "press_key", "key": "Space"}
SKIP = {"tool": "skip"}
BIG = 1.0
QUIET = 0.0
ALL_TOOLS = {
    name: {} for name in ("click", "move", "drag", "scroll", "press_key", "hold_keys", "key_down", "key_up", "wait", "sequence", "skip")
}


def key(name):
    return {"tool": "press_key", "key": name}


def is_key(action, name):
    return action.get("tool") == "press_key" and action.get("key") == name


def make_info(controls="Arrow keys to move. Space to jump.", description="Reach the exit.", width=1600, height=900):
    return {"controls": controls, "description": description, "width": width, "height": height}


class Driver:
    def __init__(self, loop=None, **info):
        self.loop = loop or PlayLoop(difference_fn=lambda prev, cur: cur[1])
        self.info = make_info(**info)
        self.t = 0.0
        self.last = None
        self.emitted = []

    def tick(self, difference, program_left=0.0, tools=None, last_action="auto"):
        last = self.last if last_action == "auto" else last_action
        obs = {
            "image": ("frame", difference),
            "elapsed_s": self.t,
            "program_left_s": program_left,
            "last_action": last,
            "info": self.info,
        }
        action = self.loop.tick(obs, tools)
        self.t += 0.2
        self.last = action
        self.emitted.append(action)
        return action

    def new_game(self, **info):
        self.info = make_info(**info) if info else self.info
        self.t = 0.0
        self.last = None
        return self.tick(QUIET)

    def enter_game(self, tools=None):
        """Menu -> game body. Returns the first EXPLORE action (a settle beat)."""
        self.new_game()
        self.tick(BIG, tools=tools)
        action = self.tick(BIG, tools=tools)
        assert self.loop.mode == Mode.EXPLORE, self.loop.mode
        return action

    def drive(self, count, response, **kwargs):
        """Run `count` ticks; the screen reacts to the previously emitted action via response(action) -> difference."""
        return [self.tick(response(self.last), **kwargs) for _ in range(count)]

    def drive_until(self, predicate, response, limit=200, **kwargs):
        for _ in range(limit):
            if predicate():
                return
            self.tick(response(self.last), **kwargs)
        raise AssertionError("condition not reached")


def quiet(_action):
    return QUIET
