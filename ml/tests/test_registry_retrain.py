"""Model registry + gated nightly retrain -- `docs/notes/model-registry-design.md`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from core.models.domain import MetricWindow
from ml.detectors import build
from ml.registry import LIVE, REJECTED, RETIRED, ModelRegistry
from ml.retrain import gate, nightly_retrain

_T0 = datetime(2026, 1, 1, tzinfo=UTC)
_STEP = timedelta(minutes=5)


def _windows(levels: list[float], offset: int = 0) -> list[MetricWindow]:
    return [
        MetricWindow(
            resource_id="r1",
            tenant_id="t1",
            start=_T0 + (offset + i) * _STEP - timedelta(seconds=55),
            end=_T0 + (offset + i) * _STEP,
            step_seconds=5,
            values={"cpu_percent": [level + (j % 3) for j in range(12)]},
        )
        for i, level in enumerate(levels)
    ]


def _fitted(levels: list[float]) -> object:
    detector = build("threshold")
    detector.fit(_windows(levels))
    return detector


_DAY = int(timedelta(days=1) / _STEP)


# -- registry ----------------------------------------------------------------


def test_save_promote_and_reload_from_a_fresh_registry(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    detector = build("threshold")
    detector.fit(_windows([30.0] * 50))
    v1 = registry.save("r1", detector, train_windows=50)
    registry.promote("r1", v1.version)

    reopened = ModelRegistry(tmp_path)
    assert reopened.live_version("r1") is not None
    live = reopened.live("r1")
    assert live is not None
    window = _windows([90.0])[0]
    assert live.score(window) == detector.score(window)


def test_promoting_retires_the_previous_live_version(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    for _ in range(2):
        detector = build("threshold")
        detector.fit(_windows([30.0] * 20))
        registry.promote("r1", registry.save("r1", detector).version)
    statuses = [v.status for v in registry.history("r1")]
    assert statuses == [RETIRED, LIVE]


def test_rollback_restores_the_previous_model_and_does_not_bounce_back(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    for _ in range(3):
        detector = build("threshold")
        detector.fit(_windows([30.0] * 20))
        registry.promote("r1", registry.save("r1", detector).version)

    assert registry.rollback("r1").version == 2
    assert registry.rollback("r1").version == 1
    statuses = {v.version: v.status for v in registry.history("r1")}
    assert statuses == {1: LIVE, 2: REJECTED, 3: REJECTED}
    with pytest.raises(LookupError):
        registry.rollback("r1")


def test_resource_ids_cannot_escape_the_registry_root(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path / "reg")
    detector = build("threshold")
    detector.fit(_windows([30.0] * 20))
    registry.save("../../evil", detector)
    assert all(tmp_path / "reg" in p.parents for p in tmp_path.rglob("*.pkl"))


# -- gate ----------------------------------------------------------------------


def test_gate_rejects_a_candidate_with_more_holdout_alarms() -> None:
    live = _fitted([30.0] * 100 + [50.0] * 100)  # knows both levels
    candidate = _fitted([30.0] * 200)  # only knows 30
    holdout = _windows([50.0] * 30)
    result = gate(candidate, live, holdout, [])  # type: ignore[arg-type]
    assert not result.passed
    assert result.candidate_holdout_alarms > result.live_holdout_alarms


def test_gate_rejects_a_candidate_that_misses_a_recorded_incident() -> None:
    live = _fitted([30.0] * 200)
    candidate = _fitted([30.0] * 100 + [95.0] * 100)  # learned the fault as normal
    incident = _windows([95.0] * 10)
    result = gate(candidate, live, _windows([30.0] * 30), [incident])  # type: ignore[arg-type]
    assert not result.passed
    assert result.incidents_live_caught == 1
    assert result.incidents_candidate_caught == 0


def test_gate_replays_copies_and_leaves_the_live_streak_alone() -> None:
    live = _fitted([30.0] * 200)
    live.is_anomaly(_windows([95.0])[0])  # type: ignore[attr-defined]
    before = live._consecutive_breaches  # type: ignore[attr-defined]
    gate(_fitted([30.0] * 200), live, _windows([95.0] * 5), [])  # type: ignore[arg-type]
    assert live._consecutive_breaches == before  # type: ignore[attr-defined]


# -- nightly_retrain -----------------------------------------------------------


def test_first_model_is_promoted_without_a_gate(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    outcome = nightly_retrain(registry, "r1", "threshold", _windows([30.0] * _DAY))
    assert outcome.promoted and outcome.gate is None
    assert registry.live_version("r1") == outcome.version


def test_a_worse_retrain_is_rejected_and_the_live_model_keeps_serving(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    nightly_retrain(registry, "r1", "threshold", _windows([30.0] * _DAY))
    live_before = registry.live_version("r1")

    # A new day where a fault ran for hours and nobody flagged it: the
    # candidate learns 95 as normal and would stop catching that incident.
    bad_day = _windows([30.0] * 10 + [95.0] * (2 * _DAY), offset=_DAY)
    incident = _windows([95.0] * 12, offset=10 * _DAY)
    outcome = nightly_retrain(registry, "r1", "threshold", bad_day, incidents=[incident])

    assert not outcome.promoted
    assert outcome.version.status == REJECTED
    assert registry.live_version("r1") == live_before


def test_an_equal_or_better_retrain_is_promoted(tmp_path: Path) -> None:
    registry = ModelRegistry(tmp_path)
    nightly_retrain(registry, "r1", "threshold", _windows([30.0] * _DAY))
    outcome = nightly_retrain(registry, "r1", "threshold", _windows([30.0] * 3 * _DAY, offset=_DAY))
    assert outcome.promoted
    assert [v.status for v in registry.history("r1")] == [RETIRED, LIVE]


@pytest.mark.parametrize("name", ["iforest", "pyod_ecod", "lstm", "ensemble"])
def test_learned_models_round_trip_through_the_registry(tmp_path: Path, name: str) -> None:
    pytest.importorskip("torch", reason="requires the `ml` extra's torch pin")
    pytest.importorskip("pyod", reason="requires the ml extra")
    windows = _windows([30.0 + (i % 7) for i in range(120)])
    detector = build(name)
    detector.fit(windows[:100])
    registry = ModelRegistry(tmp_path)
    registry.promote("r1", registry.save("r1", detector).version)
    reloaded = registry.live("r1")
    assert reloaded is not None
    assert [reloaded.score(w) for w in windows[100:]] == [detector.score(w) for w in windows[100:]]
