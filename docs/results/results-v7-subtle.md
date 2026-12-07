# CUSUM vs existing detectors -- `v7-subtle` (fit-once)

> Design and success rule pre-registered in `docs/notes/cusum-design.md` before this ran.

| Detector | Caught / total | False alarms / day | Separate false alarms / resource-day | Precision | Recall | F1 | Delay p50 | Refits (nightly / new level / deferred [/ escalated]) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `threshold` | 17 / 45 | 0.2 | 0.19 | 0.988 | 0.342 | 0.509 | 180s | - |
| `iforest` | 17 / 45 | 9.6 | 2.43 | 0.608 | 0.308 | 0.409 | 220s | - |
| `lstm_v2` | 21 / 45 | 8.9 | 1.51 | 0.657 | 0.357 | 0.462 | 180s | - |
| `pyod_ecod` | 16 / 45 | 3.4 | 1.17 | 0.709 | 0.175 | 0.280 | 410s | - |
| `cusum` | 45 / 45 | 4158.9 | 4.37 | 0.010 | 0.906 | 0.021 | 40s | - |

## By fault shape

| Detector | `small_step` caught | delay p50 | `gradual_ramp` caught | delay p50 |
| --- | --- | --- | --- | --- |
| `threshold` | 1 / 24 | 260s | 16 / 21 | 170s |
| `iforest` | 0 / 24 | - | 17 / 21 | 220s |
| `lstm_v2` | 1 / 24 | 260s | 20 / 21 | 160s |
| `pyod_ecod` | 0 / 24 | - | 16 / 21 | 410s |
| `cusum` | **24 / 24** | 40s | **21 / 21** | 40s |

## Pre-registered success rule (`docs/notes/cusum-design.md` section 4)

`cusum` had to catch more `small_step` episodes than `threshold` and every
other detector: 24 vs at most 1. **By the letter of the rule: PASS.**

**In substance: not usable as built.** The rule only counted catches and left
false alarms as "reported". `cusum` alarms on **4,159 false-positive windows
per day out of 4,320** (20 s windows): it is in alarm about **96 % of the
time**, precision 0.010. It "catches" every fault because it almost never
stops alarming. That rule was badly designed -- a detection rule must bound
false alarms -- and the next version's rule will.

Two causes, both visible in the design:

1. **The sums are never restarted after an alarm.** The note kept them as
   "evidence"; textbook CUSUM restarts at zero after it signals. Once a sum
   crosses h it stays over it for as long as the signal is anywhere off its
   reference.
2. **One fixed reference for a signal with daily seasonality.** The simulator
   has a daily cycle; against a single median, half the day is persistently
   "high" and half "low", which a CUSUM accumulates by design. With 19
   signals and the maximum taken across them, at least one is always off.

**Not adopted.** A version 2 (restart after alarm, a time-of-day reference,
a false-alarm bound in the success rule) is the next step, pre-registered
before it runs.

## Notes

- False alarms per day = false-positive windows / (test windows x 20s), pooled: one alarm lasting an hour counts once per window in it.
- Separate false alarms / resource-day = runs of consecutive false-positive windows over the same pooled time: one stuck alarm counts once.
- Refit data never reads labels. The one label touchpoint is the harness's existing per-episode hysteresis `reset()`, inherited unchanged from the fit-once path so both rows stay comparable.
