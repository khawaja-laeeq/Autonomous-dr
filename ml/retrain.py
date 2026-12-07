"""Nightly retrain with a promotion gate -- `docs/notes/model-registry-design.md`.

`nightly_retrain()` fits a candidate on the refit data minus its last 24 h,
then promotes it only if it raises no more alarms than the live model on that
held-out day and still catches every recorded incident the live model
catches. Otherwise the candidate is kept as `rejected` and the live model
keeps serving -- the automatic rollback.
"""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import Any

from core.interfaces.anomaly_detector import AnomalyDetector
from core.models.domain import MetricWindow
from ml.detectors import build
from ml.registry import ModelRegistry, ModelVersion


@dataclass(frozen=True)
class GatePolicy:
    """Section 3 of the design note, locked."""

    holdout: timedelta = timedelta(hours=24)
    #: candidate holdout alarms must be <= this x live holdout alarms
    max_alarm_ratio: float = 1.0


GATE = GatePolicy()


@dataclass(frozen=True)
class GateResult:
    passed: bool
    candidate_holdout_alarms: int
    live_holdout_alarms: int
    incidents_live_caught: int
    incidents_candidate_caught: int
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RetrainOutcome:
    version: ModelVersion
    promoted: bool
    gate: GateResult | None


def _alarms(detector: AnomalyDetector, windows: list[MetricWindow]) -> list[bool]:
    """Replay on a copy, so the caller's detector (possibly the live one)
    keeps its own breach counter untouched."""
    replay = copy.deepcopy(detector)
    reset = getattr(replay, "reset", None)
    if callable(reset):
        reset()
    return [bool(replay.is_anomaly(w)) for w in windows]


def gate(
    candidate: AnomalyDetector,
    live: AnomalyDetector,
    holdout: list[MetricWindow],
    incidents: list[list[MetricWindow]],
    policy: GatePolicy = GATE,
) -> GateResult:
    candidate_alarms = sum(_alarms(candidate, holdout))
    live_alarms = sum(_alarms(live, holdout))
    live_caught = [any(_alarms(live, incident)) for incident in incidents]
    candidate_caught = [any(_alarms(candidate, incident)) for incident in incidents]

    reasons: list[str] = []
    if candidate_alarms > policy.max_alarm_ratio * live_alarms:
        reasons.append(
            f"more false alarms on the held-out day: {candidate_alarms} vs {live_alarms}"
        )
    lost = [
        i
        for i, (was, now) in enumerate(zip(live_caught, candidate_caught, strict=True))
        if was and not now
    ]
    if lost:
        reasons.append(f"misses {len(lost)} recorded incident(s) the live model catches: {lost}")
    return GateResult(
        passed=not reasons,
        candidate_holdout_alarms=candidate_alarms,
        live_holdout_alarms=live_alarms,
        incidents_live_caught=sum(live_caught),
        incidents_candidate_caught=sum(candidate_caught),
        reasons=reasons,
    )


def nightly_retrain(
    registry: ModelRegistry,
    resource_id: str,
    detector_name: str,
    refit_data: list[MetricWindow],
    incidents: list[list[MetricWindow]] | None = None,
    detector_kwargs: dict[str, Any] | None = None,
    policy: GatePolicy = GATE,
) -> RetrainOutcome:
    """Fit, save, gate, then promote or reject one resource's candidate.

    `refit_data` is the label-free refit data (rolling design, section 4),
    oldest first. `incidents` are the windows of past recorded incidents.
    """
    if len(refit_data) < 2:
        raise ValueError(f"{resource_id}: need at least 2 refit windows")
    cutoff = refit_data[-1].end - policy.holdout
    live = registry.live(resource_id)
    # First model: nothing to compare against, so train on everything.
    train = refit_data if live is None else [w for w in refit_data if w.end <= cutoff]
    holdout = [] if live is None else [w for w in refit_data if w.end > cutoff]
    if len(train) < 2:
        raise ValueError(f"{resource_id}: fewer than 2 windows before the holdout")

    candidate = build(detector_name, **(detector_kwargs or {}))
    candidate.fit(train, None)
    saved = registry.save(resource_id, candidate, data_end=train[-1].end, train_windows=len(train))
    if live is None:
        version = registry.promote(resource_id, saved.version, {"bootstrap": True})
        return RetrainOutcome(version=version, promoted=True, gate=None)

    result = gate(candidate, live, holdout, incidents or [], policy)
    if result.passed:
        version = registry.promote(resource_id, saved.version, asdict(result))
    else:
        version = registry.reject(resource_id, saved.version, asdict(result))
    return RetrainOutcome(version=version, promoted=result.passed, gate=result)
