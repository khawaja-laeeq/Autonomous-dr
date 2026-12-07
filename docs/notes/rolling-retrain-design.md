# Rolling (nightly) retraining -- design, pre-registered before any result

> **Fixed before the harness runs with retraining on any dataset.** Every
> setting below is locked at the point this file is committed. If one has to
> change, that is a new commit with a stated reason, not a silent edit --
> same rule as `docs/notes/lstm-design.md` and `docs/notes/nab-design.md`.

## 1. Why

Today every detector is fitted once, on the first slice of a resource's
history, and that model scores the whole test slice unchanged. On
`nab-aws` the test slice is ~12 days of real AWS telemetry fitted from ~2
days, and the learned detectors catch more than the threshold but drown it in
false alarms (`docs/results/results-nab-aws.md`):

| Detector | Caught / 23 | False alarms / day | F1 |
| --- | --- | --- | --- |
| `threshold` | 15 | 32.8 | 0.185 |
| `iforest` | 19 | 61.0 | 0.212 |
| `lstm_v2` | 22 | 69.2 | 0.216 |
| `pyod_ecod` | 19 | 3.9 | 0.135 |

Real services drift: a deploy, a traffic change or a resize moves the normal
level, and a model frozen on day 1-2 keeps calling the new level anomalous.
Refitting on recent history is the standard fix and is how the production
loop will run (a nightly job), so it is also what the evaluation should
measure.

## 2. Hypothesis (stated before results)

On `nab-aws`, rolling retraining cuts false alarms per day for the learned
detectors without losing more than one caught anomaly each.

**Success for this step:** at least one learned detector with rolling
retraining (`iforest+rolling`, `lstm_v2+rolling` or `pyod_ecod+rolling`)
beats **static** `threshold` on **both** F1 (> 0.185) and false alarms per
day (< 32.8) on `nab-aws`. Anything else is reported as a failure of this
step, with numbers, not reworded.

**Expected null on `v6`, stated now.** v6's learned-detector false alarms
are mostly recovery-phase (`iforest`: 511 of 549 on seed 42,
`docs/results/gate-b-practice-summary.md`). They fall in the 10 minutes
right after each fault, and the simulator returns to the same baseline after
every episode, so there is no drift to absorb. v6 is run and reported for
completeness. A v6 improvement is not expected and is not claimed as evidence
either way.

## 3. Two problems a naive design has, and the fix for each

**(a) Learning only from "calm" windows means a level shift is never learned.**
If CPU moves from 30% to 50% for good, every window at 50% is flagged. A rule
of "never learn from flagged windows" then keeps the old 30% model forever and
the alarms never stop. Fix: the **settled-new-level rule** (section 4, step 5).

**(b) Training on a trailing few days throws away older history.** Weekly
patterns and the original baseline would be forgotten. Fix: every refit
trains on **all history seen so far** (section 4, step 3), so what the model
knows only grows -- **until a level change is confirmed** by (a)'s rule.
From then on, refits train on data **since the new level began**.

> **Amendment, before any dataset result (unit tests only).** The first
> build trained on all history even after an accepted shift. The unit test
> for (a) showed why that cannot work: ~2 days of the old level against 2 h
> of the new one leaves the new level a small minority, so the refitted
> model still flagged it and the rule fired 5 times in a row without the
> alarms ever stopping. A median-based detector (`threshold`) can never
> learn a minority level at all. Data from before a confirmed change
> describes a level that no longer exists, so it stops being training data;
> with no confirmed change, nothing is ever dropped.

## 4. Mechanism (harness only)

Lives entirely in `ml/harness/evaluate.py`'s `_score_resource`. **No change
to `core/interfaces/`, `core/models/` or any detector class.** Retraining
builds a fresh detector with `build(name, **kwargs)` and calls the existing
`fit(X, X_val)`.

Walking the test slice in time order:

1. **Initial fit unchanged:** same split, same label-based removal of fault
   windows from the train slice, as today.
2. **Nightly refit:** due every **24 h of telemetry time** (window `end`
   timestamps, not wall-clock), counted from the first test window.
3. **Training data = all history so far:** the initial training windows plus
   every test window already scored, minus the excluded ones (step 4). Capped
   at the most recent **30 days**, which no current dataset reaches. After an
   accepted level change (step 5), it is every window **since that level's
   first alarm** instead (section 3b's amendment).
4. **Exclusion (label-free):** labels are **never read** to pick refit data
   -- in the test slice they are the answer key, and the production job will
   not have them. Excluded: every window the detector flagged, plus **1 h of
   telemetry each side** of it -- unless the window was accepted as a new
   level (step 5).
5. **Settled-new-level rule.** Checked after every scored window. A new level
   is **accepted** when all of these hold over the last **2 h**:
   - **Sustained:** at least **90%** of those windows were flagged.
   - **Steady:** for every signal present, the spread (IQR) of the per-window
     level (median of the window's samples) over the 2 h is at most **1.5x**
     that signal's spread in the current model's training data.
   - **Not climbing:** for every signal, |median of the last 30 min − median
     of the first 30 min| is at most **1x** that training spread.
   - **Not at a hard limit:** no `cpu_percent`, `memory_percent` or
     `disk_used_percent` level at or above **95**, and no `health_check_pass`
     level below its training minimum. A failing or saturated resource is
     never a "new normal".

   On acceptance, the flagged windows of those 2 h are marked normal, the new
   level is taken to start at the first of them, and the detector is
   **refitted immediately** (not at night) on the data since then. Windows after
   an accepted level count as normal unless flagged by the refitted model.
   The incident was already raised when the alarms started; accepting only
   stops the repeats.
6. **No refit mid-streak:** if the detector has one or more consecutive
   breaches not yet reset when a nightly refit is due, the refit waits until
   the streak resets, so a clock-timed refit cannot wipe a 2-of-3 streak and
   delay a real detection. (Rule 5 is exempt: it only fires mid-alarm by
   design.)
7. **Refits never get `X_val`.** `nab-aws` has no validation slice anyway. On
   v6 the initial fit keeps its val slice as today, but refits do not. The
   LSTM therefore refits for its full `MAX_EPOCHS` (20), as it already does on
   `nab-aws`.
8. **Batch scoring stays** for windows between two refits, for detectors that
   have `score_batch`.

## 5. Settings (locked)

| Setting | Value |
| --- | --- |
| Nightly refit cadence | every 24 h of telemetry time |
| Refit training data | all history so far (since the last accepted level change, if any), most recent 30 days at most |
| Exclusion guard | 1 h each side of a flagged window |
| New level: window | last 2 h |
| New level: sustained | >= 90% of windows flagged |
| New level: steady | 2 h IQR <= 1.5x training IQR, per signal |
| New level: not climbing | last-30-min vs first-30-min median shift <= 1x training IQR |
| New level: hard limits | cpu / memory / disk >= 95, or health_check_pass below training min |
| Nightly refit mid-streak | deferred until the streak resets |
| `X_val` on refit | none |
| Labels used for refit data | never |

## 6. Detectors and datasets

- Detectors: `threshold`, `iforest`, `lstm`, `lstm_v2`, `pyod_ecod`. Each is
  reported static and `+rolling`, same split.
- Datasets: `nab-aws` (primary, decides success) and `v6` seed 42 (secondary,
  expected null).
- Metrics: the harness's existing ones (caught / total, false alarms per day,
  P/R/F1, detection delay p50/p95/p99), plus nightly refits, new-level
  refits and deferred refits per detector.

## 7. Tests the build must ship with

- With retraining **off**, every number in `results-nab-aws.md` reproduces
  exactly. The static path is unchanged.
- Nightly refits fire on the 24 h telemetry clock.
- Flagged windows, plus the 1 h guard, are absent from refit data.
- **No label leakage:** changing test labels never changes the data passed to
  `fit()` on a refit.
- A flat, sustained shift is accepted and refitted on; a climbing series, a
  noisy series and a series at a hard limit are not.
- Refit data keeps the earliest history (no trailing-window cut) while no
  level change has been accepted, and only the new level's data after one.
- A nightly refit due mid-streak is deferred until the streak resets.

## 8. Out of scope for this step

- The production nightly Celery job in `ml/tasks.py`. It comes with the
  model registry and automatic rollback (roadmap step 6).
- SMD (roadmap step 3) and the ensemble (step 5).
- Any tuning of the settings above against results.
