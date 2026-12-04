"""CUSUM -- `docs/notes/cusum-design.md`."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

from core.models.domain import MetricWindow
from ml.detectors import REGISTRY
from ml.detectors.cusum import CusumDetector, CusumV2Detector, H, K

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _windows(samples: list[float]) -> list[MetricWindow]:
    """Sliding 12-sample windows, one new sample each -- the harness shape."""
    return [
        MetricWindow(
            resource_id="r1",
            tenant_id="t1",
            start=_T0 + timedelta(seconds=20 * (i - 11)),
            end=_T0 + timedelta(seconds=20 * i),
            step_seconds=20,
            values={"cpu_percent": samples[i - 11 : i + 1]},
        )
        for i in range(11, len(samples))
    ]


def _noise(n: int, mean: float = 40.0, sd: float = 10.0, seed: int = 1) -> list[float]:
    rng = random.Random(seed)
    return [rng.gauss(mean, sd) for _ in range(n)]


def _alarms(detector: CusumDetector, windows: list[MetricWindow]) -> list[bool]:
    return [detector.is_anomaly(w) for w in windows]


def test_registered_with_the_locked_textbook_settings() -> None:
    assert REGISTRY["cusum"] is CusumDetector
    assert (K, H) == (0.5, 5.0)


def test_catches_a_small_step_that_no_single_window_shows() -> None:
    """+15 on sd 10 (the simulator's small_step) for 15 samples."""
    train = _noise(2000, seed=1)
    stream = _noise(300, seed=2)
    for i in range(200, 215):
        stream[i] += 15.0
    detector = CusumDetector()
    detector.fit(_windows(train))
    alarms = _alarms(detector, _windows(train[-11:] + stream))
    assert any(alarms[200:230])


def test_stays_mostly_quiet_on_normal_noise() -> None:
    train = _noise(2000, seed=3)
    detector = CusumDetector()
    detector.fit(_windows(train))
    alarms = _alarms(detector, _windows(train[-11:] + _noise(2000, seed=4)))
    assert sum(alarms) / len(alarms) < 0.05


def test_catches_a_slow_downward_drift_too() -> None:
    train = _noise(2000, seed=5)
    drift = [x - 0.05 * i for i, x in enumerate(_noise(400, seed=6))]
    detector = CusumDetector()
    detector.fit(_windows(train))
    assert any(_alarms(detector, _windows(train[-11:] + drift)))
    assert detector.explain()["direction"] == "down"


def test_scoring_the_same_window_twice_does_not_double_count() -> None:
    detector = CusumDetector()
    detector.fit(_windows(_noise(500)))
    window = _windows([90.0] * 12)[0]
    first = detector.score(window)
    assert detector.score(window) == first


def test_reset_clears_hysteresis_but_keeps_the_evidence() -> None:
    detector = CusumDetector()
    detector.fit(_windows(_noise(500)))
    windows = _windows([90.0] * 30)
    for w in windows[:10]:
        detector.is_anomaly(w)
    before = detector._last_score
    detector.reset()
    assert detector._consecutive_breaches == 0
    assert detector.score(windows[10]) > before


# -- version 2 (docs/notes/cusum-v2-design.md) ----------------------------------


def _daily(n: int, seed: int, amplitude: float = 20.0) -> list[float]:
    """40 +/- noise, plus a daily cycle -- one sample every 20 s."""
    import math

    rng = random.Random(seed)
    per_day = 86_400 // 20
    return [
        40.0 + amplitude * math.sin(2 * math.pi * i / per_day) + rng.gauss(0.0, 3.0)
        for i in range(n)
    ]


def test_v2_is_far_quieter_than_v1_on_a_daily_cycle() -> None:
    per_day = 86_400 // 20
    train = _daily(3 * per_day, seed=10)
    stream = train[-11:] + _daily(per_day, seed=11)
    v1, v2 = CusumDetector(), CusumV2Detector()
    v1.fit(_windows(train))
    v2.fit(_windows(train))
    windows = _windows(stream)
    v1_rate = sum(_alarms(v1, windows)) / len(windows)
    v2_rate = sum(_alarms(v2, windows)) / len(windows)
    assert v1_rate > 0.3  # version 1's failure, reproduced
    assert v2_rate < 0.05


def test_v2_still_catches_a_small_step_on_a_daily_cycle() -> None:
    per_day = 86_400 // 20
    train = _daily(3 * per_day, seed=12)
    stream = _daily(per_day, seed=13)
    for i in range(2000, 2015):
        stream[i] += 15.0  # the simulator's small_step against sd 3 here
    v2 = CusumV2Detector()
    v2.fit(_windows(train))
    alarms = _alarms(v2, _windows(train[-11:] + stream))
    assert any(alarms[2000:2030])


def test_v2_restarts_after_an_alarm_so_it_does_not_stay_on() -> None:
    train = _noise(2000, seed=14)
    stream = _noise(400, seed=15)
    for i in range(100, 110):
        stream[i] += 40.0  # a short excursion
    v2 = CusumV2Detector()
    v2.fit(_windows(train))
    alarms = _alarms(v2, _windows(train[-11:] + stream))
    assert any(alarms[100:120])
    assert not any(alarms[150:])  # v1 would still be in alarm here
