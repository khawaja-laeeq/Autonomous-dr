# CUSUM version 3 -- design, pre-registered

> Version 2 caught every small step but raised 129 separate false alarms per
> resource-day (`docs/results/results-v7-subtle-s11.md`) because its decision
> interval h = 5 is the single-series textbook value while it watches 19
> signals at once. Versions 1 and 2 stay as they are; this adds `cusum_v3`.
> Fixed before `cusum_v3` is scored on anything.

## 1. The one change: h from a false-alarm target, by theory

Everything is version 2 (restart after alarm, per-hour reference, k = 0.5,
newest reading, max across signals, 3-breach hysteresis, fit-once), except
that **h is computed at fit time** instead of fixed at 5:

- Target: **one false signal per resource per day**, about what the accepted
  detectors already raise (1.3-2.1 separate false alarms per resource-day).
- Samples per day `n = 86400 / step_seconds` of the training windows.
- With `m` signals monitored and two sides each, the per-side, per-signal
  in-control average run length needed is `ARL = 2 x m x n`.
- Siegmund's approximation for a one-sided CUSUM on standardised normal data
  with reference k: `ARL ~ (exp(2kb) - 2kb - 1) / (2k^2)`, `b = h + 1.166`.
  With k = 0.5 this is `ARL ~ 2 (e^b - b - 1)`; h is solved from it
  numerically.

Example: 19 signals at 20 s readings gives `ARL = 164,160` and **h ~ 10.1**
(instead of 5). A +15-point small step (~1.5 sigma) then needs about 10
readings (~3.3 min) to reach h, inside the 5-minute fault.

Stated limit: the formula assumes independent, normal signals. Real metrics
have heavier tails and correlated signals, so the realised false-alarm rate
can differ; the success rule below measures it rather than trusting it.

## 2. Fresh test data

`v7-subtle-s11` has now shaped the design, so `cusum_v3` is scored on
**`v7-subtle-s13`**: generated after this note is committed, `v7-subtle`'s
exact command except `--version v7-subtle-s13 --seed 13`, written to
`D:/khawa/autonomous-dr-data` (the C: drive is nearly full).

## 3. Success rule (same bound as version 2)

On `v7-subtle-s13`, `cusum_v3` **PASSES** only if:

1. it catches more `small_step` episodes than `threshold` and every other
   existing detector; **and**
2. its separate false alarms per resource-day are no higher than the noisiest
   existing detector on the same dataset, and its false-positive windows per
   day no higher than 2x that detector's.
