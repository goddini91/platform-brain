---
name: threat-model
description: Build or update a STRIDE threat model from the architecture map – trust boundaries, sensitive data flows, threats with existing controls, risk and mitigations as tasks. Use for new services, PRs that change exposure or auth, compliance prep, or when asked "what could go wrong security-wise".
---
# Threat model

1. **Model:** from `architecture/containers.md` + catalog: components, entry points, data stores with
   `data_classification`, external dependencies, CI/CD → cloud access. Mark trust boundaries
   (internet→edge, edge→cluster, cluster→data, CI→accounts, third parties).
2. **Data flows:** for confidential/pii/financial data – where it enters, is stored, leaves; encryption
   in transit/at rest; who can read it (IAM/RBAC from snapshots, `aws iam` reads, `kubectl auth can-i`).
3. **STRIDE per boundary-crossing flow:** Spoofing (authN), Tampering (integrity, supply chain),
   Repudiation (audit logs), Information disclosure (exposure, encryption, logs), Denial of service
   (rate limits, quotas, autoscaling max), Elevation of privilege (IAM/RBAC breadth, pod security).
   Use evidence: security snapshot, SG rules, public endpoints, CloudTrail sensitive actions.
4. **Rate** likelihood × impact (low/med/high); keep existing controls in the table.
5. **Write** `knowledge/architecture/threat-model.md` (template there). Findings table only – no essays.
6. **Mitigations** for high risks → tasks (`--area security`); decisions to accept risk → ADR.
Reply ≤ 10 lines: top threats and proposed tasks.
