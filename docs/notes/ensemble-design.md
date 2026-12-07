# Ensemble detector -- design, pre-registered before any ensemble result

> **Fixed before the ensemble is scored on any dataset.** Same rule as every
> other design note here: a change is a new commit with a stated reason.
>
> **Honest limit of this pre-registration:** the single-detector results on
> `nab-aws` (`docs/results/results-nab-aws-rolling.md`) were already known
> when this was written. To keep that from steering the design, nothing below
> is chosen from those numbers: the members follow the roadmap (Isolation
> Forest + LSTM) plus one tie-breaker, the LSTM is the officially designated
> version, and the combination rule is the textbook majority vote with no
> tuned parameter.

## 1. Members

| Member | Why |
| --- | --- |
| `iforest` | roadmap: "Isolation Forest + LSTM together" |
| `lstm` | roadmap. `lstm`, not `lstm_v2`: `docs/notes/scale-floor-v2.md` keeps v1 official, and picking v2 because it scored better on NAB would be choosing from results |
| `pyod_ecod` | a third, different model family, so a majority exists; ECOD has no hyperparameters to tune |

Each member is built with the harness's kwargs (so SMD's `signals=` reaches
all three) and fitted on exactly the same `X` / `X_val`.

## 2. Combination rule

- A member **votes** for a window when its own score is above its own
  trained cut-off (`score > decision_threshold`, the same test each member's
  `is_breach` uses).
- The ensemble's score for a window is the **number of votes** (0-3). A
  window is an ensemble **breach** at **2 or more** votes.
- An **alarm** needs **3 consecutive** ensemble breaches, the same hysteresis
  every single detector uses (`CONSECUTIVE_BREACHES_REQUIRED`). Members' own
  streak counters are not used; only their raw votes are.

No weights, no thresholds to tune.

## 3. Runs

- `nab-aws`: `ensemble`, fit-once and `+rolling`
  (`docs/notes/rolling-retrain-design.md`, unchanged; a refit refits all
  three members).
- `smd`: `ensemble` fit-once only. Its LSTM member makes rolling cost what
  rolling LSTM does on SMD, which `docs/notes/smd-design.md` already excluded
  on compute budget.

## 4. Success rule (decided now)

**PASS** only if both hold:

1. `ensemble+rolling` beats static `threshold` on `nab-aws` on **both** F1
   and false alarms per day; and
2. `ensemble` (fit-once) beats static `threshold` on `smd` on **both** F1
   and false alarms per day.

Also reported, not part of the rule: whether the ensemble beats its **best
single member** on F1. If it does not, the ensemble adds complexity for
nothing on that dataset, and the results doc says so.
