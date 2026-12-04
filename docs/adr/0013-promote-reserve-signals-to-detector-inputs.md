# ADR-0013: Promote the five reserve signals to detector inputs

- **Status:** Proposed
- **Date:** 2026-12-04
- **Deciders:** BACKEND, FRONTEND, AI (all three, always)
- **Affects:** `core/signals.py` (`DETECTOR_SIGNALS`), `docs/metric-schema.md`,
  every dataset's metric-list hash, `ml/detectors/*`

## Context

The detectors read 19 signals (`DETECTOR_SIGNALS`: the 20 canonical minus
`uptime_seconds`). Five more are already collected every 10 s and stored,
but nothing reads them (`RESERVE_SIGNALS`):

| Reserve signal | Blind spot it covers today |
| --- | --- |
| `open_file_descriptors` | a file-descriptor leak: the server looks healthy until it suddenly cannot open a socket |
| `gc_pause_ms` | an application stalling in garbage collection while CPU and memory look normal |
| `swap_used_percent` | memory pressure that `memory_percent` hides once the OS starts swapping |
| `tcp_retransmit_rate` | a degrading network path before packets are dropped outright |
| `replication_lag_seconds` | a database replica falling behind, invisible to host metrics |

These are exactly the "problem inside one app while the host looks fine"
cases the detector cannot see (a known limitation since the Week 10 review).
Their history is already in InfluxDB, which is what makes promotion cheap now
and is the reason `docs/metric-schema.md` says promotion is an ADR, not a
migration.

## Decision

We add the five reserve signals to `DETECTOR_SIGNALS`, so every detector reads
24 signals. Absent stays null: a reserve signal that does not apply to a
resource (replication lag on a web server) is omitted, never zero-filled, as
for the canonical signals.

## Consequences

**Good:** five real blind spots become visible to every detector, using
history that already exists.

**Bad:** the metric-list hash changes, so every existing dataset (v1-v7,
`nab-aws`, `smd`) is scored with the old list and is not directly comparable
to results with the new one; the simulator must generate realistic values and
faults for these signals, or the new inputs are noise; CUSUM v3's decision
interval grows with the number of signals (more signals, higher h).

**Neutral:** `nab-aws` and `smd` are unaffected in practice: they carry none of
these signals.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Keep them reserve-only | leaves the blind spots open while their data sits unused |
| Promote only `open_file_descriptors` and `gc_pause_ms` | smaller change, but the choice would be a guess; all five have a distinct blind spot |
| Synthetic probes instead | complementary, not a replacement: see `docs/notes/probes-and-traces-design.md` |

## Revisit when

The simulator can inject faults on these signals and a pre-registered run
shows whether promoting them changes catches or false alarms.
