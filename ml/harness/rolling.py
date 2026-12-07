"""Rolling (nightly) retraining for the evaluation harness.

Implements `docs/notes/rolling-retrain-design.md` exactly; every constant in
`RetrainPolicy`'s defaults is a locked setting from that note's section 5.
Read the note before changing anything here.

Used only by `ml/harness/evaluate.py`'s `_score_resource` when it is given a
policy. With no policy the harness never touches this module, which is what
keeps every static number reproducible.

**Labels are never read here.** `_Roller` only sees windows and the
detector's own alarms. The one place labels still reach detector state is the
harness's existing per-episode `reset()` of hysteresis (see `evaluate.py`'s
module docstring); that is inherited unchanged from the static path, so static
and rolling stay comparable, and it is called out in the results doc.
"""

from __future__ import annotations

import statistics
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from core.models.domain import MetricWindow
from ml.detectors import build

if TYPE_CHECKING:
    from core.interfaces.anomaly_detector import AnomalyDetector

#: Matches `ml.detectors.lstm.HISTORY_LENGTH` (asserted in the tests, not
#: imported, because importing lstm needs torch). After a refit, a batch is
#: scored with this many already-scored windows prepended as context, so a
#: forecasting detector is not blind for its first windows after every refit.
#: Detectors that score each window on its own are unaffected by context.
BATCH_CONTEXT = 6

#: Signals for which a sustained level at or above `hard_limit_percent` is a
#: saturated resource, never a new normal.
_PERCENT_SIGNALS: frozenset[str] = frozenset({"cpu_percent", "memory_percent", "disk_used_percent"})
#: A health-check level below anything seen in training is a failing
#: resource, never a new normal.
_HEALTH_SIGNAL = "health_check_pass"


@dataclass(frozen=True)
class RetrainPolicy:
    """The locked settings of `docs/notes/rolling-retrain-design.md` section 5."""

    every: timedelta = timedelta(hours=24)
    max_history: timedelta = timedelta(days=30)
    guard: timedelta = timedelta(hours=1)
    level_window: timedelta = timedelta(hours=2)
    level_flagged_fraction: float = 0.9
    level_spread_ratio: float = 1.5
    level_edge: timedelta = timedelta(minutes=30)
    level_shift_ratio: float = 1.0
    hard_limit_percent: float = 95.0
    #: Drift guardrails (`docs/notes/drift-guardrails-design.md`). `None` /
    #: `True` reproduce version 1 exactly.
    #: Max |new level - anchor| per signal, in anchor IQRs; None = no cap.
    drift_limit_iqr: float | None = None
    #: Min time between two accepted levels; None = no limit.
    accept_cooldown: timedelta | None = None
    #: False = "bank mode": never accept a level automatically.
    auto_accept: bool = True


#: The policy the design note pre-registers. `--retrain rolling` means this.
ROLLING = RetrainPolicy()
#: Version 2 of rule 5, `docs/notes/drift-guardrails-design.md` section 2.
ROLLING_GUARDED = RetrainPolicy(drift_limit_iqr=3.0, accept_cooldown=timedelta(hours=24))


@dataclass
class RetrainCounts:
    nightly: int = 0
    new_level: int = 0
    deferred: int = 0
    #: Qualifying new levels refused by a guardrail (one per alarm run).
    escalated: int = 0


def _percentile(data: list[float], q: float) -> float:
    """Linear-interpolation percentile; same definition as the harness's."""
    ordered = sorted(data)
    if not ordered:
        return float("nan")
    pos = (len(ordered) - 1) * q / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _iqr(data: list[float]) -> float:
    return _percentile(data, 75) - _percentile(data, 25)


def window_level(window: MetricWindow) -> dict[str, float]:
    """Per-signal level of one window: the median of its samples."""
    return {s: statistics.median(v) for s, v in window.values.items() if v}


@dataclass(frozen=True)
class LevelProfile:
    """What 'normal' looked like in a model's training data, per signal."""

    spread: dict[str, float]
    minimum: dict[str, float]
    center: dict[str, float]

    @classmethod
    def of(cls, windows: list[MetricWindow]) -> LevelProfile:
        series: dict[str, list[float]] = {}
        for window in windows:
            for signal, level in window_level(window).items():
                series.setdefault(signal, []).append(level)
        return cls(
            spread={s: _iqr(v) for s, v in series.items()},
            minimum={s: min(v) for s, v in series.items()},
            center={s: statistics.median(v) for s, v in series.items()},
        )


def within_drift_limit(windows: list[MetricWindow], anchor: LevelProfile, limit_iqr: float) -> bool:
    """Every signal's median level over `windows` is within `limit_iqr`
    anchor IQRs of the anchor's median. A signal the anchor never saw fails."""
    series: dict[str, list[float]] = {}
    for window in windows:
        for signal, level in window_level(window).items():
            series.setdefault(signal, []).append(level)
    for signal, values in series.items():
        if signal not in anchor.center:
            return False
        if abs(statistics.median(values) - anchor.center[signal]) > (
            limit_iqr * anchor.spread[signal]
        ):
            return False
    return True


def accepts_new_level(
    recent: list[MetricWindow], profile: LevelProfile, policy: RetrainPolicy
) -> bool:
    """The steady / not-climbing / not-at-a-hard-limit half of rule 5.

    `recent` is the last `level_window` of windows, oldest first. The
    sustained-alarm half (>= 90% flagged) is checked by the caller, which
    owns the alarm history.
    """
    if not recent:
        return False
    start = recent[-1].end - policy.level_window
    levels = [window_level(w) for w in recent]
    signals = {s for lvl in levels for s in lvl}
    if not signals:
        return False
    for signal in signals:
        if signal not in profile.spread:
            return False  # nothing to compare against: never accept blind
        train_spread = profile.spread[signal]
        points = [
            (w.end, lvl[signal]) for w, lvl in zip(recent, levels, strict=True) if signal in lvl
        ]
        values = [v for _, v in points]
        if _iqr(values) > policy.level_spread_ratio * train_spread:
            return False
        first = [v for end, v in points if end <= start + policy.level_edge]
        last = [v for end, v in points if end > recent[-1].end - policy.level_edge]
        if not first or not last:
            return False
        if abs(statistics.median(last) - statistics.median(first)) > (
            policy.level_shift_ratio * train_spread
        ):
            return False
        if signal in _PERCENT_SIGNALS and max(values) >= policy.hard_limit_percent:
            return False
        if signal == _HEALTH_SIGNAL and min(values) < profile.minimum[signal]:
            return False
    return True


class Roller:
    """Drives one resource's test slice under a `RetrainPolicy`.

    The harness calls `before()` ahead of each test window (it may swap in a
    refitted detector), `predict()` to get the alarm, and `after()` with the
    result. See the design note, section 4, for each step's rule.
    """

    def __init__(
        self,
        detector_name: str,
        detector_kwargs: dict[str, Any],
        detector: AnomalyDetector,
        base_train: list[MetricWindow],
        test_windows: list[MetricWindow],
        policy: RetrainPolicy,
    ) -> None:
        self._name = detector_name
        self._kwargs = detector_kwargs
        self.detector = detector
        self._base_train = base_train
        self._test = test_windows
        self._policy = policy
        self.counts = RetrainCounts()
        #: Every `fit()` input this roller made, for tests and diagnosis.
        self.refit_inputs: list[list[MetricWindow]] = []
        #: Test index each refit happened before, and why ("nightly"/"new_level").
        self.refits: list[tuple[int, str]] = []
        #: First test index of the most recently accepted level. Refit data
        #: starts here once a level change has been confirmed (design note,
        #: section 3b) -- before it, a level that no longer exists.
        self._regime_start: int | None = None

        self._flagged: list[bool] = []
        self._accepted: set[int] = set()
        self._profile = LevelProfile.of(base_train)
        #: The approved normal (drift guardrails, section 2.1). Never moved by
        #: a refit; in the harness there is no human to move it at all.
        self._anchor = self._profile
        self._last_accept: datetime | None = None
        self._escalation_open = False
        #: Every accepted level: (time, per-signal median), for tests/diagnosis.
        self.accepted_levels: list[tuple[datetime, dict[str, float]]] = []
        self._next_nightly: datetime | None = (
            test_windows[0].end + policy.every if test_windows else None
        )
        self._deferring = False
        self._level_refit_pending = False
        self._since_refit = 0  # index of the first window scored by the current model
        self._recent: deque[tuple[int, bool]] = deque()
        self._recent_flagged = 0
        self._cache: list[float] | None = None
        self._cache_start = 0

    # -- hooks called by the harness -----------------------------------------

    def before(self, index: int, window: MetricWindow) -> AnomalyDetector:
        if self._level_refit_pending:
            self._level_refit_pending = False
            self._refit(index, "new_level")
            self.counts.new_level += 1
        elif self._next_nightly is not None and window.end >= self._next_nightly:
            if getattr(self.detector, "_consecutive_breaches", 0) > 0:
                if not self._deferring:
                    self.counts.deferred += 1
                self._deferring = True
            else:
                self._refit(index, "nightly")
                self.counts.nightly += 1
        self._advance_nightly(window.end)
        return self.detector

    def predict(self, index: int, window: MetricWindow) -> tuple[bool, float | None]:
        score_batch = getattr(self.detector, "score_batch", None)
        is_breach = getattr(self.detector, "is_breach", None)
        if not (callable(score_batch) and callable(is_breach)):
            return bool(self.detector.is_anomaly(window)), None
        if self._cache is None or not (
            self._cache_start <= index < self._cache_start + len(self._cache)
        ):
            end = self._segment_end(index)
            context = max(0, index - BATCH_CONTEXT) if index > 0 else 0
            scores = score_batch(self._test[context:end])
            self._cache = scores[index - context :]
            self._cache_start = index
        score = self._cache[index - self._cache_start]
        return bool(is_breach(score)), score

    def after(self, index: int, window: MetricWindow, predicted: bool) -> None:
        self._flagged.append(predicted)
        self._recent.append((index, predicted))
        self._recent_flagged += predicted
        horizon = window.end - self._policy.level_window
        while self._recent and self._test[self._recent[0][0]].end <= horizon:
            _, was_flagged = self._recent.popleft()
            self._recent_flagged -= was_flagged
        if not predicted:
            self._escalation_open = False  # the alarm run ended
            return
        if self._level_refit_pending:
            return
        # Rule 5 needs a full level_window scored by the *current* model.
        if self._test[self._since_refit].end > horizon:
            return
        if self._recent_flagged < self._policy.level_flagged_fraction * len(self._recent):
            return
        recent = [self._test[i] for i, _ in self._recent]
        if accepts_new_level(recent, self._profile, self._policy):
            # The new level starts at its first alarm; up to 10% of the
            # lookback may still be unflagged windows from the old level.
            flagged = [i for i, was_flagged in self._recent if was_flagged]
            new_level = [self._test[i] for i in flagged]
            if not self._guardrails_allow(new_level, window.end):
                if not self._escalation_open:
                    self.counts.escalated += 1
                    self._escalation_open = True
                return
            self._accepted.update(flagged)
            self._regime_start = flagged[0]
            self._level_refit_pending = True
            self._last_accept = window.end
            self.accepted_levels.append((window.end, LevelProfile.of(new_level).center))

    # -- internals -------------------------------------------------------------

    def _guardrails_allow(self, new_level: list[MetricWindow], now: datetime) -> bool:
        """`docs/notes/drift-guardrails-design.md` section 2, items 2-4."""
        policy = self._policy
        if not policy.auto_accept:
            return False
        if (
            policy.accept_cooldown is not None
            and self._last_accept is not None
            and now - self._last_accept < policy.accept_cooldown
        ):
            return False
        return policy.drift_limit_iqr is None or within_drift_limit(
            new_level, self._anchor, policy.drift_limit_iqr
        )

    def _advance_nightly(self, now: datetime) -> None:
        if self._next_nightly is None or self._deferring:
            return
        while self._next_nightly <= now:
            self._next_nightly += self._policy.every

    def _segment_end(self, index: int) -> int:
        """End of the batch starting at `index`: the next nightly boundary."""
        if self._next_nightly is None:
            return len(self._test)
        for j in range(index + 1, len(self._test)):
            if self._test[j].end >= self._next_nightly:
                return j
        return len(self._test)

    def _history(self, index: int) -> list[MetricWindow]:
        """Refit data: all history before `index` -- or, once a level change
        has been accepted, everything since that level began -- minus flagged
        windows and their guard band, except windows accepted as a new level."""
        now = self._test[index - 1].end if index > 0 else self._test[0].end
        cutoff = now - self._policy.max_history
        guard = self._policy.guard
        flagged_at = sorted(
            self._test[j].end for j in range(index) if self._flagged[j] and j not in self._accepted
        )

        def near_flag(at: datetime) -> bool:
            k = bisect_left(flagged_at, at - guard)
            return k < len(flagged_at) and flagged_at[k] <= at + guard

        first = 0 if self._regime_start is None else self._regime_start
        data = [w for w in self._base_train if w.end > cutoff] if self._regime_start is None else []
        data.extend(
            self._test[j]
            for j in range(first, index)
            if self._test[j].end > cutoff
            and (j in self._accepted or not near_flag(self._test[j].end))
        )
        return data

    def _refit(self, index: int, reason: str) -> None:
        data = self._history(index)
        if len(data) < 2:
            return
        detector = build(self._name, **self._kwargs)
        detector.fit(data, None)
        self.refit_inputs.append(data)
        self.refits.append((index, reason))
        self.detector = detector
        self._profile = LevelProfile.of(data)
        self._cache = None
        self._since_refit = index
        self._recent.clear()
        self._recent_flagged = 0
        self._deferring = False
