---
name: onboard-project
description: Discover and map a new or unfamiliar platform end to end – access check, live inventory, CloudTrail activity, repos and pipelines, monitoring and security baseline, service catalog, architecture map, coverage gaps and questions for people. Use when starting on a project, after major changes, or when the user says "onboard", "map the platform", "what do we have here".
---
# Onboard project

Progress lives in `knowledge/onboarding.md` (status per phase + open questions). Update it after
each phase. Report to the user briefly between phases; don't wait for approval unless something
is blocked.

## Phase 0 – Access (blocking)
- Make sure `project.yaml` has accounts (read-only profiles), kube contexts, git org/repos,
  Prometheus URL. Ask the user for what's missing.
- `./pb doctor` → every ✗ is a blocker; ! is a degraded capability (say which).

## Phase 1–4 – Facts
```bash
./pb repos sync              # add --discover to pull every repo of the org
./pb snapshot                # aws, k8s, cloudtrail, repos, monitoring, security, slo, business → SUMMARY.md
```
Read `state/SUMMARY.md`. Drill down with `jq` on `state/snapshots/*.json` (see infra-state skill).
Note in onboarding.md: accounts/regions in use, entry points (Route53, CloudFront, LBs, ingress hosts),
compute, data stores, who writes infra (CloudTrail writers: CI vs console), top costs.

## Phase 5 – Correlate
```bash
./pb map draft               # draft services/*.yaml from k8s workloads, RDS, caches, queues
```
Then improve drafts using evidence – don't guess:
- `depends_on`: env vars / configmaps referencing hosts (`kubectl get deploy -o json | jq` on env),
  security group rules, service names in code, CloudTrail role usage.
- `repo.app` / `repo.iac` / `repo.deploy`: image names ↔ repos, ArgoCD apps, terraform roots
  (repos snapshot), grep for resource identifiers in IaC.
- `observability.alerts`: alert rules whose labels match the namespace/service.
- `entry_points`: ingress hosts, LB DNS, Route53 records.
```bash
./pb map build --create-tasks   # architecture/containers.md, context.md, coverage.md + gap tasks
```

## Phase 6 – Validate with people
Generate "Open questions for people" in onboarding.md from gaps: owner unknown, tier/criticality,
why something is public/single-AZ/unmanaged, intended vs actual. One line each, grouped by person/team
if known. Draft the message to send (writing skill, ≤ 10 lines) – the user sends it.
When answers come back: set `status: confirmed`, owner, tier, criticality, data_classification;
write ADRs for intentional exceptions.

## Phase 7 – Baselines
- SLOs for tier-1 services (observability skill), business KPIs in `metrics/business.yaml`.
- Adjust `architecture/principles.md` to the project; first `architecture-review` of tier-1 services.
- Draft `target/architecture.md` + `target/roadmap.md` from the biggest gaps; epics → tasks.

## Output to the user at the end
≤ 15 lines: what the platform is (1–2 lines), top 5 risks with evidence, coverage score, questions
for people, proposed next 3 tasks. Details live in knowledge/.
