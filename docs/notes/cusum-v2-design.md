# CUSUM version 2 -- design, pre-registered

> Version 1 (`docs/notes/cusum-design.md`) passed its rule on paper but was in
> alarm ~96 % of the time (`docs/results/results-v7-subtle.md`). Version 1 and
> its result stay as they are; this adds `cusum_v2`. Fixed before `cusum_v2`
> is scored on anything.

## 1. Changes from version 1 (both textbook, no tuned number)

1. **Restart after an alarm.** When an alarm fires (the 3rd consecutive
   breach), every signal's sums restart at zero, as textbook CUSUM does after
   an out-of-control signal. A shift that persists re-accumulates and alarms
   again; a one-off excursion does not keep the alarm on forever.
2. **Time-of-day reference.** Each signal's reference (median, IQR / 1.349)
   is computed **per hour of day** from the training data, so a daily cycle is
   not read as drift. An hour with fewer than 30 training samples for a signal
   falls back to that signal's all-day reference.

Unchanged: k = 0.5, h = 5, newest reading per window, score = largest sum
across signals, 3-breach hysteresis, fit-once only, `reset()` = hysteresis.

## 2. Fresh test data

Version 1's failure was diagnosed on `v7-subtle`, so scoring version 2 there
again would reuse a test set that has already shaped the design.
`cusum_v2` is scored on **`v7-subtle-s11`**: generated after this note is
committed, with `v7-subtle`'s exact command except `--version v7-subtle-s11
--seed 11`.

## 3. Success rule (decided now; it bounds false alarms this time)

On `v7-subtle-s11`, `cusum_v2` **PASSES** only if **both**:

1. it catches **more `small_step` episodes** than `threshold` and than every
   other existing detector (`iforest`, `lstm_v2`, `pyod_ecod`); and
2. its **separate false alarms per resource-day** are **no higher than the
   noisiest existing detector** on the same dataset (a detector we already
   accept), **and** its false-positive windows per day are no higher than 2x
   that detector's.

Also reported: `v6`, `nab-aws` false-alarm cost.
