"""Unit tests for the Week 10 detectors and the event-based scoring."""

from datetime import UTC, datetime, timedelta

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")

from core.models.domain import MetricWindow  # noqa: E402
from ml.detectors import build  # noqa: E402
from ml.detectors.iforest import IsolationForestDetector  # noqa: E402
from ml.detectors.threshold import ThresholdDetector  # noqa: E402
from ml.harness.evaluate import persist, score_events  # noqa: E402

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def window(values: list[float], signal: str = "cpu_utilization") -> MetricWindow:
    return MetricWindow(
        resource_id="r1",
        tenant_id="t1",
        start=T0,
        end=T0 + timedelta(minutes=5 * (len(values) - 1)),
        step_seconds=300,
        values={signal: values},
    )


def test_registry_builds_both_detectors() -> None:
    assert isinstance(build("threshold"), ThresholdDetector)
    assert isinstance(build("iforest"), IsolationForestDetector)


def test_threshold_needs_three_consecutive_breaches() -> None:
    det = ThresholdDetector(limits={"cpu_utilization": (0.0, 80.0)})
    assert not det.is_anomaly(window([50, 50, 50, 90, 90]))  # two in a row
    assert det.is_anomaly(window([50, 50, 90, 90, 90]))  # three in a row
    assert not det.is_anomaly(window([90, 90, 90, 50, 90]))  # run broken at the end
    assert det.explain()["signal"] == "cpu_utilization"


def test_threshold_learns_limits_from_normal_data() -> None:
    rng = np.random.default_rng(0)
    det = ThresholdDetector(k=3.0)
    det.fit([window([float(v)]) for v in rng.normal(50, 2, size=500)])
    low, high = det.limits["cpu_utilization"]
    assert 40 < low < 50 < high < 60


def test_iforest_scores_a_spike_above_normal() -> None:
    rng = np.random.default_rng(0)
    normal = [window(list(rng.normal(50, 1, size=12))) for _ in range(300)]
    det = IsolationForestDetector(n_estimators=50)
    det.fit(normal)
    spike = window([50.0] * 11 + [95.0])
    assert det.score(spike) > det.score(normal[0])
    assert det.is_anomaly(spike)
    assert np.allclose(
        det.score_batch([spike, normal[0]]), [det.score(spike), det.score(normal[0])]
    )
    assert "top_features" in det.explain()


def test_persist_requires_k_in_a_row() -> None:
    raw = np.array([1, 1, 0, 1, 1, 1, 1], dtype=bool)
    assert persist(raw, 1).tolist() == raw.tolist()
    assert persist(raw, 3).tolist() == [False, False, False, False, False, True, True]


def test_score_events_counts_tp_fn_fp_and_delay() -> None:
    ts = np.array(
        [np.datetime64("2026-01-01T00:00") + np.timedelta64(5 * i, "m") for i in range(20)]
    )
    windows = [(ts[2], ts[6]), (ts[12], ts[15])]
    points = [ts[4], ts[13]]
    alarms = np.zeros(20, dtype=bool)
    alarms[[5, 9, 10]] = True  # hit window 1 (5 min late), one FP run, miss window 2
    tp, fn, fp, delays, normal, alarmed_normal = score_events(ts, alarms, windows, points)
    assert (tp, fn, fp) == (1, 1, 1)
    assert delays == [300.0]
    assert normal == 11 and alarmed_normal == 2
