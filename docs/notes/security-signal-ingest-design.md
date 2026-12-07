# Security alerts as an input signal -- design (step 8)

> Design only. Connecting to a real AWS or Azure account needs credentials and
> may cost money, so it waits for the account owner.

## 1. Scope statement (for the thesis and the defence)

AutonomousDR detects and recovers from **operational** failures: outages,
overload, degradation. It is **not** an intrusion-detection system and does
not try to recognise attackers, malware or data theft itself. Security
detection is the job of dedicated tools built for it. This is stated in
`docs/limitations.md` and belongs in the plan's "Explicitly Out of Scope"
table.

## 2. What we do instead: read the security tools' alerts

| Source | What it already detects |
| --- | --- |
| AWS GuardDuty findings (via EventBridge or the GuardDuty API) | crypto-mining, credential misuse, port scans, unusual API calls |
| Microsoft Defender for Cloud alerts | the same class of threats on Azure |

Each finding becomes, per affected resource:

| Signal | Meaning |
| --- | --- |
| `security_alert_severity` | highest open finding's severity, 0-10 (provider scale), absent if none |
| `security_alert_count` | open findings on the resource |

## 3. How the system uses them

- **As context, not as a detector**: an open high-severity finding on a
  resource is attached to that resource's incident and to the RAG
  explanation, so a recovery decision knows a security tool is concerned.
- **As a decision-engine input**: a resource with an open high-severity
  finding is a worse failover **target** (it lowers that target's `ability`
  term), so the system does not move traffic onto a possibly compromised
  host.
- **Never as an automatic recovery trigger by itself**: security response is
  a human decision; the system raises it, it does not act on it alone.

## 4. Read-only access

GuardDuty / Defender **read** permissions only (for AWS, the managed
`AmazonGuardDutyReadOnlyAccess` policy), scoped per tenant, keys never in the
repository (NFR-S2).
