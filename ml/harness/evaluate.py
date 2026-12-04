"""The evaluation harness -- Week 10, and the highest-leverage thing in the ml/ tree.

Rules that must never be broken, because every number in your thesis depends on them:
  1. Time-based split. First 70% train, last 30% test. NEVER shuffle telemetry.
  2. Identical splits for every detector, every time.
  3. Report precision, recall, F1, false-positive rate, and detection delay in seconds
     (p50, p95, p99 -- NFR-P6).
  4. Bad results go in the table too.

How a detector is scored (event-based, because an operator cares about incidents,
not individual 5-minute points):
  * Each series gets its OWN detector instance (one model per resource), fitted on
    the train part with labelled anomaly windows removed -- "trained on normal
    telemetry" (US-13).
  * Event = one labelled anomaly whose labelled point is in the test part.
    TP = at least one alarm inside its window. FN = no alarm inside it.
  * FP = a run of consecutive alarms that lies completely outside every window.
  * precision = TP / (TP + FP), recall = TP / events, F1 from those.
  * false_positive_rate = alarmed normal points / normal points (point level).
  * delay = first alarm inside the window minus the labelled anomaly time, floored
    at 0 (an early warning counts as zero delay).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from core.interfaces import AnomalyDetector


@dataclass(frozen=True)
class EvalResult:
    """One row of the results table. Keep the field names stable -- the thesis
    tables and the dashboard both read them."""

    detector: str
    dataset_version: str
    precision: float
    recall: float
    f1: float
    false_positive_rate: float
    detection_delay_p50_s: float
    detection_delay_p95_s: float
    detection_delay_p99_s: float
    n_episodes: int
    seed: int = 0
    notes: str = ""
    extra: dict[str, float] = field(default_factory=dict)


def time_based_split(n: int, train_fraction: float = 0.7) -> tuple[slice, slice]:
    """Chronological split. The only splitting function allowed in this project."""
    cut = int(n * train_fraction)
    return slice(0, cut), slice(cut, n)


@dataclass
class SeriesOutcome:
    """Raw per-series output, kept so charts and tables come from the same run."""

    name: str
    test_timestamps: np.ndarray
    test_values: np.ndarray
    scores: np.ndarray
    alarms: np.ndarray
    tp: int = 0
    fn: int = 0
    fp: int = 0
    normal_points: int = 0
    alarmed_normal_points: int = 0
    delays_s: list[float] = field(default_factory=list)


def _alarm_runs(alarms: np.ndarray) -> list[tuple[int, int]]:
    """(start, end_inclusive) index pairs of consecutive True values."""
    runs: list[tuple[int, int]] = []
    start = None
    for i, a in enumerate(alarms):
        if a and start is None:
            start = i
        elif not a and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(alarms) - 1))
    return runs


def score_events(
    timestamps: np.ndarray,
    alarms: np.ndarray,
    windows: list[tuple[np.datetime64, np.datetime64]],
    points: list[np.datetime64],
) -> tuple[int, int, int, list[float], int, int]:
    """Event-based scoring for one series' test part.

    Returns (tp, fn, fp, delays_s, normal_points, alarmed_normal_points).
    """
    in_window = np.zeros(len(timestamps), dtype=bool)
    for start, end in windows:
        in_window |= (timestamps >= start) & (timestamps <= end)

    tp = fn = 0
    delays: list[float] = []
    if len(timestamps):
        for (start, end), point in zip(windows, points, strict=False):
            if not (timestamps[0] <= point <= timestamps[-1]):
                continue  # labelled point is not in this test part
            hit = np.flatnonzero(alarms & (timestamps >= start) & (timestamps <= end))
            if hit.size:
                tp += 1
                delay = (timestamps[hit[0]] - point) / np.timedelta64(1, "s")
                delays.append(max(float(delay), 0.0))
            else:
                fn += 1

    fp = sum(1 for s, e in _alarm_runs(alarms) if not in_window[s : e + 1].any())
    normal = int((~in_window).sum())
    alarmed_normal = int((alarms & ~in_window).sum())
    return tp, fn, fp, delays, normal, alarmed_normal


def persist(raw: np.ndarray, k: int) -> np.ndarray:
    """Alarm only when the raw alarm held for the last k windows (k=1: unchanged).

    The same "k in a row" confirmation the threshold baseline uses (PB-05), so an
    ML detector can be compared with and without it.
    """
    if k <= 1:
        return raw.astype(bool)
    out = np.zeros(len(raw), dtype=bool)
    run = 0
    for i, a in enumerate(raw):
        run = run + 1 if a else 0
        out[i] = run >= k
    return out


def _safe_div(a: float, b: float) -> float:
    return a / b if b else 0.0


def _pct(values: list[float], q: float) -> float:
    return float(np.percentile(values, q)) if values else float("nan")


def evaluate_series_set(
    detector_factory: Callable[[], AnomalyDetector],
    series_list: list,  # list[ml.datasets.nab.Series]; untyped to keep core-free imports
    to_windows: Callable[..., list],
    dataset_version: str,
    window_length: int = 12,
    train_fraction: float = 0.7,
    seed: int = 0,
    persistence: int = 1,
    label: str | None = None,
) -> tuple[EvalResult, list[SeriesOutcome]]:
    """Fit and score one detector on every series; aggregate into one EvalResult."""
    outcomes: list[SeriesOutcome] = []
    name = label or detector_factory().name
    for series in series_list:
        train, test = time_based_split(len(series), train_fraction)
        normal_mask = ~series.in_anomaly_window()

        train_windows = [
            w
            for w, i in zip(
                to_windows(series, window_length, train.start, train.stop),
                range(max(train.start, window_length - 1), train.stop),
                strict=True,
            )
            if normal_mask[i - window_length + 1 : i + 1].all()
        ]
        detector = detector_factory()
        detector.fit(train_windows)

        test_windows = to_windows(series, window_length, test.start, test.stop)
        batch = getattr(detector, "score_batch", None)
        scores = (
            np.asarray(batch(test_windows))
            if callable(batch)
            else np.array([detector.score(w) for w in test_windows])
        )
        alarms = persist(scores >= detector.decision_threshold, persistence)
        ts = series.timestamps[test.start : test.stop]
        tp, fn, fp, delays, normal, alarmed_normal = score_events(
            ts, alarms, series.anomaly_windows, series.anomaly_points
        )
        outcomes.append(
            SeriesOutcome(
                name=series.name,
                test_timestamps=ts,
                test_values=series.values[test.start : test.stop],
                scores=scores,
                alarms=alarms,
                tp=tp,
                fn=fn,
                fp=fp,
                normal_points=normal,
                alarmed_normal_points=alarmed_normal,
                delays_s=delays,
            )
        )

    tp = sum(o.tp for o in outcomes)
    fn = sum(o.fn for o in outcomes)
    fp = sum(o.fp for o in outcomes)
    delays = [d for o in outcomes for d in o.delays_s]
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    result = EvalResult(
        detector=name,
        dataset_version=dataset_version,
        precision=precision,
        recall=recall,
        f1=_safe_div(2 * precision * recall, precision + recall),
        false_positive_rate=_safe_div(
            sum(o.alarmed_normal_points for o in outcomes),
            sum(o.normal_points for o in outcomes),
        ),
        detection_delay_p50_s=_pct(delays, 50),
        detection_delay_p95_s=_pct(delays, 95),
        detection_delay_p99_s=_pct(delays, 99),
        n_episodes=tp + fn,
        seed=seed,
        notes=(
            f"window={window_length}, train={train_fraction:.0%} chronological, "
            f"persistence={persistence}"
        ),
        extra={"tp": tp, "fn": fn, "fp": fp, "series": len(outcomes)},
    )
    return result, outcomes


def evaluate(detector_name: str, dataset_version: str) -> EvalResult:
    """Score one registered detector on one dataset version."""
    # Imported here so `ml.harness` stays importable without the ML extras.
    import ml.detectors.iforest
    import ml.detectors.threshold  # noqa: F401  (registration side effect)
    from ml.datasets import nab
    from ml.detectors import build

    if dataset_version != nab.DATASET_VERSION:
        raise KeyError(f"unknown dataset {dataset_version!r}; known: [{nab.DATASET_VERSION!r}]")
    result, _ = evaluate_series_set(
        lambda: build(detector_name), nab.load_nab_aws(), nab.to_windows, dataset_version
    )
    return result
