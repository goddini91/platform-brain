---
name: architecture-review
description: Review the architecture of a service or the whole platform against AWS Well-Architected pillars, project principles, NFRs (SLO, RTO/RPO) and failure modes; produce ranked risks and tasks. Use for periodic reviews, before major changes, after incidents, or when asked "is this designed well", "what are our weak spots".
---
# Architecture review

## Inputs (read only what's needed)
- Scope: one service (`knowledge/services/<name>.yaml` + its dependencies) or the platform
  (`architecture/containers.md`, `coverage.md`).
- `architecture/principles.md`, relevant ADRs, `state/SUMMARY.md`, SLO status, threat model.
- Evidence from snapshots (jq) – multi-AZ, backups, scaling config, alerts, cost.

## Method
1. **NFR fit:** declared tier/SLO/RTO/RPO vs what exists (backups frequency vs RPO, single-AZ vs RTO,
   alerts vs SLO). Unknown NFRs are a finding.
2. **Failure modes:** walk `references/well-architected.md` § Failure modes for every component on the
   critical path: AZ loss, node loss, dependency down, DB failover, DNS, certificate expiry, quota,
   bad deploy, credential leak. For each: impact, detection, recovery, gap.
3. **Pillars:** quick pass over the six Well-Architected pillars with the checklist; only note real gaps.
4. **Principles:** each violation with evidence, or a linked ADR that justifies it.

## Output
`knowledge/architecture/reviews/YYYY-MM-DD-<scope>.md` (≤ 1.5 pages):
- Summary: 3 lines – overall state, top risk, recommended next step.
- Risks table: `| # | risk | evidence | likelihood | impact | fix | effort |`, ranked by likelihood × impact, max 10.
- Failure-mode table for the critical path (short).
Then propose tasks for the top risks (`./pb task new ... --area architecture`) and ADR/RFC where a
decision is needed (design-doc skill). Summarise to the user in ≤ 10 lines.
