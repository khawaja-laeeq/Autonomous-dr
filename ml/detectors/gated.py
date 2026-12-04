"""Latest-reading gate -- `docs/notes/echo-gate-design.md` is the design.

Wraps a detector so a window is a breach only if the wrapped detector's score
is above its cut-off **and** the window's newest reading is outside the
training data's Tukey fence (Q1 - 1.5 IQR, Q3 + 1.5 IQR) on at least one
signal. One odd sample then breaches only while it is the newest reading, so
it can no longer echo into a 10-window alarm. Everything about the wrapped
detector -- features, cut-off, retraining -- is unchanged.

A window that fails the gate has its score capped at the cut-off (a breach
needs `score > cut-off`), so `score_batch` + `is_breach` replay exactly what
`is_anomaly` decides.
"""

from __future__ import annotations

from typing import Any, ClassVar

from core.interfaces.anomaly_detector import AnomalyDetector
from core.models.domain import MetricWindow
from core.signals import DETECTOR_SIGNALS
from ml.detectors import REGISTRY, build, register
from ml.detectors.threshold import CONSECUTIVE_BREACHES_REQUIRED, _percentile

#: Tukey's standard fence, locked by the design note.
FENCE_IQR = 1.5


class GatedDetector(AnomalyDetector):
    """Base class; each subclass names the detector it wraps."""

    inner_name: ClassVar[str]
    requires_training = True

    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        kwargs: dict[str, Any] = {} if signals is None else {"signals": signals}
        self._inner: Any = build(self.inner_name, **kwargs)
        self._candidates: tuple[str, ...] = tuple(signals) if signals else DETECTOR_SIGNALS
        self._fence: dict[str, tuple[float, float]] = {}
        self._consecutive_breaches = 0
        self._required = CONSECUTIVE_BREACHES_REQUIRED
        self._last_gate = False

    @property
    def decision_threshold(self) -> float:  # type: ignore[override]
        return float(self._inner.decision_threshold)

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        self._inner.fit(X, X_val)
        samples: dict[str, list[float]] = {}
        for window in X:
            for signal in self._candidates:
                series = window.values.get(signal)
                if series:
                    samples.setdefault(signal, []).extend(series)
        self._fence = {}
        for signal, values in samples.items():
            q1, q3 = _percentile(values, 25), _percentile(values, 75)
            spread = FENCE_IQR * (q3 - q1)
            self._fence[signal] = (q1 - spread, q3 + spread)
        self._consecutive_breaches = 0

    def gate(self, window: MetricWindow) -> bool:
        """Is the newest reading outside the training fence on any signal?"""
        for signal, (low, high) in self._fence.items():
            series = window.values.get(signal)
            if series and not (low <= series[-1] <= high):
                return True
        return False

    def _gated(self, score: float, window: MetricWindow) -> float:
        self._last_gate = self.gate(window)
        return score if self._last_gate else min(score, self.decision_threshold)

    def score(self, window: MetricWindow) -> float:
        return self._gated(float(self._inner.score(window)), window)

    def score_batch(self, windows: list[MetricWindow]) -> list[float]:
        scores = self._inner.score_batch(windows)
        return [self._gated(float(s), w) for s, w in zip(scores, windows, strict=True)]

    def is_breach(self, score: float) -> bool:
        breach = score > self.decision_threshold
        self._consecutive_breaches = self._consecutive_breaches + 1 if breach else 0
        return self._consecutive_breaches >= self._required

    def is_anomaly(self, window: MetricWindow) -> bool:
        return self.is_breach(self.score(window))

    def explain(self) -> dict[str, Any]:
        return {**self._inner.explain(), "latest_reading_outside_fence": self._last_gate}

    def reset(self) -> None:
        self._consecutive_breaches = 0
        reset = getattr(self._inner, "reset", None)
        if callable(reset):
            reset()


# Module-level subclasses (not built in a loop) so saved models unpickle.
class IForestGated(GatedDetector):
    name = "iforest_gated"
    inner_name = "iforest"


class EcodGated(GatedDetector):
    name = "pyod_ecod_gated"
    inner_name = "pyod_ecod"


class LstmV2Gated(GatedDetector):
    name = "lstm_v2_gated"
    inner_name = "lstm_v2"


class EnsembleGated(GatedDetector):
    name = "ensemble_gated"
    inner_name = "ensemble"


# Offered only when the wrapped detector is (its `ml` extra is installed).
for _cls in (IForestGated, EcodGated, LstmV2Gated, EnsembleGated):
    if _cls.inner_name in REGISTRY:
        register(_cls.name)(_cls)
