# Rolling retraining vs fit-once -- `nab-aws`

> Design and success rule pre-registered in `docs/notes/rolling-retrain-design.md` before this ran.

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 15 / 23 | 32.8 | 1.90 | 0.165 | 0.209 | 0.185 | 30300s | - |
| `threshold+rolling` | 16 / 23 | 10.4 | 1.65 | 0.284 | 0.133 | 0.182 | 30600s | 147 / 7 / 12 |
| `iforest` | 19 / 23 | 61.0 | 1.76 | 0.152 | 0.353 | 0.212 | 26700s | - |
| `iforest+rolling` | 20 / 23 | 17.5 | 1.58 | 0.303 | 0.246 | 0.272 | 28950s | 145 / 15 / 12 |
| `lstm` | 21 / 23 | 78.4 | 3.02 | 0.139 | 0.409 | 0.207 | 21900s | - |
| `lstm+rolling` | 21 / 23 | 45.4 | 2.69 | 0.183 | 0.329 | 0.235 | 21900s | 136 / 46 / 29 |
| `lstm_v2` | 22 / 23 | 69.2 | 1.82 | 0.149 | 0.392 | 0.216 | 26100s | - |
| `lstm_v2+rolling` | 21 / 23 | 34.9 | 1.91 | 0.194 | 0.272 | 0.227 | 21900s | 143 / 32 / 24 |
| `pyod_ecod` | 19 / 23 | 3.9 | 0.88 | 0.393 | 0.081 | 0.135 | 30900s | - |
| `pyod_ecod+rolling` | 20 / 23 | 10.5 | 1.69 | 0.323 | 0.162 | 0.216 | 28950s | 145 / 7 / 11 |

## Pre-registered success rule

- `iforest+rolling`: F1 0.272 vs 0.185 (better), false alarms/day 17.5 vs 32.8 (better)
- `lstm_v2+rolling`: F1 0.227 vs 0.185 (better), false alarms/day 34.9 vs 32.8 (not better)
- `pyod_ecod+rolling`: F1 0.216 vs 0.185 (better), false alarms/day 10.5 vs 32.8 (better)

**Result: PASS.** At least one of the rows above had to beat static `threshold` on both F1 and false alarms per day.

## Notes

- False alarms per day = false-positive windows / (test windows x 300s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
