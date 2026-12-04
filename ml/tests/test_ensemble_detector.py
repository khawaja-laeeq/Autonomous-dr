"""Majority-vote ensemble -- `docs/notes/ensemble-design.md`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from core.models.domain import MetricWindow

pytest.importorskip("torch", reason="requires the `ml` extra's torch pin")
pytest.importorskip("pyod", reason="requires the ml extra")
pytest.importorskip("sklearn", reason="requires the ml extra")

from ml.detectors import REGISTRY, build  # noqa: E402
from ml.detectors.ensemble import MEMBERS, VOTES_REQUIRED, EnsembleDetector  # noqa: E402

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _windows(levels: list[float]) -> list[MetricWindow]:
    return [
        MetricWindow(
            resource_id="r1",
            tenant_id="t1",
            start=_T0 + timedelta(minutes=i) - timedelta(seconds=55),
            end=_T0 + timedelta(minutes=i),
            step_seconds=5,
            values={"cpu_percent": [level + (j % 3) * 0.5 for j in range(12)]},
        )
        for i, level in enumerate(levels)
    ]


class _Fixed:
    """A member whose score and cut-off are set by the test."""

    def __init__(self, name: str, threshold: float) -> None:
        self.name = name
        self.decision_threshold = threshold
        self.scores: list[float] = []

    def score_batch(self, windows: list[MetricWindow]) -> list[float]:
        return self.scores[: len(windows)]


def _with_members(scores: dict[str, list[float]]) -> EnsembleDetector:
    detector = EnsembleDetector.__new__(EnsembleDetector)
    detector._consecutive_breaches = 0
    detector._required = 3
    detector._last_explain = {}
    members: list[Any] = []
    for name in MEMBERS:
        member = _Fixed(name, threshold=1.0)
        member.scores = scores[name]
        members.append(member)
    detector._members = members
    return detector


def test_registered_with_the_locked_members() -> None:
    assert "ensemble" in REGISTRY
    assert MEMBERS == ("iforest", "lstm", "pyod_ecod")
    assert VOTES_REQUIRED == 2


def test_score_is_the_number_of_member_votes() -> None:
    detector = _with_members(
        {"iforest": [0.0, 2.0, 2.0], "lstm": [0.0, 0.0, 2.0], "pyod_ecod": [0.0, 2.0, 2.0]}
    )
    assert detector.score_batch(_windows([1, 1, 1])) == [0.0, 2.0, 3.0]
    assert detector.explain()["votes"] == 3


def test_one_vote_is_never_a_breach_two_are() -> None:
    detector = _with_members({"iforest": [], "lstm": [], "pyod_ecod": []})
    assert not detector.is_breach(1.0)
    assert detector._consecutive_breaches == 0
    detector.is_breach(2.0)
    assert detector._consecutive_breaches == 1


def test_alarm_needs_three_consecutive_breaches() -> None:
    detector = _with_members({"iforest": [], "lstm": [], "pyod_ecod": []})
    assert [detector.is_breach(s) for s in (2.0, 3.0, 2.0, 0.0, 2.0)] == [
        False,
        False,
        True,
        False,
        False,
    ]


def test_fits_every_member_and_flags_a_clear_spike() -> None:
    levels = [30.0] * 300 + [95.0] * 20 + [30.0] * 20
    windows = _windows(levels)
    detector = build("ensemble")
    detector.fit(windows[:250])
    scores = detector.score_batch(windows[250:])
    alarms = [detector.is_breach(s) for s in scores]  # type: ignore[attr-defined]
    assert any(alarms[50:70])
    assert not any(alarms[10:45])
