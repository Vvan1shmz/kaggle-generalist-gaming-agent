"""Local stand-in for `gga.protocol.Action`, used only when the competition kit cannot be imported (unit tests).

Same shape as the kit's dataclass: `tool`, `params` (tool arguments, nested), `meta` (JSON-only agent notes).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Action:
    tool: str
    params: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
