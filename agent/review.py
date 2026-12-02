"""Stage 6 (review): replay one error, change one variable next round."""

from __future__ import annotations

from dataclasses import dataclass, field

MICRO_REVIEW_INTERVAL_S = 12.0

STAGE_NAMES = ("read_goal", "perceive", "decide_mode", "choose_action", "remember", "review")


@dataclass
class ErrorRecord:
    stage: str
    note: str
    severity: int = 1


@dataclass
class ReviewLedger:
    errors: list[ErrorRecord] = field(default_factory=list)
    variable_in_trial: str | None = None
    last_micro_review_s: float = 0.0

    def micro_review_due(self, elapsed_s: float, stuck: bool) -> bool:
        return stuck or (elapsed_s - self.last_micro_review_s) >= MICRO_REVIEW_INTERVAL_S

    def mark_micro_review(self, elapsed_s: float) -> None:
        self.last_micro_review_s = elapsed_s

    def record_error(self, stage: str, note: str, severity: int = 1) -> None:
        if stage not in STAGE_NAMES:
            raise ValueError(f"unknown stage {stage!r}; expected one of {STAGE_NAMES}")
        self.errors.append(ErrorRecord(stage, note, severity))

    def top_error(self) -> ErrorRecord | None:
        """The single most damaging error. Never a list of ten."""
        if not self.errors:
            return None
        return max(self.errors, key=lambda e: e.severity)

    def start_trial(self, variable: str) -> None:
        """Only one variable may be in trial at a time."""
        if self.variable_in_trial is not None:
            raise RuntimeError(
                f"variable {self.variable_in_trial!r} is still in trial; resolve it before changing {variable!r}"
            )
        self.variable_in_trial = variable

    def resolve_trial(self, solved: bool) -> str:
        """Return 'merge' if the change solved the error, otherwise 'rollback'."""
        if self.variable_in_trial is None:
            raise RuntimeError("no variable in trial")
        self.variable_in_trial = None
        return "merge" if solved else "rollback"
