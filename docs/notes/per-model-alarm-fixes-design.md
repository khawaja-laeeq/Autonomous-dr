# Per-model alarm fixes -- design, pre-registered

> Four fixes, each aimed at a cause measured in `docs/results/` (not assumed).
> Fixed before any of them is scored. Each is a new detector variant; every
> existing detector and result is unchanged.

## 0. What was measured

On `nab-aws` with retraining (`ml/datasets/nab-aws/predictions-*+rolling.jsonl`),
the alarm bursts during **real** anomalies:

| Detector | Bursts of 1-2 windows | Anomalies caught only by such bursts |
| --- | --- | --- |
| `iforest` | 12 % | 0 |
| `pyod_ecod` | 29 % | 2 |
| `lstm_v2` | 25 % | 2 |

So requiring 5 consecutive breaches costs `iforest` nothing and costs the
flickering detectors catches (`docs/results/results-nab-aws-c5.md`). And the
latest-reading gate blocked real anomalies that show only in a window's
overall shape (`docs/results/results-nab-aws-gate.md`).

## A. LSTM: freeze the forecast context during a breach (`lstm_v2_hold`)

**Cause:** the LSTM forecasts each window from the previous 6. Once a fault is
inside those 6, it forecasts the fault and the error falls, so it alarms
mostly at the onset.

**Fix:** a window whose score is a breach does **not** enter the forecast
context; the context keeps the last 6 non-breaching windows. During a fault
the LSTM keeps forecasting normal, so its error stays high. A long change of
normal is still handled by retraining and the new-level rule, which refit the
model and clear the context.

## B. Two-line (hysteresis) breach rule (`pyod_ecod_hyst`, `lstm_v2_hyst`)

**Cause:** per-window scores hover around the single cut-off during a fault
and flip above and below it.

**Fix:** a breach **starts** when the score is above the existing cut-off
(Q3 + 1.5 IQR of training scores, unchanged) and **continues** while the score
stays above a **lower line = Q3 of the training scores**. Both lines come from
the detector's own training scores; nothing is tuned.

## C. Gap-tolerant confirmation (`pyod_ecod_3of5`, `lstm_v2_3of5`)

**Cause:** the same flicker breaks a run of 3 consecutive breaches.

**Fix:** an alarm needs **3 breaches among the last 5 windows** instead of 3
in a row. For flickering detectors this tolerates the gaps inside a real
fault. (It is the wrong tool for blips, as `docs/notes/blip-confirmation-design.md`
explains; here it is used for the opposite problem.)

## D. Leave-one-out echo check (`iforest_loo`)

**Cause:** the first echo fix could not tell one odd reading from an odd
pattern.

**Fix:** when a window breaches, it is re-scored with its **single most
extreme reading removed** (the sample, across all signals, furthest from its
signal's training median in units of that signal's training IQR). If the
re-scored window is **below** the cut-off, one reading was the whole story:
an echo, and the breach is dropped. If it is still above, the pattern is real
and the breach stands.

## Runs

- `nab-aws`, all `+rolling`: each variant against its base detector.
- `smd`, fit-once: each variant against its base. `smd` did not inform any of
  these designs, so it **decides adoption**.

## Success rule (decided now, same for every variant)

Against its base detector on the same dataset and configuration, a variant
succeeds if:

- separate false alarms per resource-day **do not rise by more than 5 %**,
  and
- caught anomalies **rise**, or stay equal while separate false alarms fall
  by **at least 20 %**, and
- median detection delay rises by **no more than 2 windows**.

(A–C aim to recover catches without adding noise; D aims to cut noise without
losing catches. One rule covers both: better on one measure, not worse on the
other.)

A variant is **adopted** if it succeeds on `smd`, and does not lose more than
1 caught anomaly on `nab-aws`.
