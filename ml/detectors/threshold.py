"""ThresholdDetector -- the permanent baseline. Never delete it.

Rule (SRS PB-05): a detection is raised when a signal breaches its limit on
3 consecutive samples. Limits are either given explicitly (`limits=`) or learned
from normal training data as mean +/- k standard deviations per signal.

Every ML detector in this project has to beat this one on the same split, or the
thesis says so.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from core.interfaces import AnomalyDetector
from core.models.domain import MetricWindow
from ml.detectors import register


@register("threshold")
class ThresholdDetector(AnomalyDetector):
    name = "threshold"
    requires_training = True  # learns limits from normal data unless limits= is given

    def __init__(
        self,
        k: float = 3.0,
        consecutive: int = 3,
        limits: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        self.k = k
        self.consecutive = consecutive
        self.limits: dict[str, tuple[float, float]] = dict(limits or {})
        # score is run_length / consecutive, capped at 1 -> anomaly exactly at 3 in a row
        self.decision_threshold = 1.0
        self._last: dict[str, Any] = {}

    def fit(self, X: list[MetricWindow]) -> None:
        """Learn mean +/- k*std per signal from normal windows (explicit limits win)."""
        collected: dict[str, list[float]] = {}
        for window in X:
            for signal, series in window.values.items():
                # the last point of each window: every sample counted once
                if series:
                    collected.setdefault(signal, []).append(series[-1])
        for signal, vals in collected.items():
            if signal in self.limits:
                continue
            arr = np.asarray(vals, dtype=float)
            arr = arr[np.isfinite(arr)]
            if arr.size == 0:
                continue
            mean, std = float(arr.mean()), float(arr.std())
            self.limits[signal] = (mean - self.k * std, mean + self.k * std)

    def _trailing_breaches(self, series: list[float], low: float, high: float) -> int:
        run = 0
        for value in reversed(series):
            if value is None or not np.isfinite(value) or low <= value <= high:
                break
            run += 1
        return run

    def score(self, window: MetricWindow) -> float:
        """Longest trailing breach run across signals, as a fraction of `consecutive`."""
        best, best_signal, best_run = 0.0, None, 0
        for signal, series in window.values.items():
            if signal not in self.limits:
                continue
            low, high = self.limits[signal]
            run = self._trailing_breaches(series, low, high)
            s = min(run / self.consecutive, 1.0)
            if s > best or best_signal is None:
                best, best_signal, best_run = s, signal, run
        self._last = {
            "signal": best_signal,
            "consecutive_breaches": best_run,
            "required": self.consecutive,
            "limits": self.limits.get(best_signal) if best_signal else None,
            "last_value": window.values[best_signal][-1] if best_signal else None,
        }
        return best

    def explain(self) -> dict[str, Any]:
        """Which signal breached, how many samples in a row, and its limits."""
        return dict(self._last)
