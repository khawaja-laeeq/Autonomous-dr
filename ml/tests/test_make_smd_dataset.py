"""SMD adapter + the harness's rows-backed windows and `smd` split.

Builds a tiny fake `ServerMachineDataset/` tree, so these tests never need
the real 466 MB download.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from ml.datasets.make_smd_dataset import (
    SIGNALS,
    START,
    STEP_SECONDS,
    WINDOW_SAMPLES,
    build,
    segments,
)
from ml.harness.evaluate import (
    _score_resource,
    _Tally,
    evaluate,
    load_fault_intervals,
    load_manifest,
    load_windows_for_resource,
)

_TRAIN_ROWS = 200
_TEST_ROWS = 200


def _row(value: float, spike_at: int | None = None) -> str:
    values = [0.5] * len(SIGNALS)
    if spike_at is not None:
        values[spike_at] = value
    return ",".join(f"{v:.6f}" for v in values)


def _fake_smd(root: Path, machines: dict[str, list[int]]) -> Path:
    """`machines` maps a name to its test labels; labelled rows spike smd_05."""
    smd = root / "src" / "ServerMachineDataset"
    for part in ("train", "test", "test_label"):
        (smd / part).mkdir(parents=True, exist_ok=True)
    for name, labels in machines.items():
        (smd / "train" / f"{name}.txt").write_text(
            "\n".join(_row(0.5) for _ in range(_TRAIN_ROWS)) + "\n", encoding="utf-8"
        )
        (smd / "test" / f"{name}.txt").write_text(
            "\n".join(_row(0.99, 5) if flag else _row(0.5) for flag in labels) + "\n",
            encoding="utf-8",
        )
        (smd / "test_label" / f"{name}.txt").write_text(
            "\n".join(str(flag) for flag in labels) + "\n", encoding="utf-8"
        )
    return root / "src"


def _labels(*runs: tuple[int, int]) -> list[int]:
    labels = [0] * _TEST_ROWS
    for first, last in runs:
        for i in range(first, last + 1):
            labels[i] = 1
    return labels


def test_segments_finds_each_contiguous_run() -> None:
    assert segments([0, 1, 1, 0, 0, 1, 0, 1]) == [(1, 2), (5, 5), (7, 7)]
    assert segments([]) == []
    assert segments([1, 1]) == [(0, 1)]


def test_build_writes_manifest_rows_and_one_label_per_segment(tmp_path: Path) -> None:
    source = _fake_smd(tmp_path, {"machine-1-1": _labels((50, 59), (120, 121))})
    manifest = build(source, "smdtest", tmp_path / "out")

    assert manifest["resources"] == ["machine-1-1"]
    assert manifest["episode_count"] == 2
    assert manifest["window_source"] == "rows"
    assert manifest["detector_signals"] == list(SIGNALS)
    assert manifest["train_windows"]["machine-1-1"] == _TRAIN_ROWS - (WINDOW_SAMPLES - 1)
    rows = (tmp_path / "out" / "smdtest" / "rows" / "machine-1-1.csv").read_text().splitlines()
    assert len(rows) == _TRAIN_ROWS + _TEST_ROWS

    labels = [
        json.loads(line)
        for line in (tmp_path / "out" / "smdtest" / "labels.jsonl").read_text().splitlines()
    ]
    first = labels[0]
    step = timedelta(seconds=STEP_SECONDS)
    assert first["start"] == (START + step * (_TRAIN_ROWS + 50)).isoformat()
    assert first["end"] == (START + step * (_TRAIN_ROWS + 60)).isoformat()
    assert first["affected"] == ["machine-1-1"]


def test_harness_builds_the_same_sliding_windows_from_rows(tmp_path: Path) -> None:
    source = _fake_smd(tmp_path, {"machine-1-1": _labels((50, 59))})
    build(source, "smdtest", tmp_path)

    windows = load_windows_for_resource("smdtest", "machine-1-1", tmp_path)
    assert len(windows) == _TRAIN_ROWS + _TEST_ROWS - (WINDOW_SAMPLES - 1)
    first = windows[0]
    assert first.start == START
    assert first.end == START + timedelta(seconds=STEP_SECONDS * (WINDOW_SAMPLES - 1))
    assert set(first.values) == set(SIGNALS)
    assert all(len(series) == WINDOW_SAMPLES for series in first.values.values())
    spike = windows[_TRAIN_ROWS + 50 - (WINDOW_SAMPLES - 1)]
    assert spike.values["smd_05"][-1] == 0.99


def test_smd_split_uses_the_train_file_as_train(tmp_path: Path) -> None:
    source = _fake_smd(tmp_path, {"machine-1-1": _labels((50, 59))})
    build(source, "smdtest", tmp_path)
    manifest = load_manifest("smdtest", tmp_path)
    windows = load_windows_for_resource("smdtest", "machine-1-1", tmp_path)
    tally = _Tally()
    _score_resource(
        "threshold",
        windows,
        load_fault_intervals("smdtest", tmp_path)["machine-1-1"],
        tally,
        {"signals": tuple(manifest["detector_signals"])},
        split_mode="smd",
        fixed_train_windows=manifest["train_windows"]["machine-1-1"],
    )
    assert tally.train_windows == manifest["train_windows"]["machine-1-1"]
    assert tally.test_windows == _TEST_ROWS


def test_detectors_read_smd_signals_from_the_manifest(tmp_path: Path) -> None:
    """Without the manifest's signal list every detector would see none of
    smd_00..smd_37 and fail to fit; with it, the threshold catches the spike."""
    source = _fake_smd(tmp_path, {"machine-1-1": _labels((50, 59))})
    build(source, "smdtest", tmp_path)
    result = evaluate("threshold", "smdtest", tmp_path, split_mode="smd")
    assert result.n_episodes == 1
    assert result.extra["episodes_detected"] == 1
