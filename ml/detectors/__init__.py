"""Detector registry. Every detector self-registers so config can name it.

Week 4 adds threshold, Week 10 adds iforest + the PyOD family, Week 11 adds lstm
and ensemble, Week 14 adds gnn. The registry means adding one is a single line.
"""

import contextlib

from core.interfaces import AnomalyDetector

REGISTRY: dict[str, type[AnomalyDetector]] = {}


def register(name: str):  # type: ignore[no-untyped-def]
    def decorator(cls: type[AnomalyDetector]) -> type[AnomalyDetector]:
        REGISTRY[name] = cls
        return cls

    return decorator


def build(name: str, **kwargs: object) -> AnomalyDetector:
    if name not in REGISTRY:
        raise KeyError(f"unknown detector {name!r}; registered: {sorted(REGISTRY)}")
    return REGISTRY[name](**kwargs)  # type: ignore[call-arg, arg-type]


# Imported for their @register side effects, after REGISTRY/register exist
# above -- both import `register` back from this module. Pure Python, so no
# import guard: "threshold", and "cusum" (docs/notes/cusum-design.md).
from ml.detectors import (  # noqa: E402
    cusum,  # noqa: F401
    threshold,  # noqa: F401
)

# Same, for @register("iforest") -- but guarded, because iforest.py needs
# numpy and scikit-learn from the `ml` extra (pyproject.toml) and this module
# is imported by ml/tasks.py, which the BACKEND role's Celery worker loads via
# core.tasks' `include` list. Without the guard, a worker running without the
# ml extra fails at import instead of simply not offering this detector.
# The failure stays legible either way: build("iforest") raises
# `unknown detector 'iforest'; registered: ['threshold']`.
with contextlib.suppress(ModuleNotFoundError):
    from ml.detectors import iforest  # noqa: F401

# Same guard, for @register("pyod_*") -- pyod is also only in the `ml` extra.
with contextlib.suppress(ModuleNotFoundError):
    from ml.detectors import pyod_detector  # noqa: F401

# Same guard, for @register("lstm") -- torch is also only in the `ml` extra
# (pinned to a CPU-only build, see pyproject.toml).
with contextlib.suppress(ModuleNotFoundError):
    from ml.detectors import lstm  # noqa: F401

# Same guard, for @register("ensemble") -- it builds iforest, lstm and
# pyod_ecod, so it is only offered when all three are (docs/notes/ensemble-design.md).
if {"iforest", "lstm", "pyod_ecod"} <= REGISTRY.keys():
    from ml.detectors import ensemble  # noqa: F401

# Wrappers that register a variant only for each wrapped detector that is
# available, so they are safe to import unconditionally after everything
# above: the latest-reading gate (docs/notes/echo-gate-design.md) and the
# per-model alarm fixes (docs/notes/per-model-alarm-fixes-design.md).
from ml.detectors import (  # noqa: E402
    gated,  # noqa: F401
    variants,  # noqa: F401
)
