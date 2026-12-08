# platform-brain

Operating repo for one platform (AWS / EKS / Terraform): project memory, live facts, tasks,
architecture, SLOs, security and PR automation. Entry point for everything: `./pb`.
Project settings: `project.yaml`.

## Template repo
If `.pb-template` exists, this is the generic template: no project data at all (no catalog entries,
tasks, journal, ADRs, account IDs, hostnames, names). Improve tooling, skills and templates only;
`python3 scripts/template_check.py` must pass. In a project repo the marker is deleted.

## Session start
A hook has injected `work/NOW.md`, active tasks and `state/SUMMARY.md`. Don't re-read them.

## Where things live
| Path | What | Writer |
|---|---|---|
| `state/` | Live facts: snapshots, SUMMARY.md | `./pb` collectors only – never hand-edit |
| `knowledge/INDEX.md` | Index of everything below – read first, open only what you need | Claude + human |
| `knowledge/services/` | Service catalog: owner, tier, deps, repos, alerts, SLO, RTO/RPO | `pb map draft` + human |
| `knowledge/architecture/` | Generated map (containers/context/coverage), principles, threat model, reviews | `pb map build` + skills |
| `knowledge/slo/`, `knowledge/metrics/` | SLO/SLA definitions, business KPIs | observability skill |
| `knowledge/adr/`, `rfc/`, `runbooks/`, `target/` | Decisions, proposals, how-tos, direction | skills + human |
| `work/` | NOW.md (≤ 40 lines), tasks/T-NNN, done/, journal/ | `./pb task` + Claude |
| `workspace/` | Local clones of project repos (git-ignored) | `./pb repos sync` |

## Hard rules
1. **Read-only against live infra by default.** For any mutation, explain the change and blast
   radius; the guard hook asks the human. Never bypass it (no wrapping in scripts, eval, aliases).
2. **Never hand-edit `state/` or generated files** (`architecture/containers.md`, `context.md`, `coverage.md`).
   Fix the collector or the catalog instead.
3. **No raw dumps in context.** `jq` filters on snapshots, `--tail`, `head`; big output → `/tmp/pb/`.
4. **Knowledge first.** Answer "how/why" from `knowledge/` and cite the path; if missing, say so and offer to add it.
5. **Every change goes through a PR** with `pb check`; branch `T-NNN-slug`. Never push to main, merge,
   or approve – the human decides on the pipeline's review.
6. **Write like a human, briefly** – the `writing` skill applies to every PR, review, commit, doc and message.
7. **Leave a trail.** Findings into the task file as you go; `harvest-session` before ending or compacting.
8. **Secrets:** never print values; `.env`, `*.tfstate`, kubeconfigs and AWS credentials are denied.

## Skills (load on demand)
onboard-project · infra-state · tasks · harvest-session · incident-triage · change-review ·
pr-author · pr-review · architecture-review · design-doc · threat-model · observability ·
security-audit · writing

## Commands
`./pb doctor` · `./pb snapshot` · `./pb summary` · `./pb task next` · `./pb map build` ·
`./pb slo` · `./pb metrics` · `./pb triage <svc>` · `./pb check` · `./pb tfplan plan.json` ·
`./pb pr context` · `./pb repos sync|status` · `./pb --help`
