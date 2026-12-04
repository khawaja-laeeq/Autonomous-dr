# Longer confirmation against short "blip" false alarms -- design, pre-registered

> Fixed before it is scored. A change is a new commit with a reason.

## 1. The problem (measured on `nab-aws`, with retraining)

Of Isolation Forest's 253 separate false alarms, **71 last only 1-2
windows** (`ml/datasets/nab-aws/predictions-iforest+rolling.jsonl`). An alarm
of length L comes from a run of L + 2 consecutive breaches, because an alarm
needs 3 in a row. So every 1-2-window false alarm is a breach run of 3-4.

## 2. The change (one value, locked)

Every detector already takes the consecutive-breach count as a setting.
Raise it from **3 to 5** for the detector being tested. A breach run of 3 or 4
then never alarms, so every 1-2-window alarm disappears; a longer run alarms
2 windows later than before.

Not chosen: "k of n" rules such as 4 of the last 5. They tolerate a gap in a
run, which makes alarms easier to start, not harder, so they cannot remove
blips.

Honest limit: the value 5 was chosen by looking at `nab-aws`'s false-alarm
lengths, so `nab-aws` is not an unseen test for it. `smd` is, which is why it
decides adoption below.

## 3. Runs

- `nab-aws`: `iforest`, `pyod_ecod`, `lstm_v2`, with 3 vs 5, all `+rolling`.
- `smd`: `iforest` and `pyod_ecod`, with 3 vs 5, fit-once (rolling on SMD is
  excluded on compute budget, as in `docs/notes/echo-gate-design.md`).

## 4. Success rule (decided now)

For a detector on a dataset, 5 **succeeds** over 3 if:

- separate false alarms per resource-day fall by **at least 20 %**, and
- caught anomalies fall by **at most 1** on `nab-aws` and **at most 2 %** on
  `smd`, and
- median detection delay rises by **no more than 2 windows** (10 min on
  `nab-aws`, 2 min on `smd`).

**Adopted** if it succeeds for `iforest` on `smd` (the unseen dataset) and
does not fail the catches limit on `nab-aws`.
