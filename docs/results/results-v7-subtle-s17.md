# CUSUM v4 vs existing detectors -- `v7-subtle-s17` (fresh data, fit-once)

> Design and success rule pre-registered in `docs/notes/cusum-v4-design.md` before this ran; this dataset was generated after that note (windows on D:).

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 16 / 45 | 0.2 | 0.24 | 0.985 | 0.324 | 0.488 | 160s | - |
| `iforest` | 18 / 45 | 10.0 | 2.23 | 0.596 | 0.306 | 0.405 | 230s | - |
| `lstm_v2` | 18 / 45 | 8.5 | 0.92 | 0.660 | 0.344 | 0.453 | 160s | - |
| `pyod_ecod` | 17 / 45 | 4.6 | 1.36 | 0.643 | 0.171 | 0.270 | 360s | - |
| `cusum_v4` | 19 / 45 | 1.4 | 1.36 | 0.451 | 0.023 | 0.044 | 440s | - |

## By fault shape

| Detector | `small_step` caught | `gradual_ramp` caught |
| --- | --- | --- |
| `threshold` | 0 / 24 | 16 / 21 |
| `iforest` | 0 / 24 | 18 / 21 |
| `lstm_v2` | 0 / 24 | 18 / 21 |
| `pyod_ecod` | 1 / 24 | 16 / 21 |
| `cusum_v4` | 1 / 24 | 18 / 21 |

## Pre-registered success rule (`docs/notes/cusum-v4-design.md` section 3)

1. More `small_step` catches than every existing detector: 1 vs `pyod_ecod`'s
   1 -- **not met** (a tie).
2. False alarms within the noisiest existing detector's: 1.36 vs 2.23
   separate per resource-day, 1.4 vs 2 x 10.0 windows per day -- **met**.

**Result: FAIL.** By the stopping rule in section 4, CUSUM is not iterated
further this round and stays out of the system.

## CUSUM versions 1-4, on fresh data each time

| Version | Change | `small_step` caught | Separate false alarms / resource-day |
| --- | --- | --- | --- |
| v1 (`v7-subtle`) | textbook k = 0.5, h = 5, no restart | 24 / 24 | in alarm ~96 % of the time |
| v2 (`-s11`) | restart after alarm, per-hour reference | 24 / 24 | 129.4 |
| v3 (`-s13`) | h from Siegmund's normal theory | 22 / 24 | 41.9 |
| v4 (`-s17`) | h calibrated on normal training data | 1 / 24 | 1.36 |

**What the four versions show together:** on this data, the simulator's
`small_step` (+15 CPU points for 5 minutes, under 2 sigma) cannot be told
apart from normal variation at a false-alarm rate comparable to the accepted
detectors. Every version that caught it did so by alarming far too often;
the one calibrated to an acceptable rate no longer catches it. This is a
detectability limit of single-signal-at-a-time approaches (the max over 19
per-signal CUSUMs), recorded as an open limitation. A multivariate statistic
(MEWMA / Hotelling T^2, all signals combined into one score) is the next
candidate for a later round.

## Notes

- False alarms per day = false-positive windows / (test windows x 20s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
