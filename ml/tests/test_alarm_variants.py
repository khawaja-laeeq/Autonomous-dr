"""Per-model alarm fixes -- `docs/notes/per-model-alarm-fixes-design.md`."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from core.models.domain import MetricWindow

pytest.importorskip("torch", reason="requires the `ml` extra's torch pin")
pytest.importorskip("pyod", reason="requires the ml extra")

from ml.detectors import REGISTRY, build  # noqa: E402
from ml.detectors.variants import K_OF_N, IForestLoo, _Hysteresis, _KofN  # noqa: E402

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _windows(samples: list[float]) -> list[MetricWindow]:
    return [
        MetricWindow(
            resource_id="r1",
            tenant_id="t1",
            start=_T0 + timedelta(minutes=5 * (i - 11)),
            end=_T0 + timedelta(minutes=5 * i),
            step_seconds=300,
            values={"cpu_percent": samples[i - 11 : i + 1]},
        )
        for i in range(11, len(samples))
    ]


def _noise(n: int, seed: int) -> list[float]:
    rng = random.Random(seed)
    return [rng.gauss(40.0, 3.0) for _ in range(n)]


class _Scripted:
    """A wrapped detector whose scores the test sets directly."""

    name = "scripted"
    decision_threshold = 1.0

    def fit(self, X: Any, X_val: Any = None) -> None: ...

    def score_batch(self, windows: list[MetricWindow]) -> list[float]:
        return [0.0] * len(windows)

    def explain(self) -> dict[str, Any]:
        return {}


def _wrap(cls: Any, **attrs: Any) -> Any:
    detector = cls.__new__(cls)
    detector._inner = _Scripted()
    detector._consecutive_breaches = 0
    detector._required = 3
    for key, value in attrs.items():
        setattr(detector, key, value)
    return detector


def test_all_variants_are_registered() -> None:
    for name in (
        "lstm_v2_hold",
        "pyod_ecod_hyst",
        "lstm_v2_hyst",
        "pyod_ecod_3of5",
        "lstm_v2_3of5",
        "iforest_loo",
    ):
        assert name in REGISTRY


# -- B: two lines ----------------------------------------------------------------


def test_two_lines_keep_a_flickering_fault_in_breach() -> None:
    detector = _wrap(_Hysteresis, lower_line=0.5, _in_band=False)
    # Above the cut-off, then hovering between the lines, then normal.
    scores = [1.5, 0.8, 1.2, 0.7, 0.9, 0.2, 0.9]
    breaches = [detector._raw_breach(s) for s in scores]
    assert breaches == [True, True, True, True, True, False, False]


# -- C: 3 of 5 -------------------------------------------------------------------


def test_three_of_five_tolerates_gaps_that_break_three_in_a_row() -> None:
    assert K_OF_N == (3, 5)
    from collections import deque

    detector = _wrap(_KofN, _recent=deque(maxlen=5))
    scores = [2.0, 0.0, 2.0, 0.0, 2.0]  # breach, gap, breach, gap, breach
    alarms = [detector.is_breach(s) for s in scores]
    assert alarms[-1] is True  # 3 of the last 5
    assert not any(alarms[:-1])


# -- D: leave-one-out --------------------------------------------------------------


def test_loo_drops_a_one_reading_echo_but_keeps_a_pattern() -> None:
    pytest.importorskip("sklearn", reason="requires the ml extra")
    train = _noise(1500, seed=1)
    loo = IForestLoo()
    loo.fit(_windows(train))
    plain: Any = build("iforest")
    plain.fit(_windows(train))

    spike = _noise(12, seed=2)
    spike[3] = 95.0  # one odd reading, no longer the newest: an echo
    pattern = [55.0 + i for i in range(12)]  # the whole hour shifted up

    echo_window = _windows(train[-11:] + spike)[-1]
    pattern_window = _windows(train[-11:] + pattern)[-1]
    threshold = plain.decision_threshold
    assert plain.score(echo_window) > threshold  # the echo exists
    assert loo.score(echo_window) <= threshold  # and is dropped
    assert loo.score(pattern_window) > threshold  # the pattern stays


# -- A: LSTM hold ------------------------------------------------------------------


def test_lstm_hold_keeps_alarming_through_a_long_fault() -> None:
    train = _noise(600, seed=3)
    stream = _noise(200, seed=4)
    for i in range(100, 160):
        stream[i] = 80.0  # a 60-window fault
    windows = _windows(train[-11:] + stream)

    plain: Any = build("lstm_v2")
    plain.fit(_windows(train))
    hold: Any = build("lstm_v2_hold")
    hold.fit(_windows(train))

    plain_breaches = [s > plain.decision_threshold for s in plain.score_batch(windows)]
    hold_breaches = [s > hold.decision_threshold for s in hold.score_batch(windows)]
    # Holding the context never makes it alarm less late in the fault. (This
    # toy fault is too far from anything the model learned for the plain
    # LSTM to "get used to it" -- the flicker it fixes was measured on real
    # data, and is judged on nab-aws / smd, not here.)
    assert sum(hold_breaches[130:160]) >= sum(plain_breaches[130:160])
    assert sum(hold_breaches[130:160]) >= 25


def test_lstm_hold_batch_matches_window_by_window() -> None:
    train = _noise(400, seed=5)
    stream = _noise(80, seed=6)
    for i in range(40, 55):
        stream[i] = 75.0
    windows = _windows(train[-11:] + stream)
    one: Any = build("lstm_v2_hold")
    one.fit(_windows(train))
    batched = one.score_batch(windows)
    sequential = [one.score(w) for w in windows]
    assert batched == pytest.approx(sequential)
