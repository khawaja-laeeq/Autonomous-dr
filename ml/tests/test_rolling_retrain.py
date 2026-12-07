"""Rolling retraining -- `ml/harness/rolling.py`, `docs/notes/rolling-retrain-design.md`.

Each test pins one rule of the design note's section 7. Most use a tiny
level detector registered just for these tests, so what gets flagged (and
therefore what a refit is fed) is fully predictable.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from core.interfaces.anomaly_detector import AnomalyDetector
from core.models.domain import MetricWindow
from ml.detectors import REGISTRY
from ml.harness.evaluate import FaultInterval, _score_resource, _Tally
from ml.harness.rolling import BATCH_CONTEXT, ROLLING, ROLLING_GUARDED, RetrainPolicy, Roller

_T0 = datetime(2026, 1, 1, tzinfo=UTC)
_STEP = timedelta(minutes=5)
_STUB = "_level_stub"


class _LevelStub(AnomalyDetector):
    """Breach when a window's level is more than 5 away from the training
    median. `required` consecutive breaches make an alarm. No `reset()`, so
    the harness's label-driven per-episode reset never touches it."""

    name = _STUB

    def __init__(
        self, required: int = 1, signal: str = "cpu_percent", tolerance: float = 5.0
    ) -> None:
        super().__init__()
        self._tolerance = tolerance
        self._required = required
        self._signal = signal
        self._center = 0.0
        self._consecutive_breaches = 0

    def _level(self, window: MetricWindow) -> float:
        return statistics.median(window.values[self._signal])

    def fit(self, X: list[MetricWindow], X_val: list[MetricWindow] | None = None) -> None:
        self._center = statistics.median(self._level(w) for w in X)
        self._consecutive_breaches = 0

    def score(self, window: MetricWindow) -> float:
        return abs(self._level(window) - self._center)

    def explain(self) -> dict[str, Any]:
        return {}

    def is_anomaly(self, window: MetricWindow) -> bool:
        breach = self.score(window) > self._tolerance
        self._consecutive_breaches = self._consecutive_breaches + 1 if breach else 0
        return self._consecutive_breaches >= self._required


@pytest.fixture(autouse=True)
def _register_stub() -> Iterator[None]:
    REGISTRY[_STUB] = _LevelStub
    yield
    REGISTRY.pop(_STUB, None)


def _series(levels: list[float], signal: str = "cpu_percent") -> list[MetricWindow]:
    return [
        MetricWindow(
            resource_id="r1",
            tenant_id="t1",
            start=_T0 + i * _STEP - 11 * timedelta(seconds=25),
            end=_T0 + i * _STEP,
            step_seconds=25,
            values={signal: [level] * 12},
        )
        for i, level in enumerate(levels)
    ]


def _wobble(center: float, n: int) -> list[float]:
    """center-1, center+1, ... -- a flat series with a training spread of 2."""
    return [center - 1 if i % 2 == 0 else center + 1 for i in range(n)]


_PER_DAY = int(timedelta(days=1) / _STEP)  # 288


def _run(
    windows: list[MetricWindow],
    *,
    intervals: list[FaultInterval] | None = None,
    policy: RetrainPolicy = ROLLING,
    detector: str = _STUB,
    **kwargs: Any,
) -> tuple[Roller, _Tally]:
    tally = _Tally()
    roller = _score_resource(
        detector, windows, intervals or [], tally, kwargs, split_mode="nab", retrain=policy
    )
    assert roller is not None
    return roller, tally


def _test_start(windows: list[MetricWindow]) -> int:
    return int(len(windows) * 0.15)


# -- static parity ---------------------------------------------------------


_NEVER = replace(ROLLING, every=timedelta(days=100_000), level_flagged_fraction=2.0)


def _equal(a: object, b: object) -> bool:
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


@pytest.mark.parametrize("detector", ["threshold", "iforest"])
def test_rolling_with_no_refits_matches_static_exactly(detector: str) -> None:
    if detector == "iforest":
        pytest.importorskip("sklearn", reason="requires the ml extra")
    levels = _wobble(30, 2000)
    for i in range(900, 960):
        levels[i] = 70.0
    windows = _series(levels)
    fault = FaultInterval(
        episode=0, fault_type="cpu_hog", start=windows[900].end, end=windows[960].end
    )
    static, rolled = _Tally(), _Tally()
    _score_resource(detector, windows, [fault], static, {}, split_mode="nab")
    _score_resource(detector, windows, [fault], rolled, {}, split_mode="nab", retrain=_NEVER)
    for name in ("tp", "fp", "tn", "fn", "test_windows", "train_windows", "delays_s"):
        assert _equal(getattr(static, name), getattr(rolled, name)), name
    assert rolled.refits_nightly == rolled.refits_new_level == 0


def test_batch_context_matches_the_lstm_history_length() -> None:
    pytest.importorskip("torch", reason="requires the `ml` extra's torch pin")
    from ml.detectors.lstm import HISTORY_LENGTH

    assert BATCH_CONTEXT == HISTORY_LENGTH


# -- nightly cadence -------------------------------------------------------


def test_nightly_refits_follow_the_telemetry_clock() -> None:
    windows = _series(_wobble(30, 6 * _PER_DAY))
    roller, tally = _run(windows)
    test = windows[_test_start(windows) :]
    expected = int((test[-1].end - test[0].end) / timedelta(days=1))
    assert roller.counts.nightly == expected == tally.refits_nightly
    assert roller.counts.new_level == 0


# -- what a refit is fed ---------------------------------------------------


def test_flagged_windows_and_their_one_hour_guard_are_not_refit_on() -> None:
    levels = _wobble(30, 4 * _PER_DAY)
    spike = _test_start(_series(levels)) + 50
    levels[spike] = 90.0
    windows = _series(levels)
    roller, _ = _run(windows)

    first_refit = {w.end for w in roller.refit_inputs[0]}
    spike_at = windows[spike].end
    for w in windows[: spike + 100]:
        near = abs(w.end - spike_at) <= timedelta(hours=1)
        assert (w.end in first_refit) is not near, w.end


def test_refit_data_never_depends_on_labels() -> None:
    levels = _wobble(30, 4 * _PER_DAY)
    start = _test_start(_series(levels))
    for i in range(start + 100, start + 110):
        levels[i] = 80.0
    windows = _series(levels)
    labelled = [
        FaultInterval(
            episode=0,
            fault_type="cpu_hog",
            start=windows[start + 100].end,
            end=windows[start + 110].end,
        )
    ]
    mislabelled = [
        FaultInterval(
            episode=0,
            fault_type="cpu_hog",
            start=windows[start + 400].end,
            end=windows[start + 700].end,
        )
    ]
    a, _ = _run(windows, intervals=labelled)
    b, _ = _run(windows, intervals=mislabelled)
    assert [[w.end for w in x] for x in a.refit_inputs] == [
        [w.end for w in x] for x in b.refit_inputs
    ]


def test_refit_keeps_the_earliest_history() -> None:
    windows = _series(_wobble(30, 5 * _PER_DAY))
    roller, _ = _run(windows)
    assert len(roller.refit_inputs) >= 3
    for data in roller.refit_inputs:
        assert data[0].end == windows[0].end


# -- settled-new-level rule ------------------------------------------------


def _shifted(after: list[float], signal: str = "cpu_percent") -> tuple[list[MetricWindow], int]:
    """1.5 days of 30±1, then `after`. Returns windows and the shift index."""
    before = _wobble(30, int(1.5 * _PER_DAY))
    return _series(before + after, signal), len(before)


def test_flat_sustained_shift_is_accepted_and_alarms_stop() -> None:
    windows, _ = _shifted(_wobble(50, _PER_DAY // 2))
    roller, tally = _run(windows)
    assert roller.counts.new_level == 1
    two_hours = int(timedelta(hours=2) / _STEP)
    # Alarmed for (about) the first 2 h of the new level, then quiet: the
    # rule fires once >= 90% of the last 2 h is alarms, i.e. after 22-24.
    assert math.ceil(0.9 * two_hours) <= tally.fp <= two_hours


def test_climbing_series_is_not_accepted() -> None:
    climb = [40 + i * 0.5 for i in range(_PER_DAY // 2)]
    windows, _ = _shifted(climb, signal="request_rate")
    roller, _ = _run(windows, signal="request_rate")
    assert roller.counts.new_level == 0


def test_noisy_series_is_not_accepted() -> None:
    noisy = [40.0 if i % 2 else 80.0 for i in range(_PER_DAY // 2)]
    windows, _ = _shifted(noisy, signal="request_rate")
    roller, _ = _run(windows, signal="request_rate")
    assert roller.counts.new_level == 0


def test_saturated_cpu_is_never_a_new_normal() -> None:
    windows, _ = _shifted(_wobble(97, _PER_DAY // 2))
    roller, _ = _run(windows)
    assert roller.counts.new_level == 0


def test_same_flat_shift_on_a_non_percent_signal_is_accepted() -> None:
    windows, _ = _shifted(_wobble(97, _PER_DAY // 2), signal="request_rate")
    roller, _ = _run(windows, signal="request_rate")
    assert roller.counts.new_level == 1


# -- no nightly refit mid-streak -------------------------------------------


def test_nightly_refit_waits_until_the_streak_resets() -> None:
    levels = _wobble(30, 3 * _PER_DAY)
    windows = _series(levels)
    start = _test_start(windows)
    boundary = next(
        i
        for i in range(start, len(windows))
        if windows[i].end >= windows[start].end + timedelta(days=1)
    )
    for i in range(boundary - 2, boundary + 2):
        levels[i] = 90.0
    windows = _series(levels)

    roller, _ = _run(windows, required=3)

    assert roller.counts.deferred == 1
    # Breaches run b-2..b+1; b+2 is the first normal window, which resets the
    # streak once scored, so the refit lands right before b+3 -- not at b.
    test_index, reason = roller.refits[0]
    assert (start + test_index, reason) == (boundary + 3, "nightly")


def test_after_an_accepted_shift_refits_train_only_on_the_new_level() -> None:
    windows, shift = _shifted(_wobble(50, _PER_DAY))
    roller, _ = _run(windows)
    level_refit = next(i for i, (_, reason) in enumerate(roller.refits) if reason == "new_level")
    for data in roller.refit_inputs[level_refit:]:
        assert all(w.end >= windows[shift].end for w in data)
        assert {statistics.median(w.values["cpu_percent"]) for w in data} <= {49.0, 51.0}


# -- separate false alarms (events) ----------------------------------------


def test_a_long_false_alarm_counts_as_one_event_but_many_windows() -> None:
    levels = _wobble(30, 2 * _PER_DAY)
    start = _test_start(_series(levels))
    for i in range(start + 10, start + 40):  # one 30-window false alarm
        levels[i] = 80.0
    for i in (start + 100, start + 200):  # two 1-window false alarms
        levels[i] = 80.0
    tally = _Tally()
    _score_resource(_STUB, _series(levels), [], tally, {}, split_mode="nab")
    assert tally.fp == 32
    assert tally.false_alarm_events == 3


# -- drift guardrails (docs/notes/drift-guardrails-design.md) ---------------
#
# Anchor: 30 +/- 1, IQR 2, so the drift limit is 3 x 2 = 6 from 30. The stub
# flags anything more than 1.5 from its current training median, so every
# step below is visible to it.

_DRIFT_LIMIT = 6.0


def _anchored(after: list[float], normal_days: float = 1.5) -> list[MetricWindow]:
    """`normal_days` of clean 30 +/- 1, then `after`. The initial training
    slice (first 15%) must fall inside the clean part, or the anchor itself
    is polluted -- the "learned a bad normal on day one" case, which the
    guardrails cannot fix and onboarding history is for."""
    total = int(normal_days * _PER_DAY) + len(after)
    assert int(total * 0.15) <= int(normal_days * _PER_DAY), "anchor would include the attack"
    return _series(_wobble(30, int(normal_days * _PER_DAY)) + after, signal="request_rate")


def _steps(levels: list[float], hold: timedelta) -> list[float]:
    per_step = int(hold / _STEP)
    return [v for level in levels for v in _wobble(level, per_step)]


def _guarded(windows: list[MetricWindow], policy: RetrainPolicy = ROLLING_GUARDED) -> Roller:
    roller, _ = _run(windows, policy=policy, signal="request_rate", tolerance=1.5)
    return roller


def _max_accepted_drift(roller: Roller) -> float:
    return max((abs(c["request_rate"] - 30) for _, c in roller.accepted_levels), default=0.0)


def test_a_single_shift_within_the_limit_is_accepted_once() -> None:
    roller = _guarded(_anchored(_wobble(34, _PER_DAY)))
    assert roller.counts.new_level == 1
    assert roller.counts.escalated == 0


def test_a_single_shift_past_the_limit_is_escalated_not_accepted() -> None:
    roller = _guarded(_anchored(_wobble(50, _PER_DAY)))
    assert roller.counts.new_level == 0
    assert roller.counts.escalated == 1


def test_staircase_attack_is_stopped_at_the_drift_limit() -> None:
    """+4 every 30 h (spaced past the 24 h rate limit, so only the drift cap
    can stop it): 34 is accepted, 38 is past 30 + 6 and must be escalated."""
    roller = _guarded(_anchored(_steps([34, 38, 42, 46], timedelta(hours=30))))
    assert roller.counts.new_level >= 1
    assert roller.counts.escalated >= 1
    assert _max_accepted_drift(roller) <= _DRIFT_LIMIT


def test_slow_ramp_for_a_month_is_never_accepted_past_the_limit() -> None:
    ramp = [30.0 + day + (i % 2 * 2 - 1) for day in range(30) for i in range(_PER_DAY)]
    roller = _guarded(_anchored(ramp, normal_days=6))
    assert roller.counts.escalated >= 1
    assert _max_accepted_drift(roller) <= _DRIFT_LIMIT


def test_without_guardrails_the_same_ramp_drifts_far_past_the_limit() -> None:
    """Version 1's hole, pinned so the guardrail tests above mean something."""
    ramp = [30.0 + day + (i % 2 * 2 - 1) for day in range(30) for i in range(_PER_DAY)]
    roller, _ = _run(
        _anchored(ramp, normal_days=6), policy=ROLLING, signal="request_rate", tolerance=1.5
    )
    assert _max_accepted_drift(roller) > 3 * _DRIFT_LIMIT


def test_two_shifts_within_24_hours_escalate_the_second() -> None:
    roller = _guarded(_anchored(_steps([33, 36], timedelta(hours=6))))
    assert roller.counts.new_level == 1
    assert roller.counts.escalated == 1


def test_bank_mode_never_accepts_anything() -> None:
    bank = replace(ROLLING_GUARDED, auto_accept=False)
    roller = _guarded(_anchored(_wobble(33, _PER_DAY)), policy=bank)
    assert roller.counts.new_level == 0
    assert roller.counts.escalated >= 1
