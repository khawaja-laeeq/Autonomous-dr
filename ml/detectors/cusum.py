"""Two-sided tabular CUSUM -- `docs/notes/cusum-design.md` is the design.

Catches small, persistent shifts that no single window shows: each window's
newest reading is standardised against the training (anchor) median and
robust scale, and the per-signal sums

    S+ = max(0, S+ + z - k)        S- = max(0, S- - z - k)

grow while the signal sits off its reference. k = 0.5 and h = 5 are the
textbook values (Page 1954; Montgomery, Introduction to Statistical Quality
Control). Score = the largest sum across signals; a breach is score > h, and
an alarm needs 3 consecutive breaches, like every other detector.

Stateful by nature, so there is no `score_batch`: the harness scores it one
window at a time. `score()` advances the sums once per window and returns the
cached value if the same window is scored again (the harness's prediction
export does that), so re-scoring never double-counts.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from core.interfaces.anomaly_detector import AnomalyDetector
from core.models.domain import MetricWindow
from core.signals import DETECTOR_SIGNALS
from ml.detectors import register
from ml.detectors.threshold import CONSECUTIVE_BREACHES_REQUIRED, _percentile

#: Locked by the design note, section 2.
K = 0.5
H = 5.0
#: IQR of a standard normal distribution, to turn an IQR into a sigma.
IQR_TO_SIGMA = 1.349


@register("cusum")
class CusumDetector(AnomalyDetector):
    name = "cusum"
    requires_training = True
    decision_threshold: float = H

    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        self._candidates: tuple[str, ...] = tuple(signals) if signals else DETECTOR_SIGNALS
        self._median: dict[str, float] = {}
        self._sigma: dict[str, float] = {}
        self._high: dict[str, float] = {}
        self._low: dict[str, float] = {}
        self._consecutive_breaches = 0
        self._required = CONSECUTIVE_BREACHES_REQUIRED
        self._last_end: datetime | None = None
        self._last_score = 0.0
        self._last_explain: dict[str, Any] = {}

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        if not X:
            raise ValueError("need at least 1 training window")
        samples: dict[str, list[float]] = {}
        for window in X:
            for signal in self._candidates:
                series = window.values.get(signal)
                if series:
                    samples.setdefault(signal, []).extend(series)
        if not samples:
            raise ValueError("training windows carry no detector signals")
        self._median = {s: _percentile(v, 50) for s, v in samples.items()}
        self._sigma = {}
        for signal, values in samples.items():
            iqr = _percentile(values, 75) - _percentile(values, 25)
            if iqr > 0:
                sigma = iqr / IQR_TO_SIGMA
            else:
                magnitude = abs(self._median[signal])
                sigma = magnitude if magnitude > 0 else 1.0
            self._sigma[signal] = sigma
        self._high = dict.fromkeys(self._median, 0.0)
        self._low = dict.fromkeys(self._median, 0.0)
        self._consecutive_breaches = 0
        self._last_end = None
        self._last_score = 0.0

    def score(self, window: MetricWindow) -> float:
        if not self._median:
            raise RuntimeError("fit() must be called before score()")
        if self._last_end is not None and window.end == self._last_end:
            return self._last_score  # same window again: never double-count
        top_signal, top_value = None, 0.0
        for signal in self._median:
            series = window.values.get(signal)
            if not series:
                continue  # absent is null, not zero: the sums just wait
            median, sigma = self._reference(signal, window)
            z = (series[-1] - median) / sigma
            self._high[signal] = max(0.0, self._high[signal] + z - K)
            self._low[signal] = max(0.0, self._low[signal] - z - K)
            value = max(self._high[signal], self._low[signal])
            if value > top_value:
                top_signal, top_value = signal, value
        self._last_end = window.end
        self._last_score = top_value
        self._last_explain = {
            "score": top_value,
            "threshold": self.decision_threshold,
            "signal": top_signal,
            "direction": (
                None
                if top_signal is None
                else ("up" if self._high[top_signal] >= self._low[top_signal] else "down")
            ),
        }
        return top_value

    def _reference(self, signal: str, window: MetricWindow) -> tuple[float, float]:
        """(median, sigma) the newest reading is compared against."""
        return self._median[signal], self._sigma[signal]

    def is_breach(self, score: float) -> bool:
        breach = score > self.decision_threshold
        self._consecutive_breaches = self._consecutive_breaches + 1 if breach else 0
        return self._consecutive_breaches >= self._required

    def is_anomaly(self, window: MetricWindow) -> bool:
        return self.is_breach(self.score(window))

    def explain(self) -> dict[str, Any]:
        return dict(self._last_explain)

    def reset(self) -> None:
        """Hysteresis only, like every detector. The sums are evidence of
        drift from the anchor, not hysteresis, so they are kept."""
        self._consecutive_breaches = 0


def _robust(values: list[float]) -> tuple[float, float]:
    """(median, sigma) with the same zero-IQR fallback as version 1."""
    median = _percentile(values, 50)
    iqr = _percentile(values, 75) - _percentile(values, 25)
    if iqr > 0:
        return median, iqr / IQR_TO_SIGMA
    return median, abs(median) if median else 1.0


#: An hour bucket needs this many training samples, or the all-day reference
#: is used (docs/notes/cusum-v2-design.md section 1.2).
MIN_HOUR_SAMPLES = 30


@register("cusum_v2")
class CusumV2Detector(CusumDetector):
    """Version 2 -- `docs/notes/cusum-v2-design.md`: sums restart after an
    alarm, and the reference is per hour of day."""

    name = "cusum_v2"

    def __init__(self, signals: tuple[str, ...] | None = None) -> None:
        super().__init__(signals)
        self._hourly: dict[tuple[str, int], tuple[float, float]] = {}

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        super().fit(X, X_val)
        buckets: dict[tuple[str, int], list[float]] = {}
        for window in X:
            for signal in self._median:
                series = window.values.get(signal)
                if series:
                    # The newest reading is the one scored; bucket by its hour.
                    buckets.setdefault((signal, window.end.hour), []).append(series[-1])
        self._hourly = {
            key: _robust(values)
            for key, values in buckets.items()
            if len(values) >= MIN_HOUR_SAMPLES
        }

    def _reference(self, signal: str, window: MetricWindow) -> tuple[float, float]:
        return self._hourly.get((signal, window.end.hour)) or super()._reference(signal, window)

    def is_breach(self, score: float) -> bool:
        alarm = super().is_breach(score)
        if alarm and self._consecutive_breaches == self._required:
            # Textbook restart after an out-of-control signal: a shift that
            # persists re-accumulates and alarms again; one that ended does not.
            self._high = dict.fromkeys(self._high, 0.0)
            self._low = dict.fromkeys(self._low, 0.0)
        return alarm


#: Version 3's false-alarm target: one false signal per resource per day
#: (docs/notes/cusum-v3-design.md section 1).
TARGET_FALSE_SIGNALS_PER_DAY = 1.0
#: Siegmund's correction term in b = h + 1.166.
SIEGMUND_OFFSET = 1.166


def siegmund_arl(h: float, k: float = K) -> float:
    """In-control ARL of a one-sided CUSUM on standardised normal data
    (Siegmund's approximation): (exp(2kb) - 2kb - 1) / (2k^2), b = h + 1.166."""
    b = h + SIEGMUND_OFFSET
    x = 2.0 * k * b
    return (math.exp(x) - x - 1.0) / (2.0 * k * k)


def decision_interval(signals: int, step_seconds: int, k: float = K) -> float:
    """The h giving about TARGET_FALSE_SIGNALS_PER_DAY across `signals`
    two-sided CUSUMs read every `step_seconds`, found by bisection."""
    samples_per_day = 86_400 / step_seconds
    needed = 2.0 * max(signals, 1) * samples_per_day / TARGET_FALSE_SIGNALS_PER_DAY
    low, high = 0.0, 50.0
    for _ in range(100):
        mid = (low + high) / 2
        if siegmund_arl(mid, k) < needed:
            low = mid
        else:
            high = mid
    return high


@register("cusum_v3")
class CusumV3Detector(CusumV2Detector):
    """Version 3 -- `docs/notes/cusum-v3-design.md`: version 2 with h set at
    fit time from a one-false-signal-per-day target for the number of
    signals watched and the reading interval."""

    name = "cusum_v3"

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        super().fit(X, X_val)
        self.decision_threshold = decision_interval(len(self._median), X[0].step_seconds)


#: Version 4's calibration (docs/notes/cusum-v4-design.md section 1).
CALIBRATION_FRACTION = 0.2
H_GRID_STEP = 0.5
H_GRID_MAX = 200.0


@register("cusum_v4")
class CusumV4Detector(CusumV2Detector):
    """Version 4 -- `docs/notes/cusum-v4-design.md`: version 2 with h
    calibrated on the last 20 % of the (normal) training data to at most one
    separate alarm per day, the reference fitted on the first 80 %."""

    name = "cusum_v4"

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        split = int(len(X) * (1 - CALIBRATION_FRACTION))
        reference, calibration = X[:split], X[split:]
        if not reference or len(calibration) < 2:
            reference, calibration = X, X  # too little data to split
        super().fit(reference, X_val)
        z_rows = [self._z_row(window) for window in calibration]
        days = (calibration[-1].end - calibration[0].end).total_seconds() / 86_400
        allowed = max(days, 1e-9) * TARGET_FALSE_SIGNALS_PER_DAY
        # Smallest grid h with <= `allowed` alarms. A higher h never yields more
        # alarms in this replay, so bisection over the grid finds the same
        # value a full scan of the 0.5..200 grid would.
        low, high = 1, int(H_GRID_MAX / H_GRID_STEP)
        while low < high:
            mid = (low + high) // 2
            if self._replay_alarms(z_rows, mid * H_GRID_STEP) <= allowed:
                high = mid
            else:
                low = mid + 1
        self.decision_threshold = low * H_GRID_STEP
        self._high = dict.fromkeys(self._median, 0.0)
        self._low = dict.fromkeys(self._median, 0.0)
        self._consecutive_breaches = 0
        self._last_end = None

    def _z_row(self, window: MetricWindow) -> dict[str, float]:
        row: dict[str, float] = {}
        for signal in self._median:
            series = window.values.get(signal)
            if series:
                median, sigma = self._reference(signal, window)
                row[signal] = (series[-1] - median) / sigma
        return row

    def _replay_alarms(self, z_rows: list[dict[str, float]], h: float) -> int:
        """Separate alarms the version-2 rules would raise on `z_rows` at h."""
        high = dict.fromkeys(self._median, 0.0)
        low = dict.fromkeys(self._median, 0.0)
        streak = alarms = 0
        for row in z_rows:
            top = 0.0
            for signal, z in row.items():
                high[signal] = max(0.0, high[signal] + z - K)
                low[signal] = max(0.0, low[signal] - z - K)
                top = max(top, high[signal], low[signal])
            streak = streak + 1 if top > h else 0
            if streak == self._required:
                alarms += 1
                high = dict.fromkeys(high, 0.0)
                low = dict.fromkeys(low, 0.0)
        return alarms
