"""SMD (Server Machine Dataset) adapter -- `docs/notes/smd-design.md` is the design.

Reads `--source` (a sparse checkout of https://github.com/NetManAIOps/OmniAnomaly
holding `ServerMachineDataset/`, never copied into this repo) and writes
`ml/datasets/<version>/`:

    rows/<machine>.csv   train rows then test rows, 38 values per line (gitignored)
    labels.jsonl         one ground-truth row per labelled anomaly segment (gitignored)
    labels.schema.json   the label format (committed)
    manifest.json        source, signals, timing, split, checksums (committed)

There is no `windows.jsonl`: stored that way SMD would be ~5.6 GB, so the
manifest says `"window_source": "rows"` and the harness builds the same
12-row sliding windows from `rows/` when it loads a resource.

    python -m ml.datasets.make_smd_dataset --source C:/data/SMD
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SIGNAL_COUNT = 38
SIGNALS: tuple[str, ...] = tuple(f"smd_{i:02d}" for i in range(SIGNAL_COUNT))
STEP_SECONDS = 60
WINDOW_SAMPLES = 12
START = datetime(2019, 1, 1, tzinfo=UTC)
TENANT = "smd"

_LABEL_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "SMD labelled-segment ground truth",
    "description": (
        "One row per contiguous run of 1s in an SMD test_label file. A "
        "MetricWindow whose latest sample falls in [start, end) for the resource "
        "in `affected` is anomalous (ml/harness/evaluate.py's `_fault_at`)."
    ),
    "type": "object",
    "required": ["episode", "shape", "fault_type", "target", "affected", "start", "end"],
    "additionalProperties": False,
    "properties": {
        "episode": {"type": "integer", "minimum": 0, "description": "unique across the dataset"},
        "shape": {"type": "string", "description": "always smd"},
        "fault_type": {"type": "string", "description": "always smd_labelled_anomaly"},
        "target": {"type": "string", "description": "the machine, e.g. machine-1-1"},
        "tenant_id": {"type": "string"},
        "region": {"type": "string"},
        "affected": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "start": {"type": "string", "format": "date-time"},
        "end": {"type": "string", "format": "date-time"},
        "duration_seconds": {"type": "integer", "minimum": 1},
        "source_file": {"type": "string"},
    },
}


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


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rows(path: Path) -> list[str]:
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    rows = [line for line in lines if line]
    for number, row in enumerate(rows):
        if row.count(",") != SIGNAL_COUNT - 1:
            raise ValueError(f"{path}:{number + 1}: expected {SIGNAL_COUNT} values")
    return rows


def _labels(path: Path) -> list[int]:
    return [int(float(v)) for v in path.read_text(encoding="utf-8").split()]


def segments(labels: list[int]) -> list[tuple[int, int]]:
    """(first, last) row index of each contiguous run of 1s."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate([*labels, 0]):
        if value and start is None:
            start = index
        elif not value and start is not None:
            runs.append((start, index - 1))
            start = None
    return runs


def row_time(index: int) -> datetime:
    return START + timedelta(seconds=STEP_SECONDS * index)


def build(source: Path, version: str, out_root: Path) -> dict[str, Any]:
    smd = source / "ServerMachineDataset"
    machines = sorted(p.stem for p in (smd / "train").glob("*.txt"))
    if not machines:
        raise FileNotFoundError(f"no machines under {smd / 'train'}")

    out = out_root / version
    (out / "rows").mkdir(parents=True, exist_ok=True)

    files: dict[str, Any] = {}
    train_windows: dict[str, int] = {}
    episode = 0
    window_count = 0
    with (out / "labels.jsonl").open("w", encoding="utf-8", newline="\n") as labels_out:
        for machine in machines:
            train = _rows(smd / "train" / f"{machine}.txt")
            test = _rows(smd / "test" / f"{machine}.txt")
            labels = _labels(smd / "test_label" / f"{machine}.txt")
            if len(labels) != len(test):
                raise ValueError(f"{machine}: {len(test)} test rows but {len(labels)} labels")

            (out / "rows" / f"{machine}.csv").write_text(
                "\n".join(train + test) + "\n", encoding="utf-8", newline="\n"
            )
            total = len(train) + len(test)
            train_windows[machine] = len(train) - (WINDOW_SAMPLES - 1)
            window_count += total - (WINDOW_SAMPLES - 1)

            for first, last in segments(labels):
                start = row_time(len(train) + first)
                end = row_time(len(train) + last) + timedelta(seconds=STEP_SECONDS)
                labels_out.write(
                    json.dumps(
                        {
                            "episode": episode,
                            "shape": "smd",
                            "fault_type": "smd_labelled_anomaly",
                            "target": machine,
                            "tenant_id": TENANT,
                            "region": version,
                            "affected": [machine],
                            "start": start.isoformat(),
                            "end": end.isoformat(),
                            "duration_seconds": int((end - start).total_seconds()),
                            "source_file": f"ServerMachineDataset/test_label/{machine}.txt",
                        }
                    )
                    + "\n"
                )
                episode += 1

            files[machine] = {
                "train_rows": len(train),
                "test_rows": len(test),
                "anomalous_test_rows": sum(labels),
                "segments": len(segments(labels)),
                "sha256": {
                    part: _sha256(smd / part / f"{machine}.txt")
                    for part in ("train", "test", "test_label")
                },
            }

    manifest: dict[str, Any] = {
        "version": version,
        "source": {
            "repo": "https://github.com/NetManAIOps/OmniAnomaly",
            "path": "ServerMachineDataset/",
            "licence": "MIT (ServerMachineDataset/LICENSE, Copyright NetManAIOps-OmniAnomaly)",
            "citation": (
                "Su, Y., Zhao, Y., Niu, C., Liu, R., Sun, W., & Pei, D. (2019). Robust "
                "Anomaly Detection for Multivariate Time Series through Stochastic "
                "Recurrent Neural Network. KDD 2019. doi:10.1145/3292500.3330672"
            ),
            "never_copied_into_repo": True,
        },
        "created": datetime.now(UTC).date().isoformat(),
        "generator": "ml/datasets/make_smd_dataset.py",
        "generator_commit": _generator_commit(),
        "window_source": "rows",
        "window_samples": WINDOW_SAMPLES,
        "step_seconds": STEP_SECONDS,
        "start": START.isoformat(),
        "detector_signals": list(SIGNALS),
        "split_protocol": {
            "mode": "smd",
            "description": (
                "train file trains (unlabelled, treated as normal), test file is test, "
                "no validation slice. See docs/notes/smd-design.md."
            ),
        },
        "tenant_id": TENANT,
        "resources": machines,
        "train_windows": train_windows,
        "files_included": files,
        "episode_count": episode,
        "window_count": window_count,
        "notes": [
            "Signals are anonymised and min-max scaled by the source; named smd_00..smd_37.",
            "Timestamps are synthetic: start + 60 s per row, test rows right after train rows.",
            "Window-level P/R/F1, no point adjustment: not comparable to most SMD papers.",
        ],
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (out / "labels.schema.json").write_text(
        json.dumps(_LABEL_SCHEMA, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the SMD dataset from a local checkout.")
    parser.add_argument("--source", type=Path, default=Path("C:/data/SMD"))
    parser.add_argument("--version", default="smd")
    parser.add_argument("--out-root", type=Path, default=Path("ml/datasets"))
    args = parser.parse_args(argv)
    manifest = build(args.source, args.version, args.out_root)
    print(
        f"wrote {args.out_root / args.version}: {len(manifest['resources'])} machines, "
        f"{manifest['episode_count']} labelled segments, {manifest['window_count']} windows"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
