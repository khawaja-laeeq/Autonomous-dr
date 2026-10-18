# NAB sensitivity run — real AWS CloudWatch telemetry, not simulator data

> Design pre-registered before this ran: `docs/notes/nab-design.md`. `v2`
> (`threshold_v2`/`lstm_v2`) is the primary scaling-floor rule, pre-registered
> in `docs/notes/scale-floor-v2.md` (`b33093d`) before any v2 result, on any
> dataset, was seen. `v1` (`threshold`/`lstm`) is reported alongside it for
> comparison only — this run does not change which is "official" (that
> remains v1 on v6, per `docs/notes/scale-floor-v2.md`).

## Dataset

`nab-aws`, built by `ml/datasets/make_nab_dataset.py` from NAB's
`realAWSCloudwatch` category (MIT licence; Ahmad et al. 2017,
doi:10.1016/j.neucom.2017.04.070). 14 of 17 files, 54,203 windows, 23
labelled anomaly windows. Split is NAB's own protocol, not ADR-0008's
70/15/15: first 15% of each file trains (normal-only, fault-overlapping
windows dropped), no validation slice, remaining 85% is test. See
`docs/notes/nab-design.md` for the full file list, unit conversions, and why
3 files are excluded.

## Sanity check (before scoring)

Row counts match the earlier feasibility report exactly for all 14 files —
no silent drift between that read-only check and what the adapter actually
built. Every one of the 23 labelled windows lands in the 85% test slice; none
fall in the 15% train slice, so no training-window filtering was needed on
this run (`kept == train_windows` for every file). This is the NAB protocol
working as intended: it is *why* NAB uses a small front-loaded probationary
period rather than ADR-0008's chronological 70/15/15, which the earlier
feasibility report found left only 3 of 17 files with any test-slice anomaly
at all.

| | |
| --- | --- |
| Files included | 14 |
| Labelled windows total | 23 |
| Labelled windows in train slice | 0 |
| Labelled windows in test slice | 23 |
| Pooled train windows (post-filter) | 8,127 |
| Pooled test windows | 46,076 |

## Results — pooled over all 14 files

"Caught" is any alarm inside a labelled window, out of 23 total. False alarms
per day is pooled false positives divided by pooled test-slice time
(46,076 windows x 300s = 159.98 days).

| Detector | Caught / Total | False alarms / day | Precision | Recall | F1 |
| --- | --- | --- | --- | --- | --- |
| `threshold` | 15 / 23 | 32.8 | 0.165 | 0.209 | 0.185 |
| `threshold_v2` | 15 / 23 | 32.8 | 0.165 | 0.209 | 0.185 |
| `iforest` | 19 / 23 | 61.0 | 0.152 | 0.353 | 0.212 |
| `pyod_ecod` | 19 / 23 | 3.9 | 0.393 | 0.081 | 0.135 |
| `lstm` | 21 / 23 | 78.4 | 0.139 | 0.409 | 0.207 |
| `lstm_v2` | 22 / 23 | 69.2 | 0.149 | 0.392 | 0.216 |

`threshold` and `threshold_v2` are identical: every file's `cpu_percent`
training IQR already exceeds the v2 floor (1.0), and `net_in_bytes`/
`request_rate` have no floor defined — so the v2 rule never actually changes
the fitted spread on this dataset. `lstm_v2` catches one more episode than
`lstm` (22 vs 21) at a lower false-alarm rate (69.2/day vs 78.4/day).

## Per-file caught counts — only files where detectors disagree

8 of 14 files have identical caught/total across every detector; the 6 below
do not.

| File | threshold | threshold_v2 | iforest | pyod_ecod | lstm | lstm_v2 |
| --- | --- | --- | --- | --- | --- | --- |
| `ec2_cpu_utilization_24ae8d` | 0/2 | 0/2 | 2/2 | 1/2 | 1/2 | 2/2 |
| `ec2_cpu_utilization_5f5533` | 0/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| `ec2_cpu_utilization_77c1ca` | 1/1 | 1/1 | 0/1 | 1/1 | 1/1 | 1/1 |
| `ec2_cpu_utilization_ac20cd` | 0/1 | 0/1 | 1/1 | 1/1 | 1/1 | 1/1 |
| `iio_us-east-1_i-a2eb1cd9_NetworkIn` | 0/2 | 0/2 | 0/2 | 1/2 | 2/2 | 2/2 |
| `rds_cpu_utilization_e47b3b` | 2/2 | 2/2 | 2/2 | 1/2 | 2/2 | 2/2 |

`ec2_cpu_utilization_c6585a` (no labelled windows) scored 0/0 for every
detector, as expected — it contributes to each detector's false-alarm count
only, not to caught/total.

## Reading this

- **Not a replacement for the v6 simulator results.** About 2 days of
  training data per file (15% of a ~14-day series) and one signal per
  resource — none of the 19-signal cross-signal structure the simulator
  exercises is touched here (`docs/notes/nab-design.md`, "Limitation").
- **`pyod_ecod` is the precision outlier** (0.393 precision, 0.081 recall,
  3.9 false alarms/day) — it is the most conservative detector on this
  dataset by a wide margin, at the cost of missing most anomalies outright.
- **`lstm`/`lstm_v2` catch the most episodes but at the highest false-alarm
  rates** (78.4 and 69.2/day respectively) — both train the full 20 epochs
  with no early stopping (no validation slice under the NAB protocol).
- **Delay is not reported here.** NAB's labelled windows are hours wide by
  construction (unlike the simulator's second-scale fault injection), so a
  detection-delay distribution over them would describe window width, not
  detector speed — left out rather than reported as a misleading number.

Regenerate with:

```
python -m ml.datasets.make_nab_dataset --source C:/data/NAB --version nab-aws
python -m ml.harness.evaluate --dataset-version nab-aws --split-mode nab \
    --detectors threshold threshold_v2 iforest pyod_ecod lstm lstm_v2
```
