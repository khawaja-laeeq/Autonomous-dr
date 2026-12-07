"""Tests for ml/datasets/make_nab_dataset.py."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ml.datasets.make_nab_dataset import WINDOW_SAMPLES, generate

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _write_nab_fixture(root: Path, n_rows: int = 20) -> Path:
    """A minimal NAB-shaped checkout: one cpu file, one net_in file, one
    labelled window on the cpu file only."""
    data_dir = root / "data" / "realAWSCloudwatch"
    data_dir.mkdir(parents=True)

    cpu_rows = [(_T0 + timedelta(minutes=5 * i), 42.0 + i) for i in range(n_rows)]
    with (data_dir / "ec2_cpu_utilization_24ae8d.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp", "value"])
        for ts, value in cpu_rows:
            writer.writerow([ts.isoformat(), value])

    net_rows = [(_T0 + timedelta(minutes=5 * i), 300.0 * (i + 1)) for i in range(n_rows)]
    with (data_dir / "ec2_network_in_257a54.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp", "value"])
        for ts, value in net_rows:
            writer.writerow([ts.isoformat(), value])

    labels_dir = root / "labels"
    labels_dir.mkdir(parents=True)
    window_start = cpu_rows[-2][0]
    window_end = cpu_rows[-1][0]
    (labels_dir / "combined_windows.json").write_text(
        json.dumps(
            {
                "realAWSCloudwatch/ec2_cpu_utilization_24ae8d.csv": [
                    [window_start.isoformat(), window_end.isoformat()]
                ]
            }
        )
    )
    return root


_FILE_MAP = {
    "ec2_cpu_utilization_24ae8d.csv": ("cpu_percent", 1.0),
    "ec2_network_in_257a54.csv": ("net_in_bytes", 300.0),
}


def test_cpu_percent_is_unscaled(tmp_path: Path) -> None:
    source = _write_nab_fixture(tmp_path / "NAB")
    out_dir = tmp_path / "out" / "nab-aws"
    out_dir.mkdir(parents=True)
    generate(source, out_dir, file_map=_FILE_MAP)

    rows = [
        json.loads(line)
        for line in (out_dir / "windows.jsonl").read_text().splitlines()
        if line.strip()
    ]
    cpu_rows = [r for r in rows if r["resource_id"] == "ec2_cpu_utilization_24ae8d"]
    assert cpu_rows
    # Last raw value is 42.0 + 19 = 61.0, divisor 1.0 -- unchanged.
    assert cpu_rows[-1]["values"]["cpu_percent"][-1] == 61.0


def test_net_in_bytes_is_divided_by_300(tmp_path: Path) -> None:
    source = _write_nab_fixture(tmp_path / "NAB")
    out_dir = tmp_path / "out" / "nab-aws"
    out_dir.mkdir(parents=True)
    generate(source, out_dir, file_map=_FILE_MAP)

    rows = [
        json.loads(line)
        for line in (out_dir / "windows.jsonl").read_text().splitlines()
        if line.strip()
    ]
    net_rows = [r for r in rows if r["resource_id"] == "ec2_network_in_257a54"]
    assert net_rows
    # Last raw value is 300.0 * 20 = 6000.0; /300 -> 20.0 bytes/s.
    assert net_rows[-1]["values"]["net_in_bytes"][-1] == 20.0


def test_window_has_exactly_window_samples_history(tmp_path: Path) -> None:
    source = _write_nab_fixture(tmp_path / "NAB")
    out_dir = tmp_path / "out" / "nab-aws"
    out_dir.mkdir(parents=True)
    generate(source, out_dir, file_map=_FILE_MAP)

    rows = [
        json.loads(line)
        for line in (out_dir / "windows.jsonl").read_text().splitlines()
        if line.strip()
    ]
    for row in rows:
        signal = next(iter(row["values"]))
        assert len(row["values"][signal]) == WINDOW_SAMPLES


def test_labelled_window_is_attached_to_the_right_resource_only(tmp_path: Path) -> None:
    source = _write_nab_fixture(tmp_path / "NAB")
    out_dir = tmp_path / "out" / "nab-aws"
    out_dir.mkdir(parents=True)
    generate(source, out_dir, file_map=_FILE_MAP)

    labels = [
        json.loads(line)
        for line in (out_dir / "labels.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert len(labels) == 1
    assert labels[0]["target"] == "ec2_cpu_utilization_24ae8d"
    assert labels[0]["affected"] == ["ec2_cpu_utilization_24ae8d"]
    assert labels[0]["shape"] == "cpu_percent"


def test_manifest_records_units_and_split_protocol(tmp_path: Path) -> None:
    source = _write_nab_fixture(tmp_path / "NAB")
    out_dir = tmp_path / "out" / "nab-aws"
    out_dir.mkdir(parents=True)
    manifest = generate(source, out_dir, file_map=_FILE_MAP)

    assert manifest["split_protocol"]["mode"] == "nab"
    assert manifest["split_protocol"]["train_fraction"] == 0.15
    assert "net_in_bytes" in manifest["unit_conversion"]
    assert set(manifest["resources"]) == {
        "ec2_cpu_utilization_24ae8d",
        "ec2_network_in_257a54",
    }
