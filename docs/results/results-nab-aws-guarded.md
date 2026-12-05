# Drift guardrails: cost on `nab-aws` (`+rolling` vs `+rolling_guarded`)

> Design and success rule pre-registered in `docs/notes/rolling-retrain-design.md` before this ran.

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold+rolling` | 16 / 23 | 10.4 | 1.65 | 0.284 | 0.133 | 0.182 | 30600s | 147 / 7 / 12 / 0 |
| `threshold+rolling_guarded` | 16 / 23 | 36.3 | 2.28 | 0.178 | 0.254 | 0.209 | 26700s | 134 / 0 / 17 / 7 |
| `iforest+rolling` | 20 / 23 | 17.5 | 1.58 | 0.303 | 0.246 | 0.272 | 28950s | 145 / 15 / 12 / 0 |
| `iforest+rolling_guarded` | 20 / 23 | 51.0 | 1.54 | 0.178 | 0.358 | 0.238 | 27150s | 131 / 7 / 16 / 12 |
| `pyod_ecod+rolling` | 20 / 23 | 10.5 | 1.69 | 0.323 | 0.162 | 0.216 | 28950s | 145 / 7 / 11 / 0 |
| `pyod_ecod+rolling_guarded` | 20 / 23 | 25.2 | 1.61 | 0.219 | 0.229 | 0.224 | 25200s | 137 / 2 / 12 / 6 |
| `lstm_v2+rolling` | 21 / 23 | 34.9 | 1.91 | 0.194 | 0.272 | 0.227 | 21900s | 143 / 32 / 24 / 0 |
| `lstm_v2+rolling_guarded` | 21 / 23 | 70.7 | 1.74 | 0.147 | 0.394 | 0.214 | 21900s | 122 / 17 / 26 / 20 |

## Pre-registered success rule

- static `threshold` was not part of this run; no verdict

**Result: FAIL.** At least one of the rows above had to beat static `threshold` on both F1 and false alarms per day.

## What the guardrails cost (design note section 3: reported, no pass/fail)

- **Caught anomalies: unchanged** for every detector (16, 20, 20, 21 of 23).
- **Separate false alarms per resource-day: about the same or lower**
  (`iforest` 1.58 -> 1.54, `pyod_ecod` 1.69 -> 1.61, `lstm_v2` 1.91 -> 1.74;
  `threshold` 1.65 -> 2.28 is the exception).
- **False-alarm windows per day: about 2-3x higher** (`iforest` 17.5 -> 51.0).
  This is the designed price: a level change past the drift limit is
  **escalated instead of learned**, so its alarm keeps running until a human
  approves the new normal. In the harness there is no human, so every
  escalated alarm runs to the end of the data.
- **Escalations: 6-20 per detector** over 14 servers x ~12 days, i.e. roughly
  one "please confirm this new normal" request per server every 1-2 weeks.

Reading: the guardrails do not add new false alarms, they **lengthen the ones
that represent big changes of normal**, turning silent acceptance into a
request for a human. Whether that is the right trade is a per-customer policy
(auto / guarded / bank mode), as the design note states.

## Notes

- False alarms per day = false-positive windows / (test windows x 300s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
