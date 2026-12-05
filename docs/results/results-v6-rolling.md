# Rolling retraining vs fit-once -- `v6`

> Design and success rule pre-registered in `docs/notes/rolling-retrain-design.md` before this ran.

| Detector | Caught / total | False alarms / day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 64 / 75 | 0.3 | 0.990 | 0.719 | 0.833 | 40s | - |
| `threshold+rolling` | 63 / 75 | 0.3 | 0.992 | 0.718 | 0.833 | 40s | 16 / 0 / 1 |
| `iforest` | 61 / 75 | 26.8 | 0.562 | 0.705 | 0.625 | 40s | - |
| `iforest+rolling` | 61 / 75 | 27.1 | 0.561 | 0.709 | 0.626 | 40s | 16 / 0 / 1 |
| `lstm` | 60 / 75 | 53.0 | 0.397 | 0.717 | 0.511 | 40s | - |
| `lstm+rolling` | 60 / 75 | 50.6 | 0.407 | 0.713 | 0.518 | 40s | 16 / 0 / 1 |
| `lstm_v2` | 60 / 75 | 32.0 | 0.521 | 0.716 | 0.603 | 40s | - |
| `lstm_v2+rolling` | 60 / 75 | 30.2 | 0.537 | 0.719 | 0.615 | 40s | 16 / 0 / 0 |
| `pyod_ecod` | 52 / 75 | 17.1 | 0.655 | 0.666 | 0.660 | 40s | - |
| `pyod_ecod+rolling` | 53 / 75 | 17.4 | 0.654 | 0.675 | 0.664 | 40s | 16 / 0 / 0 |

## Pre-registered success rule

- `iforest+rolling`: F1 0.626 vs 0.833 (not better), false alarms/day 27.1 vs 0.3 (not better)
- `lstm_v2+rolling`: F1 0.615 vs 0.833 (not better), false alarms/day 30.2 vs 0.3 (not better)
- `pyod_ecod+rolling`: F1 0.664 vs 0.833 (not better), false alarms/day 17.4 vs 0.3 (not better)

**Not decisive on this dataset.** The design note stated an expected null here in advance; only `nab-aws` decides the rule.

## Notes

- False alarms per day = false positives / (test windows x 20s), pooled.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
