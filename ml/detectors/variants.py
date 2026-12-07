"""Alarm-rule variants -- `docs/notes/per-model-alarm-fixes-design.md`, fixes B-D.

Each wraps an existing detector without changing it:

- `_hyst` (B): a breach starts above the detector's cut-off and continues while
  the score stays above a lower line, the Q3 of its own training scores.
- `_3of5` (C): an alarm needs 3 breaches among the last 5 windows instead of 3
  in a row, tolerating the gaps of a flickering detector.
- `_loo` (D): a breach is dropped if re-scoring the window without its single
  most extreme reading puts it below the cut-off (one reading was the whole
  story: an echo); otherwise the breach stands.

Scores pass through unchanged (except `_loo`, which caps a dropped breach's
score at the cut-off), so `score_batch` + `is_breach` replay `is_anomaly`.
"""

from __future__ import annotations

from collections import deque
from typing import Any, ClassVar

from core.interfaces.anomaly_detector import AnomalyDetector
from core.models.domain import MetricWindow
from core.signals import DETECTOR_SIGNALS
from ml.detectors import REGISTRY, build, register
from ml.detectors.threshold import CONSECUTIVE_BREACHES_REQUIRED, _percentile

#: Fix C's rule, locked by the design note.
K_OF_N = (3, 5)


class _Wrapper(AnomalyDetector):
    inner_name: ClassVar[str]
    requires_training = True

    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        kwargs: dict[str, Any] = {} if signals is None else {"signals": signals}
        self._inner: Any = build(self.inner_name, **kwargs)
        self._candidates: tuple[str, ...] = tuple(signals) if signals else DETECTOR_SIGNALS
        self._consecutive_breaches = 0
        self._required = CONSECUTIVE_BREACHES_REQUIRED

    @property
    def decision_threshold(self) -> float:  # type: ignore[override]
        return float(self._inner.decision_threshold)

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        self._inner.fit(X, X_val)
        self._consecutive_breaches = 0

    def score(self, window: MetricWindow) -> float:
        return float(self._inner.score(window))

    def score_batch(self, windows: list[MetricWindow]) -> list[float]:
        return [float(s) for s in self._inner.score_batch(windows)]

    def _raw_breach(self, score: float) -> bool:
        return score > self.decision_threshold

    def is_breach(self, score: float) -> bool:
        breach = self._raw_breach(score)
        self._consecutive_breaches = self._consecutive_breaches + 1 if breach else 0
        return self._consecutive_breaches >= self._required

    def is_anomaly(self, window: MetricWindow) -> bool:
        return self.is_breach(self.score(window))

    def explain(self) -> dict[str, Any]:
        return dict(self._inner.explain())

    def reset(self) -> None:
        self._consecutive_breaches = 0
        reset = getattr(self._inner, "reset", None)
        if callable(reset):
            reset()


# -- B: two-line hysteresis ------------------------------------------------------


class _Hysteresis(_Wrapper):
    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        super().__init__(signals)
        self.lower_line = float("-inf")
        self._in_band = False

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        super().fit(X, X_val)
        self.lower_line = _percentile([float(s) for s in self._inner.score_batch(X)], 75)
        self._in_band = False

    def _raw_breach(self, score: float) -> bool:
        breach = score > self.decision_threshold or (self._in_band and score > self.lower_line)
        self._in_band = breach
        return breach

    def reset(self) -> None:
        super().reset()
        self._in_band = False


# -- C: 3 of the last 5 ------------------------------------------------------------


class _KofN(_Wrapper):
    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        super().__init__(signals)
        self._recent: deque[bool] = deque(maxlen=K_OF_N[1])

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        super().fit(X, X_val)
        self._recent.clear()

    def is_breach(self, score: float) -> bool:
        self._recent.append(self._raw_breach(score))
        # Exposed under the shared name so retraining's "no refit mid-streak"
        # rule sees any breach still inside the 5-window span.
        self._consecutive_breaches = sum(self._recent)
        return self._consecutive_breaches >= K_OF_N[0]

    def reset(self) -> None:
        super().reset()
        self._recent.clear()


# -- D: leave-one-out echo check --------------------------------------------------


class _LeaveOneOut(_Wrapper):
    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        super().__init__(signals)
        self._median: dict[str, float] = {}
        self._iqr: dict[str, float] = {}

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        super().fit(X, X_val)
        samples: dict[str, list[float]] = {}
        for window in X:
            for signal in self._candidates:
                series = window.values.get(signal)
                if series:
                    samples.setdefault(signal, []).extend(series)
        self._median = {s: _percentile(v, 50) for s, v in samples.items()}
        self._iqr = {
            s: (_percentile(v, 75) - _percentile(v, 25)) or 1.0 for s, v in samples.items()
        }

    def without_most_extreme(self, window: MetricWindow) -> MetricWindow:
        """The window with its single most extreme reading (across signals,
        in training-IQR units from the training median) removed."""
        best: tuple[float, str, int] | None = None
        for signal, series in window.values.items():
            if signal not in self._median or len(series) < 2:
                continue
            for i, value in enumerate(series):
                distance = abs(value - self._median[signal]) / self._iqr[signal]
                if best is None or distance > best[0]:
                    best = (distance, signal, i)
        if best is None:
            return window
        _, signal, index = best
        values = dict(window.values)
        values[signal] = values[signal][:index] + values[signal][index + 1 :]
        return window.model_copy(update={"values": values})

    def _checked(self, scores: list[float], windows: list[MetricWindow]) -> list[float]:
        threshold = self.decision_threshold
        suspects = [i for i, s in enumerate(scores) if s > threshold]
        if not suspects:
            return scores
        rescored = self._inner.score_batch(
            [self.without_most_extreme(windows[i]) for i in suspects]
        )
        out = list(scores)
        for i, again in zip(suspects, rescored, strict=True):
            if float(again) <= threshold:
                out[i] = min(out[i], threshold)  # an echo: the breach is dropped
        return out

    def score(self, window: MetricWindow) -> float:
        return self._checked([float(self._inner.score(window))], [window])[0]

    def score_batch(self, windows: list[MetricWindow]) -> list[float]:
        return self._checked(super().score_batch(windows), windows)


# Module-level subclasses (not built in a loop) so saved models unpickle.
class EcodHyst(_Hysteresis):
    name = "pyod_ecod_hyst"
    inner_name = "pyod_ecod"


class LstmV2Hyst(_Hysteresis):
    name = "lstm_v2_hyst"
    inner_name = "lstm_v2"


class Ecod3of5(_KofN):
    name = "pyod_ecod_3of5"
    inner_name = "pyod_ecod"


class LstmV23of5(_KofN):
    name = "lstm_v2_3of5"
    inner_name = "lstm_v2"


class IForestLoo(_LeaveOneOut):
    name = "iforest_loo"
    inner_name = "iforest"


for _cls in (EcodHyst, LstmV2Hyst, Ecod3of5, LstmV23of5, IForestLoo):
    if _cls.inner_name in REGISTRY:
        register(_cls.name)(_cls)
