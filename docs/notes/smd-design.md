# SMD adapter -- design, pre-registered before any result

> **Written before the harness runs on `smd`.** Decisions below are frozen;
> any deviation forced by the data itself is called out in
> `docs/results/results-smd-rolling.md`, not folded back into this doc.

## Why SMD

`nab-aws` decided the rolling-retraining rule on **23** labelled anomalies.
One more or one fewer caught moves the result, so it needs a larger, real,
independently labelled test. SMD has **327** labelled anomaly segments.

## Source

Server Machine Dataset (SMD), `ServerMachineDataset/` in
https://github.com/NetManAIOps/OmniAnomaly, MIT licence. Cite: Su, Y., Zhao,
Y., Niu, C., Liu, R., Sun, W., & Pei, D. (2019). Robust Anomaly Detection for
Multivariate Time Series through Stochastic Recurrent Neural Network. KDD
2019. doi:10.1145/3292500.3330672. Read from a local checkout
(`--source`, default `C:/data/SMD`), never copied into this repo.

## What it is (checked on the local copy before this note)

| | |
| --- | --- |
| Machines | 28 (`machine-1-1` ... `machine-3-11`), one resource each |
| Signals | 38 per machine, **anonymised**, already min-max scaled to 0-1 |
| Sampling | 1 minute |
| Train rows | 708,405 (first half of each machine's ~5 weeks, unlabelled) |
| Test rows | 708,420 (second half, labelled per row) |
| Labelled segments | 327 (4.16% of test rows); 2 min to 3,161 min, median 11 |

## Signals

The 38 columns have no public names, so they cannot be mapped onto the
canonical signals the way NAB's were. They are named `smd_00` ... `smd_37`,
and the manifest lists them as `detector_signals`; the harness passes that
list to every detector (`signals=`, default unchanged for every other
dataset). Consequences, accepted in advance:

- No scale floors exist for these names, so `threshold_v2` = `threshold` and
  `lstm_v2` = `lstm` by construction. Only the base versions run.
- The settled-new-level hard limits (cpu / memory / disk / health) never
  apply, because none of those signals exist here. Steady and not-climbing
  still do.

## Time and windows

SMD has no timestamps. Rows get synthetic ones: `2019-01-01T00:00:00Z` plus
60 s per row, test rows directly after train rows (the paper's two halves of
one period). Windows are 12 rows (12 min), sliding by one row, the same shape
as `nab-aws`.

Stored like NAB, that is ~1.4 M windows x 38 x 12 floats, about 5.6 GB. So
the adapter stores the **rows** (`rows/<machine>.csv`, gitignored, ~470 MB) and
the harness builds windows from them on load when the manifest says
`"window_source": "rows"`. Same windows, built at read time.

## Split and labels

SMD's own protocol: the train file trains, the test file is test. No
validation slice. The train half is unlabelled and is treated as normal, as
in the literature; nothing in it is dropped. Each contiguous run of `1`s in
`test_label` is one episode, from its first row's time to its last row's time
+ 60 s. `interpretation_label` (which dimensions were at fault) is not used.

## Metrics

The harness's own window-level precision / recall / F1, false alarms per day
(60 s windows), detection delay. **No point adjustment**, so these F1 numbers
are not comparable to the point-adjusted F1 most SMD papers report, and are
not presented as if they were.

## Detectors

- `threshold`, `iforest`, `pyod_ecod`: fit-once **and** `+rolling`
  (`docs/notes/rolling-retrain-design.md`, unchanged).
- `lstm`: fit-once only. On CPU, rolling LSTM on SMD is estimated at about a
  day of compute (28 machines x ~17 nightly refits on up to ~50k windows,
  20 epochs each), so it is excluded on budget, decided now.

## Success rule (same as `nab-aws`, decided now)

At least one learned detector with rolling retraining (`iforest+rolling` or
`pyod_ecod+rolling`) beats **static** `threshold` on **both** F1 and false
alarms per day on `smd`. Whatever happens is reported, including a failure
that contradicts the `nab-aws` pass.
