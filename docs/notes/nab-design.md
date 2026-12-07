# NAB adapter -- design, pre-registered before any result

> **Written before the harness runs on `nab-aws`.** Decisions below are frozen;
> any deviation forced by the data itself is called out in
> `docs/results/results-nab-aws.md`, not folded back into this doc.

## Source

NAB `realAWSCloudwatch`, MIT licence (`LICENSE.txt`, Numenta Inc.). Cite:
Ahmad, S., Lavin, A., Purdy, S., & Agha, Z. (2017). Unsupervised real-time
anomaly detection for streaming data. Neurocomputing.
doi:10.1016/j.neucom.2017.04.070.

## Files

14 of the 17 `realAWSCloudwatch` files map to our schema: 10 `cpu_percent`,
3 `net_in_bytes`, 1 `request_rate`. Excluded: the 2 `ec2_disk_write_bytes_*`
files (no matching signal -- schema has `disk_io_ops` in ops/s, these are
bytes) and `grok_asg_anomaly` (unknown/undocumented metric).
`ec2_cpu_utilization_c6585a` has zero labelled windows; it is kept, mapped as
`cpu_percent`, for false-alarm counts only -- it contributes no `episodes_in_test`
but every breach on it is a false positive.

## Units

`net_in_bytes` and `request_rate` are NAB 5-minute bucket sums, not
instantaneous rates: divide by 300 to get bytes/s and req/s respectively.
`cpu_percent` is already 0-100, unchanged.

## Split

NAB's own protocol, not ADR-0008's 70/15/15. Train = first 15% of each file
(the probationary period), test = the remaining 85%. No validation slice --
the LSTM trains the full `MAX_EPOCHS` (20), same as it did on v6, with no
early stopping. Training windows overlapping a labelled window are dropped,
same `_fault_at`-based rule the harness already applies to every other split.
This is a plain `int(n * 0.15)` cut, not NAB's own
`min(0.15n, 0.15*5000)`-capped formula -- our files are short enough
(1243-4730 rows) that the cap rarely binds, and the plain cut is what keeps
this split a one-line addition next to `time_based_split` rather than a second
thing to maintain.

## Settings

Unchanged, counted in samples, not re-tuned for NAB: window 12 samples
(1 hour at NAB's 5-minute step), 3-consecutive-breach rule, Tukey IQR fence
on training scores. No detector hyperparameter is touched by this adapter.

## Detectors

`threshold`, `threshold_v2`, `iforest`, `pyod_ecod`, `lstm`, `lstm_v2`. `v2`
is primary -- pre-registered (`docs/notes/scale-floor-v2.md`, `b33093d`)
before NAB was ever read. `v1` is also reported, for comparison only.

## Primary measures

Anomaly windows caught (any alarm inside a labelled window) over total
labelled windows, and false alarms per day (alarms outside every labelled
window, pooled test-slice seconds converted to days). Secondary: window-level
precision, recall, F1.

## Limitation

About 2 days of training data per file (15% of a ~14-day series), and one
signal per resource -- none of our 19-signal cross-signal correlation
structure is exercised here. This is a sensitivity run on real telemetry, not
a replacement for the v6 simulator results.
