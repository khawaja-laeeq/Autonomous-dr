"""Versioned model store per resource -- `docs/notes/model-registry-design.md`.

Every trained detector is saved as a numbered version with a status (`live`,
`retired`, `rejected`). `index.json` per resource is written atomically, so a
crash mid-write never leaves a resource without its live model.

Model files are pickles and are only ever read from this registry's own
directory, written by this code; nothing loads a model from elsewhere.
"""

from __future__ import annotations

import json
import os
import pickle
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from core.interfaces.anomaly_detector import AnomalyDetector

LIVE = "live"
RETIRED = "retired"
REJECTED = "rejected"
CANDIDATE = "candidate"


@dataclass(frozen=True)
class ModelVersion:
    version: int
    resource_id: str
    detector: str
    status: str
    trained_at: str
    data_end: str | None = None
    train_windows: int = 0
    gate: dict[str, Any] = field(default_factory=dict)


def _safe(resource_id: str) -> str:
    """Resource ids become directory names; keep them inside the root."""
    cleaned = "".join(c if c.isalnum() or c in "-_." else "_" for c in resource_id)
    if cleaned in {"", ".", ".."}:
        raise ValueError(f"unusable resource id {resource_id!r}")
    return cleaned


class ModelRegistry:
    def __init__(self, root: Path) -> None:
        self.root = root

    # -- paths / index ----------------------------------------------------------

    def _dir(self, resource_id: str) -> Path:
        return self.root / _safe(resource_id)

    def _index_path(self, resource_id: str) -> Path:
        return self._dir(resource_id) / "index.json"

    def history(self, resource_id: str) -> list[ModelVersion]:
        path = self._index_path(resource_id)
        if not path.exists():
            return []
        rows = json.loads(path.read_text(encoding="utf-8"))
        return [ModelVersion(**row) for row in rows]

    def _write_index(self, resource_id: str, versions: list[ModelVersion]) -> None:
        if sum(v.status == LIVE for v in versions) > 1:
            raise RuntimeError(f"{resource_id}: more than one live version")
        path = self._index_path(resource_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps([asdict(v) for v in versions], indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def _model_path(self, resource_id: str, version: int) -> Path:
        return self._dir(resource_id) / f"v{version:04d}.pkl"

    # -- API -------------------------------------------------------------------

    def save(
        self,
        resource_id: str,
        detector: AnomalyDetector,
        *,
        data_end: datetime | None = None,
        train_windows: int = 0,
    ) -> ModelVersion:
        """Store a newly trained detector as a `candidate` version."""
        versions = self.history(resource_id)
        number = max((v.version for v in versions), default=0) + 1
        path = self._model_path(resource_id, number)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            pickle.dump(detector, handle)
        entry = ModelVersion(
            version=number,
            resource_id=resource_id,
            detector=detector.name,
            status=CANDIDATE,
            trained_at=datetime.now(UTC).isoformat(),
            data_end=data_end.isoformat() if data_end else None,
            train_windows=train_windows,
        )
        self._write_index(resource_id, [*versions, entry])
        return entry

    def load(self, resource_id: str, version: int) -> AnomalyDetector:
        with self._model_path(resource_id, version).open("rb") as handle:
            detector: AnomalyDetector = pickle.load(handle)  # noqa: S301 -- own files only
        return detector

    def live_version(self, resource_id: str) -> ModelVersion | None:
        return next((v for v in self.history(resource_id) if v.status == LIVE), None)

    def live(self, resource_id: str) -> AnomalyDetector | None:
        current = self.live_version(resource_id)
        return None if current is None else self.load(resource_id, current.version)

    def _set(
        self, resource_id: str, version: int, status: str, gate: dict[str, Any] | None
    ) -> ModelVersion:
        versions = self.history(resource_id)
        updated: list[ModelVersion] = []
        target: ModelVersion | None = None
        for v in versions:
            if v.version == version:
                v = replace(v, status=status, gate=gate if gate is not None else v.gate)
                target = v
            elif status == LIVE and v.status == LIVE:
                v = replace(v, status=RETIRED)
            updated.append(v)
        if target is None:
            raise KeyError(f"{resource_id}: no version {version}")
        self._write_index(resource_id, updated)
        return target

    def promote(
        self, resource_id: str, version: int, gate: dict[str, Any] | None = None
    ) -> ModelVersion:
        """Make `version` live; the previous live version becomes `retired`."""
        return self._set(resource_id, version, LIVE, gate)

    def reject(self, resource_id: str, version: int, gate: dict[str, Any]) -> ModelVersion:
        """Keep a failed candidate for diagnosis; it is never served."""
        return self._set(resource_id, version, REJECTED, gate)

    def rollback(self, resource_id: str, reason: str = "manual") -> ModelVersion:
        """Make the most recent `retired` version live again. The version being
        rolled away from becomes `rejected`, not `retired`, so a second
        rollback goes further back instead of returning to it."""
        current = self.live_version(resource_id)
        previous = [v for v in self.history(resource_id) if v.status == RETIRED]
        if current is None or not previous:
            raise LookupError(f"{resource_id}: nothing to roll back to")
        self.reject(resource_id, current.version, {**current.gate, "rolled_back": reason})
        return self.promote(resource_id, previous[-1].version)
