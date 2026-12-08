---
name: design-doc
description: Drive a technical decision from problem to RFC to ADR – requirements, options with trade-offs and cost, migration and rollback, follow-up tasks. Use when the user proposes a significant change (new service, migration, tool choice, re-architecture) or asks "how should we design/solve X".
---
# Design doc (RFC → ADR)

1. **Frame:** problem with evidence (metrics, incidents, cost, coverage gaps), goals, non-goals.
   Ask the user for constraints you can't infer (budget, deadline, compliance). Max 3 questions.
2. **Requirements:** functional + NFR (SLO, RTO/RPO, data class, security, cost ceiling). Pull current
   values from the catalog and SUMMARY.
3. **Options:** 2–3 real options + "do nothing". Fill the comparison table in
   `knowledge/rfc/0000-template.md`: reliability, security, monthly + one-off cost, ops load, migration risk.
   Check each against `architecture/principles.md`. Search for current vendor docs/pricing when it matters.
4. **Recommend:** one option, what we give up, why now.
5. **Migration & rollback:** phases that are each reversible, verification per phase, rollback trigger.
6. **Write** `knowledge/rfc/NNNN-<slug>.md` (≤ 2 pages, writing skill). Show the user.
7. **On acceptance:** ADR `knowledge/adr/NNNN-<slug>.md` (≤ 1 page), tasks per phase
   (`./pb task new ... --area <area>`), roadmap row in `target/roadmap.md`, index line in INDEX.md.
