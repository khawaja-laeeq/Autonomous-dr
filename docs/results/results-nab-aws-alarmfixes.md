# Per-model alarm fixes on `nab-aws` (all `+rolling`)

> Design and success rule pre-registered in `docs/notes/per-model-alarm-fixes-design.md` before this ran. Base rows: `docs/results/results-nab-aws-rolling.md` (same split, same retraining).

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `pyod_ecod_hyst+rolling` | 21 / 23 | 28.5 | 2.98 | 0.209 | 0.243 | 0.225 | 17400s | 146 / 13 / 18 / 0 |
| `pyod_ecod_3of5+rolling` | 20 / 23 | 16.1 | 1.81 | 0.279 | 0.202 | 0.234 | 28950s | 141 / 11 / 29 / 0 |
| `lstm_v2_hold+rolling` | 22 / 23 | 42.7 | 2.49 | 0.189 | 0.321 | 0.238 | 20100s | 140 / 50 / 31 / 0 |
| `lstm_v2_hyst+rolling` | 22 / 23 | 43.3 | 3.08 | 0.187 | 0.322 | 0.236 | 21150s | 141 / 49 / 30 / 0 |
| `lstm_v2_3of5+rolling` | 21 / 23 | 43.6 | 2.80 | 0.185 | 0.320 | 0.235 | 21900s | 140 / 49 / 59 / 0 |
| `iforest_loo+rolling` | 19 / 23 | 10.3 | 0.96 | 0.376 | 0.201 | 0.262 | 30900s | 147 / 14 / 6 / 0 |

## Pre-registered success rule (design note, "Success rule")

A variant succeeds against its base if separate false alarms rise by at most
5 %, caught anomalies rise (or stay equal with false alarms down >= 20 %),
and median delay rises by at most 2 windows (600 s).

| Variant | Base | Caught | Separate false alarms / resource-day | Delay p50 | Outcome |
| --- | --- | --- | --- | --- | --- |
| `pyod_ecod_hyst` | `pyod_ecod` | 20 -> 21 | 1.69 -> 2.98 (+76 %) | 28950 -> 17400 s | **fail** (noise) |
| `pyod_ecod_3of5` | `pyod_ecod` | 20 -> 20 | 1.69 -> 1.81 (+7 %) | 28950 -> 28950 s | **fail** (noise) |
| `lstm_v2_hold` | `lstm_v2` | 21 -> 22 | 1.91 -> 2.49 (+30 %) | 21900 -> 20100 s | **fail** (noise) |
| `lstm_v2_hyst` | `lstm_v2` | 21 -> 22 | 1.91 -> 3.08 (+61 %) | 21900 -> 21150 s | **fail** (noise) |
| `lstm_v2_3of5` | `lstm_v2` | 21 -> 21 | 1.91 -> 2.80 (+47 %) | 21900 -> 21900 s | **fail** (noise) |
| `iforest_loo` | `iforest` | 20 -> 19 | 1.58 -> 0.96 (-39 %) | 28950 -> 30900 s | **fail** (-1 catch, +6.5 windows delay) |

**Result on `nab-aws`: no variant passes.** Adoption is formally decided on
`smd`; these runs are reported first because they are already informative.

Reading:

- **A-C did what they were built for and paid for it in noise.** Holding the
  LSTM's context, a second lower line and 3-of-5 each kept a flickering
  detector in alarm through more of a real fault (+1 catch for three of
  them, earlier median delay for two). But the same "stickiness" applies to
  false alarms: a borderline false breach is now kept alive or re-started,
  so separate false alarms rose 7-76 %. Making a detector easier to keep in
  alarm cannot, by itself, tell a real fault's flicker from noise's.
- **D is the closest.** Removing the single most extreme reading cut
  Isolation Forest's separate false alarms by 39 % (precision 0.303 ->
  0.376) and lost one anomaly; under a strict rule that is a fail, but it is
  the only fix that reduced noise without large losses, and `smd` decides.

## Notes

- False alarms per day = false-positive windows / (test windows x 300s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
