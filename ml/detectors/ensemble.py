"""Majority-vote ensemble of Isolation Forest, LSTM and ECOD.

`docs/notes/ensemble-design.md` is the design, fixed before any ensemble
result. Each member votes for a window when its own score is above its own
trained cut-off; the ensemble breaches at 2 of 3 votes and alarms after 3
consecutive breaches, the same hysteresis every single detector uses.

Needs the whole `ml` extra (scikit-learn, pyod, torch), so it is registered
behind the same import guard as its members in `ml/detectors/__init__.py`.
"""

from __future__ import annotations

from typing import Any

from core.interfaces.anomaly_detector import AnomalyDetector
from core.models.domain import MetricWindow
from ml.detectors import build, register
from ml.detectors.threshold import CONSECUTIVE_BREACHES_REQUIRED

#: Locked by the design note, section 1.
MEMBERS: tuple[str, ...] = ("iforest", "lstm", "pyod_ecod")
#: Locked by the design note, section 2: 2 of 3 votes is a breach.
VOTES_REQUIRED = 2


@register("ensemble")
class EnsembleDetector(AnomalyDetector):
    """2-of-3 majority vote; score = number of member votes (0-3)."""

    name = "ensemble"
    requires_training = True
    #: A breach is `votes > 1.5`, i.e. at least `VOTES_REQUIRED` votes.
    decision_threshold: float = VOTES_REQUIRED - 0.5

    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        kwargs: dict[str, Any] = {} if signals is None else {"signals": signals}
        self._members: list[Any] = [build(name, **kwargs) for name in MEMBERS]
        self._consecutive_breaches = 0
        self._required = CONSECUTIVE_BREACHES_REQUIRED
        self._last_explain: dict[str, Any] = {}

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        for member in self._members:
            member.fit(X, X_val)
        self._consecutive_breaches = 0

    def _votes(self, scores: list[float]) -> float:
        votes = [
            score > member.decision_threshold
            for member, score in zip(self._members, scores, strict=True)
        ]
        self._last_explain = {
            "votes": sum(votes),
            "members": {
                member.name: {"score": score, "threshold": member.decision_threshold, "vote": vote}
                for member, score, vote in zip(self._members, scores, votes, strict=True)
            },
        }
        return float(sum(votes))

    def score(self, window: MetricWindow) -> float:
        return self._votes([member.score(window) for member in self._members])

    def score_batch(self, windows: list[MetricWindow]) -> list[float]:
        """Each member's own `score_batch`, then votes per window. The LSTM's
        first-6-windows rule (`docs/notes/lstm-design.md` section 6) applies to
        its column, exactly as when it runs alone."""
        if not windows:
            return []
        columns = [member.score_batch(windows) for member in self._members]
        return [self._votes(list(row)) for row in zip(*columns, strict=True)]

    def is_breach(self, score: float) -> bool:
        breach = score > self.decision_threshold
        self._consecutive_breaches = self._consecutive_breaches + 1 if breach else 0
        return self._consecutive_breaches >= self._required

    def is_anomaly(self, window: MetricWindow) -> bool:
        return self.is_breach(self.score(window))

    def explain(self) -> dict[str, Any]:
        return dict(self._last_explain)

    def reset(self) -> None:
        """Hysteresis only, like every member's `reset()`."""
        self._consecutive_breaches = 0
        for member in self._members:
            reset = getattr(member, "reset", None)
            if callable(reset):
                reset()
