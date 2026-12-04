"""IsolationForestDetector -- the first ML detector (SRS PB-13, Gate B).

Each telemetry window is turned into a small feature vector per signal (last
value, mean, spread, range, deviation of the last point, slope). An Isolation
Forest is trained on windows of NORMAL behaviour only; a window that is easy to
isolate from them gets a high score.

The decision threshold is set from the training data alone (a high quantile of
the training scores), never from test labels -- otherwise the comparison with the
threshold baseline would be rigged.

Reference: Liu, Ting & Zhou, "Isolation Forest", IEEE ICDM 2008.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from core.interfaces import AnomalyDetector
from core.models.domain import MetricWindow
from ml.detectors import register

FEATURES = ("last", "mean", "std", "min", "max", "last_minus_mean", "slope")


def _features(series: list[float]) -> list[float]:
    arr = np.asarray(series, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return [np.nan] * len(FEATURES)
    slope = float(np.polyfit(np.arange(arr.size), arr, 1)[0]) if arr.size > 1 else 0.0
    mean = float(arr.mean())
    return [
        float(arr[-1]),
        mean,
        float(arr.std()),
        float(arr.min()),
        float(arr.max()),
        float(arr[-1] - mean),
        slope,
    ]


@register("iforest")
class IsolationForestDetector(AnomalyDetector):
    name = "iforest"
    requires_training = True

    def __init__(
        self,
        n_estimators: int = 200,
        threshold_quantile: float = 0.995,
        random_state: int = 0,
    ) -> None:
        self.n_estimators = n_estimators
        self.threshold_quantile = threshold_quantile
        self.random_state = random_state
        self.signals: list[str] = []
        self.scaler = StandardScaler()
        self.model: IsolationForest | None = None
        self.decision_threshold = float("inf")
        self._last: dict[str, Any] = {}

    def _vector(self, window: MetricWindow) -> np.ndarray:
        row: list[float] = []
        for signal in self.signals:
            row.extend(_features(window.values.get(signal, [])))
        return np.asarray(row, dtype=float)

    def _matrix(self, windows: list[MetricWindow]) -> np.ndarray:
        return np.vstack([self._vector(w) for w in windows])

    def fit(self, X: list[MetricWindow]) -> None:
        """Train on normal windows; set the alarm threshold from training scores only."""
        if not X:
            raise ValueError("IsolationForestDetector.fit needs at least one window")
        self.signals = sorted({s for w in X for s in w.values})
        raw = self._matrix(X)
        # missing signals -> column mean (z-score 0 after scaling)
        col_mean = np.nanmean(raw, axis=0)
        raw = np.where(np.isnan(raw), col_mean, raw)
        self._col_mean = np.nan_to_num(col_mean)
        Z = self.scaler.fit_transform(raw)
        self.model = IsolationForest(n_estimators=self.n_estimators, random_state=self.random_state)
        self.model.fit(Z)
        train_scores = -self.model.score_samples(Z)
        self.decision_threshold = float(np.quantile(train_scores, self.threshold_quantile))

    def score(self, window: MetricWindow) -> float:
        """Higher = more anomalous (negated sklearn score_samples)."""
        if self.model is None:
            raise RuntimeError("IsolationForestDetector.score called before fit")
        raw = self._vector(window)
        raw = np.where(np.isnan(raw), self._col_mean, raw)
        z = self.scaler.transform(raw.reshape(1, -1))
        s = float(-self.model.score_samples(z)[0])
        names = [f"{sig}.{f}" for sig in self.signals for f in FEATURES]
        top = np.argsort(-np.abs(z[0]))[:3]
        self._last = {
            "score": s,
            "threshold": self.decision_threshold,
            "top_features": {names[i]: round(float(z[0][i]), 2) for i in top},
        }
        return s

    def score_batch(self, windows: list[MetricWindow]) -> np.ndarray:
        """Vectorised `score` for the harness: same numbers, one model call."""
        if self.model is None:
            raise RuntimeError("IsolationForestDetector.score_batch called before fit")
        raw = self._matrix(windows)
        raw = np.where(np.isnan(raw), self._col_mean, raw)
        return -self.model.score_samples(self.scaler.transform(raw))

    def explain(self) -> dict[str, Any]:
        """Score, threshold, and the three features furthest from normal (z-scores)."""
        return dict(self._last)
