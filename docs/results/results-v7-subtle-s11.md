# CUSUM v2 vs existing detectors -- `v7-subtle-s11` (fresh data, fit-once)

> Design and success rule pre-registered in `docs/notes/cusum-v2-design.md` before this ran; this dataset was generated after that note.

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 19 / 45 | 0.2 | 0.19 | 0.990 | 0.416 | 0.586 | 140s | - |
| `iforest` | 20 / 45 | 10.1 | 2.09 | 0.641 | 0.376 | 0.474 | 200s | - |
| `lstm_v2` | 19 / 45 | 10.3 | 1.26 | 0.660 | 0.417 | 0.511 | 140s | - |
| `pyod_ecod` | 17 / 45 | 4.4 | 1.26 | 0.674 | 0.188 | 0.294 | 400s | - |
| `cusum_v2` | 45 / 45 | 722.1 | 129.40 | 0.031 | 0.481 | 0.058 | 80s | - |

## By fault shape

| Detector | `small_step` caught | `gradual_ramp` caught |
| --- | --- | --- |
| `threshold` | 0 / 24 | 19 / 21 |
| `iforest` | 1 / 24 | 19 / 21 |
| `lstm_v2` | 0 / 24 | 19 / 21 |
| `pyod_ecod` | 0 / 24 | 17 / 21 |
| `cusum_v2` | **24 / 24** | **21 / 21** |

## Pre-registered success rule (`docs/notes/cusum-v2-design.md` section 3)

1. More `small_step` catches than every existing detector: 24 vs at most 1
   -- **met**.
2. Separate false alarms per resource-day no higher than the noisiest
   existing detector (`iforest`, 2.09), and false-positive windows per day
   no higher than 2x its 10.1: `cusum_v2` has **129.4** and **722.1** --
   **not met**.

**Result: FAIL. Not adopted.**

Why, in hindsight a textbook point: k = 0.5, h = 5 give an in-control
average run length of roughly 465 samples for **one** monitored series.
`cusum_v2` takes the maximum over **19** signals, so a false signal arrives
roughly 19x as often, about every 25 samples, i.e. every ~8 minutes at 20 s
readings: ~170 per day predicted, 129 measured. The restart after an alarm
(version 2's fix for "never switches off") turns that into many short
separate alarms instead of one long one. The decision interval h has to be
set for the number of signals watched, not taken from the single-series
textbook value.

## Notes

- False alarms per day = false-positive windows / (test windows x 20s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
