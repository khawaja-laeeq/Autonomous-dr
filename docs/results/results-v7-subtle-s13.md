# CUSUM v3 vs existing detectors -- `v7-subtle-s13` (fresh data, fit-once)

> Design and success rule pre-registered in `docs/notes/cusum-v3-design.md` before this ran; this dataset was generated after that note (windows on D:).

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 18 / 45 | 0.3 | 0.29 | 0.981 | 0.360 | 0.526 | 180s | - |
| `iforest` | 19 / 45 | 8.4 | 2.19 | 0.625 | 0.291 | 0.397 | 240s | - |
| `lstm_v2` | 18 / 45 | 8.2 | 1.55 | 0.688 | 0.377 | 0.487 | 180s | - |
| `pyod_ecod` | 16 / 45 | 2.8 | 0.73 | 0.731 | 0.160 | 0.262 | 390s | - |
| `cusum_v3` | 43 / 45 | 296.6 | 41.87 | 0.044 | 0.282 | 0.076 | 140s | - |

## By fault shape

| Detector | `small_step` caught | `gradual_ramp` caught |
| --- | --- | --- |
| `threshold` | 0 / 24 | 18 / 21 |
| `iforest` | 0 / 24 | 19 / 21 |
| `lstm_v2` | 0 / 24 | 18 / 21 |
| `pyod_ecod` | 0 / 24 | 16 / 21 |
| `cusum_v3` | **22 / 24** | **21 / 21** |

## Pre-registered success rule (`docs/notes/cusum-v3-design.md` section 3)

1. More `small_step` catches than every existing detector: 22 vs 0 -- **met**.
2. Separate false alarms per resource-day no higher than the noisiest existing
   detector (`iforest`, 2.19), false-positive windows per day no higher than
   2 x 8.4: `cusum_v3` has **41.87** and **296.6** -- **not met**.

**Result: FAIL. Not adopted.** Progress across versions on fresh data:
129.4 (v2) -> 41.9 (v3) separate false alarms per resource-day, still ~19x
the bound.

Why: h came from Siegmund's approximation, which assumes independent, normal
signals; it predicted about 1 false signal per day. The simulator's signals
are skewed (log-normal latency), heavy-tailed and correlated, so standardised
readings exceed the normal model's tails far more often than it assumes. The
design note named this limit in advance; the measurement shows it is the
dominant effect, so h cannot be taken from theory for this data.

## Notes

- False alarms per day = false-positive windows / (test windows x 20s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
