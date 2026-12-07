# Rolling retraining vs fit-once -- `smd`

> Design and success rule pre-registered in `docs/notes/rolling-retrain-design.md` before this ran.

| Detector | Caught / total | False alarms / day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 237 / 327 | 318.9 | 0.093 | 0.547 | 0.159 | 120s | - |
| `ensemble` | 254 / 327 | 171.7 | 0.161 | 0.549 | 0.249 | 120s | - |

## Pre-registered success rule

- `ensemble`: F1 0.249 vs 0.159 (better), false alarms/day 171.7 vs 318.9 (better)

**Result: PASS.** At least one of the rows above had to beat static `threshold` on both F1 and false alarms per day.

## Notes

- False alarms per day = false positives / (test windows x 60s), pooled.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
