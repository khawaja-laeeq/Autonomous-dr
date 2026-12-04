"""Loader for the Numenta Anomaly Benchmark (NAB), realAWSCloudwatch subset.

NAB is real AWS CloudWatch telemetry (EC2 CPU, disk, network, ELB requests,
RDS CPU) at a 5-minute step, with expert-labelled anomaly windows. It is the
public dataset the detectors are benchmarked on before our own fault-injection
data exists.

Get the data once with `make data-nab`. It lands in `ml/datasets/external/nab/`,
which is gitignored: we commit the loader, never the payload.

Source: https://github.com/numenta/NAB (MIT licence). Cite: Lavin & Ahmad,
"Evaluating Real-time Anomaly Detection Algorithms -- the Numenta Anomaly
Benchmark", IEEE ICMLA 2015.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from core.models.domain import MetricWindow

DEFAULT_ROOT = Path(__file__).resolve().parent / "external" / "nab"
SUBSET = "realAWSCloudwatch"
DATASET_VERSION = "nab-aws"

# NAB file-name prefix -> the signal name the detectors see. These are placeholders
# until the 20 canonical signals are fixed in core/; keep the mapping in one place.
SIGNAL_BY_PREFIX: dict[str, str] = {
    "ec2_cpu_utilization": "cpu_utilization",
    "rds_cpu_utilization": "cpu_utilization",
    "ec2_disk_write_bytes": "disk_write_bytes",
    "ec2_network_in": "network_in",
    "iio_us-east-1": "network_in",
    "elb_request_count": "request_count",
    "grok_asg_anomaly": "cpu_utilization",
}


@dataclass(frozen=True)
class Series:
    """One NAB file: one resource, one signal, plus its ground truth."""

    name: str
    signal: str
    timestamps: np.ndarray  # datetime64[ns], ascending
    values: np.ndarray  # float64
    step_seconds: int
    anomaly_windows: list[tuple[np.datetime64, np.datetime64]]
    anomaly_points: list[np.datetime64]

    def __len__(self) -> int:
        return len(self.values)

    def in_anomaly_window(self) -> np.ndarray:
        """Boolean mask: True where the timestamp falls inside any labelled window."""
        mask = np.zeros(len(self), dtype=bool)
        for start, end in self.anomaly_windows:
            mask |= (self.timestamps >= start) & (self.timestamps <= end)
        return mask


def _signal_for(file_stem: str) -> str:
    for prefix, signal in SIGNAL_BY_PREFIX.items():
        if file_stem.startswith(prefix):
            return signal
    return "value"


def load_nab_aws(root: Path = DEFAULT_ROOT) -> list[Series]:
    """Load every realAWSCloudwatch series with its labelled anomaly windows."""
    data_dir = root / "data" / SUBSET
    if not data_dir.is_dir():
        raise FileNotFoundError(f"NAB data not found at {data_dir}. Run `make data-nab` first.")
    windows = json.loads((root / "labels" / "combined_windows.json").read_text())
    points = json.loads((root / "labels" / "combined_labels.json").read_text())

    out: list[Series] = []
    for csv in sorted(data_dir.glob("*.csv")):
        key = f"{SUBSET}/{csv.name}"
        df = pd.read_csv(csv, parse_dates=["timestamp"]).sort_values("timestamp")
        ts = df["timestamp"].to_numpy(dtype="datetime64[ns]")
        step = int(np.median(np.diff(ts)).astype("timedelta64[s]").astype(int))
        out.append(
            Series(
                name=csv.stem,
                signal=_signal_for(csv.stem),
                timestamps=ts,
                values=df["value"].to_numpy(dtype=float),
                step_seconds=step,
                anomaly_windows=[
                    (np.datetime64(pd.Timestamp(a)), np.datetime64(pd.Timestamp(b)))
                    for a, b in windows.get(key, [])
                ],
                anomaly_points=[np.datetime64(pd.Timestamp(p)) for p in points.get(key, [])],
            )
        )
    return out


def _to_datetime(t: np.datetime64) -> datetime:
    return pd.Timestamp(t).to_pydatetime().replace(tzinfo=UTC)


def to_windows(
    series: Series, length: int, start: int = 0, stop: int | None = None
) -> list[MetricWindow]:
    """Sliding windows (stride 1) whose LAST point lies in [start, stop).

    A window ending at index i covers i-length+1 .. i, so it only ever looks at the
    past: no future leakage, exactly what the live collector will hand a detector.
    """
    stop = len(series) if stop is None else stop
    first_end = max(start, length - 1)
    return [
        MetricWindow(
            resource_id=series.name,
            tenant_id="nab",
            start=_to_datetime(series.timestamps[i - length + 1]),
            end=_to_datetime(series.timestamps[i]),
            step_seconds=series.step_seconds,
            values={series.signal: series.values[i - length + 1 : i + 1].tolist()},
        )
        for i in range(first_end, stop)
    ]
