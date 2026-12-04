# 5 consecutive breaches vs 3 on `nab-aws` (both `+rolling`)

> Design and success rule pre-registered in `docs/notes/blip-confirmation-design.md` before this ran. The 3-breach rows are in `docs/results/results-nab-aws-rolling.md` (same split, same retraining).

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `iforest@c5+rolling` | 19 / 23 | 14.6 | 1.10 | 0.305 | 0.208 | 0.247 | 28200s | 147 / 15 / 12 / 0 |
| `pyod_ecod@c5+rolling` | 20 / 23 | 5.8 | 0.74 | 0.419 | 0.135 | 0.205 | 31200s | 145 / 5 / 11 / 0 |
| `lstm_v2@c5+rolling` | 18 / 23 | 27.1 | 1.24 | 0.221 | 0.249 | 0.234 | 30600s | 144 / 26 / 16 / 0 |

## Pre-registered success rule (`docs/notes/blip-confirmation-design.md` section 4)

5 succeeds over 3 if separate false alarms fall >= 20 %, caught falls by
<= 1, and median delay rises by <= 2 windows (600 s).

| Detector | Separate false alarms / resource-day | Caught | Delay p50 | Outcome on `nab-aws` |
| --- | --- | --- | --- | --- |
| `iforest` | 1.58 -> 1.10 (**-30 %**) | 20 -> 19 (**-1**) | 28950 s -> 28200 s (**earlier**) | **succeeds** |
| `pyod_ecod` | 1.69 -> 0.74 (-56 %) | 20 -> 20 | 28950 s -> 31200 s (+2250 s) | fails on delay |
| `lstm_v2` | 1.91 -> 1.24 (-35 %) | 21 -> 18 (-3) | 21900 s -> 30600 s | fails on catches and delay |

**Adoption is decided on `smd`**, which did not inform the choice of 5:
`iforest` must also succeed there. `nab-aws` only had to stay within the
catches limit for `iforest`, which it does (-1).

Caution on delay: NAB's labelled windows are hours wide and delay is measured
from their start, so median delays of ~8 h move by whole windows easily; the
`smd` delays (1-minute windows) are the meaningful ones.

## Notes

- False alarms per day = false-positive windows / (test windows x 300s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
