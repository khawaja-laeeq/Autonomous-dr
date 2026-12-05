# Model registry + automatic rollback -- design

> Roadmap Phase 1, step 6. The promotion gate below is fixed before it is
> used on anything; changing it is a new commit with a reason.

## 1. Problem

Rolling retraining (`docs/notes/rolling-retrain-design.md`) refits every
resource's detector nightly. A refit can be worse than the model it
replaces: trained on a quiet day it may alarm on ordinary load, or trained
on data that hid a slow fault it may stop seeing that fault. The live
system must never swap a working model for a worse one, and must be able to
go back.

## 2. Registry (`ml/registry.py`)

One directory per resource under a registry root. Every trained model is
saved as a numbered **version** (pickled detector + metadata: detector name,
trained-at, end of its training data, training window count, gate result).
Each version has a status:

| Status | Meaning |
| --- | --- |
| `live` | the one the detector loop scores with (at most one per resource) |
| `retired` | was live, replaced by a newer promoted version |
| `rejected` | failed the gate; kept for diagnosis, never served |

`index.json` per resource records the versions and which one is live; it is
written atomically (temp file + replace), so a crash mid-write cannot leave a
resource with no live model. `rollback()` makes the most recent `retired`
version live again and retires the current one.

Pickles are only ever read from the registry's own directory, written by
this code. Nothing loads a model file from anywhere else.

## 3. Promotion gate (`ml/retrain.py`), locked

A nightly retrain fits a **candidate** on the label-free refit data
(rolling design, section 4) **minus its last 24 h**, which is held out. The
candidate goes live only if, against the current live model:

1. **No more false alarms:** on the 24 h holdout, the candidate raises no
   more alarms than the live model does (`candidate <= live`). The holdout
   is refit data, i.e. windows nobody flagged, so an alarm there is a false
   alarm by the system's own record.
2. **No lost incidents:** for every recorded incident (the windows of a
   past incident, as stored by the incident pipeline), if the live model
   alarms on it, the candidate must alarm on it too.

Fail either and the candidate is saved as `rejected` while the live model
stays live -- the automatic rollback: a worse retrain never serves. With no
live model yet (first fit), the candidate is promoted without a gate.

Each check replays a **copy** of the detector, so replaying never disturbs
the live model's breach counter.

## 4. Scope of this step

Library + tests: registry, gate, `nightly_retrain()` for one resource. Wiring
it into the live Celery loop (`ml/tasks.py`, which today fits once and never
refits, by design) changes the backend's detection path and the
worker-concurrency stopgap, so it is a team integration step, not part of
this change.
