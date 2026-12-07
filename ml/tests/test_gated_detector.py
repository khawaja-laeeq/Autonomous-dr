"""Latest-reading gate -- `docs/notes/echo-gate-design.md`."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest

from core.models.domain import MetricWindow

pytest.importorskip("sklearn", reason="requires the ml extra")

from ml.detectors import REGISTRY, build  # noqa: E402
from ml.detectors.gated import FENCE_IQR, IForestGated  # noqa: E402

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _windows(samples: list[float]) -> list[MetricWindow]:
    """Sliding 12-sample windows, one new sample each -- the harness shape."""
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


def _alarm_runs(alarms: list[bool]) -> list[int]:
    runs, run = [], 0
    for alarm in [*alarms, False]:
        if alarm:
            run += 1
        elif run:
            runs.append(run)
            run = 0
    return runs


def test_registered_for_the_available_detectors() -> None:
    assert FENCE_IQR == 1.5
    assert "iforest_gated" in REGISTRY


def test_one_odd_reading_echoes_ungated_but_not_gated() -> None:
    """The measured NAB pattern: one spike, a 10-window alarm when ungated."""
    train = _noise(1500, seed=1)
    stream = _noise(200, seed=2)
    stream[100] = 95.0
    windows = _windows(train[-11:] + stream)

    plain = build("iforest")
    plain.fit(_windows(train))
    plain_runs = _alarm_runs([plain.is_anomaly(w) for w in windows])

    gated = build("iforest_gated")
    gated.fit(_windows(train))
    gated_runs = _alarm_runs([gated.is_anomaly(w) for w in windows])

    assert max(plain_runs, default=0) >= 8  # the echo exists without the gate
    assert max(gated_runs, default=0) == 0  # and is gone with it


def test_a_sustained_fault_still_alarms_through_the_gate() -> None:
    train = _noise(1500, seed=3)
    stream = _noise(200, seed=4)
    for i in range(100, 130):
        stream[i] = 90.0
    gated = build("iforest_gated")
    gated.fit(_windows(train))
    alarms = [gated.is_anomaly(w) for w in _windows(train[-11:] + stream)]
    assert sum(alarms[100:130]) >= 20


def test_batch_scoring_matches_window_by_window() -> None:
    train = _noise(800, seed=5)
    stream = _noise(150, seed=6)
    stream[60] = 95.0
    for i in range(100, 120):
        stream[i] = 85.0
    windows = _windows(train[-11:] + stream)
    one = IForestGated()
    one.fit(_windows(train))
    two = IForestGated()
    two.fit(_windows(train))
    sequential = [one.is_anomaly(w) for w in windows]
    batched = [two.is_breach(s) for s in two.score_batch(windows)]
    assert sequential == batched
