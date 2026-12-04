# CUSUM version 4 -- design, pre-registered (last attempt this round)

> Version 3 set h from Siegmund's normal-theory approximation and still raised
> 41.9 separate false alarms per resource-day against a bound of 2.19
> (`docs/results/results-v7-subtle-s13.md`): the data is skewed, heavy-tailed
> and correlated, so theory underestimates false signals. Versions 1-3 stay as
> they are; this adds `cusum_v4`. Fixed before `cusum_v4` is scored.

## 1. The one change: h calibrated on the model's own normal data

Everything is version 2 (restart after alarm, per-hour reference, k = 0.5,
newest reading, max across signals, 3-breach hysteresis, fit-once), except h:

1. The training windows (normal only, as for every detector) are split in
   time: the **first 80 %** fit the per-hour reference; the **last 20 %**
   are the **calibration** slice. No labels, no test data.
2. On the calibration slice, the CUSUM is replayed for each candidate h, and
   **h is the smallest value whose number of separate alarms is at most
   1 per day** of calibration data (the same target as version 3), searched
   over 0.5 to 200 in steps of 0.5.
3. The reference stays the one fitted on the first 80 % (the anchor).

This measures the false-alarm rate on real normal data instead of assuming a
distribution. Its own limit: calibration data is normal by construction, so
h is tuned to "no faults", and test-time normal can differ from it.

## 2. Fresh test data

`cusum_v4` is scored on **`v7-subtle-s17`**: generated after this note is
committed, `v7-subtle`'s exact command except `--version v7-subtle-s17
--seed 17`, on `D:/khawa/autonomous-dr-data`.

## 3. Success rule (same as versions 2 and 3)

On `v7-subtle-s17`, `cusum_v4` **PASSES** only if it catches more
`small_step` episodes than `threshold` and every other existing detector,
**and** its separate false alarms per resource-day are no higher than the
noisiest existing detector's, with false-positive windows per day no higher
than 2x that detector's.

## 4. Stopping rule (decided now)

If version 4 fails, CUSUM is **not** iterated further in this round: it stays
out of the system, and the gap -- every adopted detector misses sub-2-sigma
small steps -- is reported as an open limitation with versions 1-4's numbers.
