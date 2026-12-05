# CUSUM detector for small and slow changes -- design, pre-registered

> Fixed before the detector is scored on any dataset. Changing a setting is
> a new commit with a reason.

## 1. Why

Every detector catches **0 of 5** `small_step` faults on v6 seed 42
(`docs/results/results-v6-rolling.json`, `by_shape`). The simulator's
`cpu_step_small` adds +15 CPU points against a baseline standard deviation of
8-12 -- under 2 sigma, for 5 minutes (`core/providers/simulated.py`). Every
current detector judges one 12-sample window at a time, so a shift that small
never looks unusual in any single window. Slow drift (`gradual_ramp`, and the
slow "new normal" attacks of `docs/notes/drift-guardrails-design.md`) has the
same shape: small per step, large in total.

CUSUM (Page, 1954) is the textbook detector for exactly this: it accumulates
small deviations from a reference until the total crosses a limit.

## 2. Detector (`cusum`), locked

- **Reference (the anchor):** per signal, the median and robust scale of the
  training data, `sigma = IQR / 1.349` (the IQR of a normal distribution is
  1.349 sigma). A signal with zero IQR falls back to its own magnitude, or
  1.0 -- the same fallback `ThresholdDetector` uses.
- **Input:** each window's **latest** sample per signal (windows slide by one
  sample, so this is the one new reading per window), as
  `z = (x - median) / sigma`.
- **Statistic:** two-sided tabular CUSUM per signal,
  `S+ = max(0, S+ + z - k)`, `S- = max(0, S- - z - k)`, with the textbook
  **k = 0.5** (tuned to detect a 1-sigma shift) and decision interval
  **h = 5** (Montgomery, *Introduction to Statistical Quality Control*).
- **Score:** the largest `S+` or `S-` across signals. **Breach** when the
  score is above h; **alarm** after 3 consecutive breaches, the same
  hysteresis every detector uses.
- **Fit-once only, by design.** Its job is to measure drift from the anchor.
  Retraining it would move the reference along with the drift it should
  catch, so it is not run `+rolling`.
- `reset()` resets the hysteresis only, like every other detector; the
  accumulated sums are evidence, not hysteresis, and are kept.

## 3. Data

- **v6 seed 42**: existing, all shapes.
- **v7-subtle (new)**: generated with v6's exact command
  (`docs/notes/gate-b-practice-v6.md`) except `--version v7-subtle --seed 7
  --shapes small_step gradual_ramp`, so its test slice holds tens of each
  subtle shape instead of 5.
- **nab-aws** and **smd**: reported for the false-alarm cost on real data.

## 4. Success rule (decided now)

**PASS** only if, on **v7-subtle**, `cusum` detects **more `small_step`
episodes than `threshold` and more than any other existing detector**, with
`gradual_ramp` reported alongside (catch rate and delay).

Reported, not part of the rule: false alarms on v6, nab-aws and smd. CUSUM is
expected to be noisier on real data, where "normal" itself moves; its intended
place is as an extra voice for slow drift (an ensemble member or a drift
alert), not a replacement for the current detectors. Whether to add it to the
ensemble is decided after these numbers, as a new pre-registered change.
