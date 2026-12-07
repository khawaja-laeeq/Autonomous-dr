# Latest-reading gate on `nab-aws` (ungated vs `_gated`, both `+rolling`)

> Design and success rule pre-registered in `docs/notes/echo-gate-design.md` before this ran.

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `iforest+rolling` | 20 / 23 | 17.5 | 1.58 | 0.303 | 0.246 | 0.272 | 28950s | 145 / 15 / 12 / 0 |
| `iforest_gated+rolling` | 15 / 23 | 4.9 | 0.94 | 0.436 | 0.122 | 0.191 | 30600s | 147 / 6 / 5 / 0 |
| `pyod_ecod+rolling` | 20 / 23 | 10.5 | 1.69 | 0.323 | 0.162 | 0.216 | 28950s | 145 / 7 / 11 / 0 |
| `pyod_ecod_gated+rolling` | 14 / 23 | 4.1 | 0.88 | 0.435 | 0.101 | 0.164 | 30450s | 146 / 3 / 7 / 0 |
| `lstm_v2+rolling` | 21 / 23 | 34.9 | 1.91 | 0.194 | 0.272 | 0.227 | 21900s | 143 / 32 / 24 / 0 |
| `lstm_v2_gated+rolling` | 13 / 23 | 8.7 | 1.31 | 0.308 | 0.125 | 0.178 | 30600s | 147 / 6 / 7 / 0 |
| `ensemble+rolling` | 20 / 23 | 19.9 | 1.93 | 0.275 | 0.244 | 0.259 | 27150s | 146 / 15 / 16 / 0 |
| `ensemble_gated+rolling` | 14 / 23 | 5.6 | 1.11 | 0.407 | 0.124 | 0.190 | 30450s | 147 / 6 / 6 / 0 |

## Pre-registered success rule (`docs/notes/echo-gate-design.md` section 5)

Succeeds if separate false alarms fall by at least 20 % **and** caught
anomalies fall by at most 1 on `nab-aws`.

| Detector | Separate false alarms / resource-day | Change | Caught | Change | Outcome |
| --- | --- | --- | --- | --- | --- |
| `iforest` | 1.58 -> 0.94 | -41 % | 20 -> 15 | -5 | **FAIL** |
| `pyod_ecod` | 1.69 -> 0.88 | -48 % | 20 -> 14 | -6 | **FAIL** |
| `lstm_v2` | 1.91 -> 1.31 | -31 % | 21 -> 13 | -8 | **FAIL** |
| `ensemble` | 1.93 -> 1.11 | -42 % | 20 -> 14 | -6 | **FAIL** |

**Result: FAIL -- the gate is not adopted.** It cuts separate false alarms
by 31-48 %, but it also loses 5-8 of 23 real anomalies for every detector.
This is the risk the design note stated in advance: those anomalies are
visible to the learned detectors through the window's overall shape (its
mean / spread over 12 readings), while each newest reading stays inside its
own Tukey fence, so the gate blocks them. The gate trades real catches for
quiet, which is the wrong trade.

The `smd` half of the runs is still reported when CPU allows, for
completeness; it cannot change the adoption decision, which needed a pass on
both datasets.

## Notes

- False alarms per day = false-positive windows / (test windows x 300s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
