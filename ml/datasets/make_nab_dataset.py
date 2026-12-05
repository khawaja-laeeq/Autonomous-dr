"""NAB adapter -- builds the `nab-aws` dataset from a local NAB checkout.

Design frozen in `docs/notes/nab-design.md` before this ran on real data; this
module is that design, implemented. Reads `--source` (a shallow clone of
https://github.com/numenta/NAB, never copied into this repo -- see the design
doc) and writes `ml/datasets/<version>/` in the usual layout:

    windows.jsonl        one rolling MetricWindow per resource per 5-min tick
    labels.jsonl         one ground-truth row per NAB labelled anomaly window
    labels.schema.json   the label format (committed)
    manifest.json        source, file map, units, split protocol (committed)

`windows.jsonl`/`labels.jsonl` are gitignored, same as every other dataset
version (`ml/datasets/README.md`).

**One file, one signal, one resource.** Each NAB `realAWSCloudwatch` file
becomes exactly one `MetricWindow.values` key -- there is no cross-signal
correlation to exercise here, unlike the 19-wide simulator vector
(`docs/notes/nab-design.md`, "Limitation").

**Units.** `net_in_bytes` and `request_rate` are NAB 5-minute bucket sums;
`FILE_SIGNAL_MAP`'s divisor (300) converts each to a per-second rate.
`cpu_percent` is untouched (divisor 1.0).
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

WINDOW_SAMPLES = 12  # 1 hour at NAB's 5-minute step
EXPECTED_STEP_SECONDS = 300

_DATA_FILES = ("windows.jsonl", "labels.jsonl", "manifest.json", "labels.schema.json")

#: realAWSCloudwatch file -> (canonical signal, divisor). 14 of 17 files map;
#: the other 3 are excluded (docs/notes/nab-design.md, "Files").
FILE_SIGNAL_MAP: dict[str, tuple[str, float]] = {
    "ec2_cpu_utilization_24ae8d.csv": ("cpu_percent", 1.0),
    "ec2_cpu_utilization_53ea38.csv": ("cpu_percent", 1.0),
    "ec2_cpu_utilization_5f5533.csv": ("cpu_percent", 1.0),
    "ec2_cpu_utilization_77c1ca.csv": ("cpu_percent", 1.0),
    "ec2_cpu_utilization_825cc2.csv": ("cpu_percent", 1.0),
    "ec2_cpu_utilization_ac20cd.csv": ("cpu_percent", 1.0),
    # No labelled windows in combined_windows.json -- kept for false-alarm
    # counts only, not for the caught/total-anomalies tally.
    "ec2_cpu_utilization_c6585a.csv": ("cpu_percent", 1.0),
    "ec2_cpu_utilization_fe7f93.csv": ("cpu_percent", 1.0),
    "rds_cpu_utilization_cc0c53.csv": ("cpu_percent", 1.0),
    "rds_cpu_utilization_e47b3b.csv": ("cpu_percent", 1.0),
    "ec2_network_in_257a54.csv": ("net_in_bytes", 300.0),
    "ec2_network_in_5abac7.csv": ("net_in_bytes", 300.0),
    "iio_us-east-1_i-a2eb1cd9_NetworkIn.csv": ("net_in_bytes", 300.0),
    "elb_request_count_8c0756.csv": ("request_rate", 300.0),
}

#: Excluded files and why -- documented, never silently dropped.
_NO_DISK_SIGNAL = "no matching signal (schema's disk_io_ops is ops/s, this is bytes)"
EXCLUDED_FILES: dict[str, str] = {
    "ec2_disk_write_bytes_1ef3de.csv": _NO_DISK_SIGNAL,
    "ec2_disk_write_bytes_c0d644.csv": _NO_DISK_SIGNAL,
    "grok_asg_anomaly.csv": "unknown/undocumented metric",
}

_LABEL_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "NAB labelled-window ground truth",
    "description": (
        "One row per NAB `combined_windows.json` anomaly window. `start`/`end` "
        "are that window's exact bounds; a MetricWindow whose latest sample "
        "falls in [start, end) for the resource in `affected` is anomalous "
        "(ml/harness/evaluate.py's `_fault_at` convention, unchanged for NAB)."
    ),
    "type": "object",
    "required": ["episode", "shape", "fault_type", "target", "affected", "start", "end"],
    "additionalProperties": False,
    "properties": {
        "episode": {"type": "integer", "minimum": 0, "description": "unique across the dataset"},
        "shape": {"type": "string", "description": "the mapped canonical signal name"},
        "fault_type": {"type": "string", "description": "always nab_labelled_anomaly"},
        "target": {"type": "string", "description": "resource_id (the source NAB file's stem)"},
        "tenant_id": {"type": "string"},
        "region": {"type": "string"},
        "affected": {"type": "array", "items": {"type": "string"}},
        "start": {"type": "string", "format": "date-time"},
        "end": {"type": "string", "format": "date-time"},
        "duration_seconds": {"type": "integer", "minimum": 1},
        "source_file": {"type": "string", "description": "NAB relative path this row came from"},
    },
}

TENANT_ID = "nab"
REGION = "nab-aws"


def _generator_commit() -> str:
    try:
        out = subprocess.run(  # noqa: S603 -- git from PATH; fixed argv, no shell
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _read_csv(path: Path) -> list[tuple[datetime, float]]:
    rows: list[tuple[datetime, float]] = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            ts = datetime.fromisoformat(row["timestamp"]).replace(tzinfo=UTC)
            rows.append((ts, float(row["value"])))
    rows.sort(key=lambda r: r[0])
    return rows


def _step_seconds(rows: list[tuple[datetime, float]]) -> int:
    timestamps = [ts for ts, _ in rows]
    diffs = [int((b - a).total_seconds()) for a, b in itertools.pairwise(timestamps)]
    if not diffs:
        return EXPECTED_STEP_SECONDS
    return max(set(diffs), key=diffs.count)  # modal step, robust to the odd gap


def generate(
    source: Path, out_dir: Path, file_map: dict[str, tuple[str, float]] | None = None
) -> dict[str, Any]:
    """`file_map` defaults to `FILE_SIGNAL_MAP`; tests pass a smaller map so a
    fixture doesn't need all 14 real files present."""
    file_map = FILE_SIGNAL_MAP if file_map is None else file_map
    data_dir = source / "data" / "realAWSCloudwatch"
    windows_path = out_dir / "windows.jsonl"
    labels: list[dict[str, Any]] = []
    file_stats: dict[str, dict[str, Any]] = {}
    resources: list[str] = []
    episode_id = 0

    combined = json.loads((source / "labels" / "combined_windows.json").read_text())

    with windows_path.open("w", encoding="utf-8", newline="\n") as windows_out:
        for filename in sorted(file_map):
            signal, divisor = file_map[filename]
            resource_id = Path(filename).stem
            rows = _read_csv(data_dir / filename)
            step = _step_seconds(rows)

            written = 0
            series: list[float] = []
            timestamps: list[datetime] = []
            for ts, raw in rows:
                series.append(round(raw / divisor, 6))
                timestamps.append(ts)
                if len(series) > WINDOW_SAMPLES:
                    del series[0]
                    del timestamps[0]
                if len(series) < WINDOW_SAMPLES:
                    continue
                windows_out.write(
                    json.dumps(
                        {
                            "resource_id": resource_id,
                            "tenant_id": TENANT_ID,
                            "start": timestamps[0].isoformat(),
                            "end": timestamps[-1].isoformat(),
                            "step_seconds": step,
                            "values": {signal: list(series)},
                        }
                    )
                    + "\n"
                )
                written += 1

            resources.append(resource_id)
            file_stats[filename] = {
                "resource_id": resource_id,
                "signal": signal,
                "rows": len(rows),
                "windows_written": written,
                "step_seconds": step,
                "start": rows[0][0].isoformat() if rows else None,
                "end": rows[-1][0].isoformat() if rows else None,
            }

            nab_windows = combined.get(f"realAWSCloudwatch/{filename}", [])
            for w_start_s, w_end_s in nab_windows:
                w_start = datetime.fromisoformat(w_start_s).replace(tzinfo=UTC)
                w_end = datetime.fromisoformat(w_end_s).replace(tzinfo=UTC)
                labels.append(
                    {
                        "episode": episode_id,
                        "shape": signal,
                        "fault_type": "nab_labelled_anomaly",
                        "target": resource_id,
                        "tenant_id": TENANT_ID,
                        "region": REGION,
                        "affected": [resource_id],
                        "start": w_start.isoformat(),
                        "end": w_end.isoformat(),
                        "duration_seconds": int((w_end - w_start).total_seconds()),
                        "source_file": f"realAWSCloudwatch/{filename}",
                    }
                )
                episode_id += 1

    with (out_dir / "labels.jsonl").open("w", encoding="utf-8", newline="\n") as labels_out:
        for row in labels:
            labels_out.write(json.dumps(row) + "\n")

    return {
        "version": out_dir.name,
        "source": {
            "repo": "https://github.com/numenta/NAB",
            "licence": "MIT (LICENSE.txt, Copyright Numenta Inc.)",
            "citation": (
                "Ahmad, S., Lavin, A., Purdy, S., & Agha, Z. (2017). Unsupervised "
                "real-time anomaly detection for streaming data. Neurocomputing. "
                "doi:10.1016/j.neucom.2017.04.070"
            ),
            "category": "realAWSCloudwatch",
            "never_copied_into_repo": True,
        },
        "created": datetime.now(UTC).date().isoformat(),
        "generator": "ml/datasets/make_nab_dataset.py",
        "generator_commit": _generator_commit(),
        "split_protocol": {
            "mode": "nab",
            "train_fraction": 0.15,
            "description": (
                "first 15% of each file (probationary period) trains, "
                "normal-only, no validation slice; remaining 85% is test. "
                "See docs/notes/nab-design.md."
            ),
        },
        "window_samples": WINDOW_SAMPLES,
        "unit_conversion": {
            "cpu_percent": "unchanged (already 0-100)",
            "net_in_bytes": "NAB 5-min bucket sum / 300 -> bytes/s",
            "request_rate": "NAB 5-min bucket sum / 300 -> req/s",
        },
        "files_included": file_stats,
        "files_excluded": EXCLUDED_FILES,
        "episode_count": len(labels),
        "window_count": sum(s["windows_written"] for s in file_stats.values()),
        "resources": resources,
        "notes": [
            "Real AWS CloudWatch telemetry, not simulator data.",
            "One signal per resource -- no cross-signal correlation here.",
            "ec2_cpu_utilization_c6585a has no labelled windows: false-alarm counts only.",
        ],
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the nab-aws dataset from a local NAB checkout."
    )
    parser.add_argument(
        "--source", type=Path, default=Path("C:/data/NAB"), help="local NAB checkout root"
    )
    parser.add_argument("--version", default="nab-aws")
    parser.add_argument("--out-root", type=Path, default=Path("ml/datasets"))
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    data_dir = args.source / "data" / "realAWSCloudwatch"
    if not data_dir.exists():
        sys.exit(f"no NAB checkout at {args.source} ({data_dir} missing).")

    out_dir = args.out_root / args.version
    existing = [name for name in _DATA_FILES if (out_dir / name).exists()]
    if existing:
        sys.exit(
            f"{out_dir} already contains {', '.join(existing)}.\n"
            f"Dataset versions are immutable (ml/datasets/README.md) -- "
            f"use --version to pick a new name instead of overwriting this."
        )
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = generate(args.source, out_dir)

    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (out_dir / "labels.schema.json").write_text(
        json.dumps(_LABEL_SCHEMA, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    print(
        f"\nwrote {manifest['window_count']} windows and "
        f"{manifest['episode_count']} labelled anomaly windows to {out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
