# Latest-reading gate against "echo" false alarms -- design, pre-registered

> Fixed before any gated detector is scored. A change is a new commit with a
> reason.

## 1. The problem (measured)

On `nab-aws` with rolling retraining, Isolation Forest still raises 253
separate false alarms; the most common length is **exactly 10 windows**
(39 of the 120 lasting 35 min-2 h). That is the echo of a single odd reading:
each window summarises its last 12 samples (mean / std / last), so one odd
sample stays inside 12 consecutive windows; with the 3-breach rule that is a
12 - 2 = **10-window alarm** caused by **one** reading.

## 2. The gate (locked)

For a gated detector, a window counts as a **breach** only if **both**:

1. the wrapped detector's score is above its own trained cut-off (unchanged);
2. the window's **newest reading** is outside the **Tukey fence** of the
   training data for at least one signal:
   `x < Q1 - 1.5 x IQR` or `x > Q3 + 1.5 x IQR`, with Q1 / Q3 / IQR over
   every training sample of that signal. A signal with zero IQR has a zero-width
   fence, so any departure from its constant value passes the gate.

The alarm still needs 3 consecutive breaches. No parameter is tuned: 1.5 is
Tukey's standard fence. The wrapped detector, its features, its cut-off and
its retraining are all unchanged.

Expected effect: one odd sample can breach only while it is the newest
reading, so it can no longer produce an alarm on its own. A fault whose
readings stay outside the fence keeps alarming.

Known risk, stated now: an anomaly where every signal stays inside its own
fence and only the *combination* is unusual (Isolation Forest's strength) is
blocked by the gate. The caught count measures this cost.

## 3. Detectors

`iforest_gated`, `pyod_ecod_gated`, `lstm_v2_gated`, `ensemble_gated` -- each
the gate around the named detector, every other setting identical.

## 4. Runs

- `nab-aws`: gated vs ungated, both `+rolling` (the deployed configuration).
- `smd`: gated vs ungated, fit-once (rolling on SMD costs ~8 h per detector
  pair, excluded on budget, decided now).

## 5. Success rule (decided now)

For each detector, the gated version **succeeds** if, against its ungated
version on the same dataset and configuration:

- **separate false alarms per resource-day fall by at least 20 %**, and
- **caught anomalies fall by at most 1 on `nab-aws`** and **by at most 2 %
  on `smd`**.

The gate is **adopted** if it succeeds for `iforest` on **both** datasets.
Every detector's outcome is reported either way.
