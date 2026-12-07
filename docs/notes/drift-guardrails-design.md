# Drift guardrails for "accept the new normal" -- design, pre-registered

> Version 2 of rule 5 in `docs/notes/rolling-retrain-design.md`. Fixed before
> it is run on any dataset. Version 1 (`--retrain rolling`) and its results
> stay exactly as they are; this adds `--retrain rolling_guarded`.

## 1. The hole in version 1

Rule 5 accepts a level as the new normal after 2 h of steady, flagged,
non-climbing readings below the hard limits. A patient attacker can exploit
it: raise a signal a little, hold it flat for 2 h, repeat. Each step passes;
the total does not. After an accepted change, refits also train only on the
new level, so nothing remembers where normal started. A month-long creep
(+1 % a day) or a staircase (+2 % every 2 h) on a bank's server would be
absorbed step by step.

## 2. Guardrails (locked)

1. **Anchor.** Each resource keeps its **approved normal**: the per-signal
   median and spread (IQR) of its initial training data. Refits, nightly or
   new-level, never move the anchor. Only a human can (out of the harness's
   scope: the harness has no human, so its anchor never moves).
2. **Total drift limit.** A new level is accepted only if, for every signal,
   `|new level median - anchor median| <= 3 x anchor IQR` (Tukey's "far
   out" fence). Otherwise it is **escalated**, not accepted: the detector
   keeps alarming and the escalation is counted.
3. **Rate limit.** At most **one** accepted level per resource per **24 h**.
   A second qualifying level within 24 h of the last acceptance is
   escalated.
4. **No-auto-accept mode** ("bank mode"): with `auto_accept=False`, no level
   is ever accepted automatically; every qualifying level is escalated.
   Not the evaluation default; reported only in the tests.
5. Everything else in rule 5 is unchanged (2 h window, >= 90 % flagged,
   steady, not climbing, hard limits).

An anchor IQR of 0 (a constant signal) allows no drift at all on that signal.

## 3. What success means (decided now)

**Safety (must hold, tested with synthetic attacks in the unit tests):**
- staircase of +2 every 2 h on a signal with anchor IQR 2: escalated no later
  than the step that takes the total past 3 x IQR = 6, and never accepted
  beyond it;
- a ramp of +1 per day for 30 days: never accepted past the limit;
- a single shift within the limit is still accepted, once;
- two qualifying shifts within 24 h: the second is escalated;
- `auto_accept=False`: nothing is ever accepted.

**Cost (measured on `nab-aws`, reported whatever it is):** real services also
make large one-off changes, which this now escalates instead of learning. So
`+rolling_guarded` is expected to raise **more** false alarms than
`+rolling` (v1). It is reported next to v1 with the number of escalations, so
the price of the safety is a stated number, not a hidden one. There is no
pass/fail on this part: it is a trade-off for the operator to choose (auto vs.
guarded vs. bank mode).
