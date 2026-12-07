# Rolling retraining vs fit-once -- `nab-aws`

> Design and success rule pre-registered in `docs/notes/rolling-retrain-design.md` before this ran.

| Detector | Caught / total | False alarms / day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 15 / 23 | 32.8 | 0.165 | 0.209 | 0.185 | 30300s | - |
| `threshold+rolling` | 16 / 23 | 10.4 | 0.284 | 0.133 | 0.182 | 30600s | 147 / 7 / 12 |
| `ensemble` | 20 / 23 | 54.5 | 0.167 | 0.353 | 0.227 | 22350s | - |
| `ensemble+rolling` | 20 / 23 | 19.9 | 0.275 | 0.244 | 0.259 | 27150s | 146 / 15 / 16 |

## Pre-registered success rule

- `ensemble+rolling`: F1 0.259 vs 0.185 (better), false alarms/day 19.9 vs 32.8 (better)

**Result: PASS.** At least one of the rows above had to beat static `threshold` on both F1 and false alarms per day.

## Against its best single member (reported, not part of the rule)

From `docs/results/results-nab-aws-rolling.md`, same split, same retraining:

| Row | F1 | False alarms / day |
| --- | --- | --- |
| `iforest+rolling` (best member) | 0.272 | 17.5 |
| `ensemble+rolling` | 0.259 | 19.9 |
| `pyod_ecod+rolling` | 0.216 | 10.5 |

**The ensemble does not beat its best member on `nab-aws`.** Isolation Forest
with retraining alone is slightly better on both measures. Part 2 of the
ensemble rule (`smd`) is reported separately.

## Notes

- False alarms per day = false positives / (test windows x 300s), pooled.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
