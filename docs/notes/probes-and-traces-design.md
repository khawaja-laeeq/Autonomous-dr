# Synthetic probes and trace signals -- design (blind spots, step 7)

> Design only. The probe runner lives in `core/` (BACKEND / simulator area),
> so the backend code is built with the backend owner; this note fixes what
> the AI side needs from it.

## 1. Why

Host metrics cannot see a service that is up and fast but **wrong**, or a
failure **between** services: a bad deploy returning errors with 200 status
codes, an expired TLS certificate, DNS resolving to the wrong place, a slow
downstream call. Those are where real outages often start.

## 2. Synthetic probes

A probe calls a service the way a user would, every collector tick, from
outside the resource.

| Probe signal | Unit | Catches |
| --- | --- | --- |
| `probe_success` | 0-1 fraction of recent probes passing | the service answers wrongly while host metrics look fine |
| `probe_latency_ms` | ms, end to end | slowness users feel, including DNS and TLS time |
| `probe_tls_days_left` | days | certificate expiry, before it breaks |
| `probe_dns_ok` | 0-1 | DNS misconfiguration |

A probe passes only if the status code **and** a content check (an expected
string or JSON field) both pass, so "200 with an error page" fails.

## 3. Trace signals (from the Online Boutique testbed, Phase 2)

OpenTelemetry traces between services give, per service edge (caller -> callee):

| Trace signal | Catches |
| --- | --- |
| `edge_error_rate` | one service failing its callers while it looks healthy itself |
| `edge_latency_p95_ms` | a slow dependency dragging its callers |

These also feed the dependency graph (Phase 4, roadmap step 17), which is why
traces are collected once and used twice.

## 4. How the AI side uses them

They are more signals in the same `MetricWindow.values`, so every detector,
retraining, the drift guardrails and CUSUM use them unchanged. Adding them to
the detector inputs is the same kind of change as ADR-0013 (metric-list hash),
and needs the same team decision.

## 5. Evaluation (pre-registered when built)

Simulator fault types for each blind spot (wrong-content response, expired
certificate, slow dependency), generated with exact labels, and a run showing
catches with and without the probe and trace signals.
