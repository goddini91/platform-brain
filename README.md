# platform-brain

One repo to run one platform (AWS / EKS / Terraform) with Claude Code: live facts, project memory,
tasks, architecture map, SLO/SLA and business KPIs, security posture, and automated PR review.
Entry point: `./pb`. Settings: `project.yaml`.

## Quick start
```bash
pip install -r requirements.txt          # pyyaml, boto3
$EDITOR project.yaml                     # accounts (read-only profiles), kube contexts, repos, Prometheus
./pb doctor                              # access + tools; fix every ✗
./pb repos sync                          # clone project repos into workspace/
./pb snapshot                            # all collectors → state/SUMMARY.md
claude                                   # then: "onboard the project"
```

## What `pb` does
| Command | Result |
|---|---|
| `pb snapshot` / `pb collect <x>` | Read-only snapshots: aws, k8s, cloudtrail, repos, monitoring, security, slo, business |
| `pb summary` | `state/SUMMARY.md`: needs-attention list, facts per domain, drift (≤ 110 lines) |
| `pb map draft` / `pb map build [--create-tasks]` | Service catalog drafts → C4 map, coverage matrix, gaps → tasks |
| `pb slo` / `pb metrics` | Error budget, burn rates, SLA risk / KPI thresholds and week-over-week |
| `pb triage <service>` | Incident evidence + ranked hypotheses report |
| `pb task …` | Task lifecycle in `work/tasks/` |
| `pb check [path]` | PR checks for changed files: terraform fmt/validate, tflint, trivy, checkov, helm lint, kubeconform, yamllint, actionlint, hadolint, shellcheck, ruff, pytest, go test, gitleaks |
| `pb tfplan plan.json` | Plan risk: stateful replacements, IAM, network, blast radius |
| `pb pr context` / `pb pr publish` | Review bundle for Claude / post description + review + label |
| `pb repos sync\|status` | Clones, branches, open PRs |

## Layout
```
project.yaml          accounts, clusters, repos, monitoring, scanners, checks
CLAUDE.md             map + hard rules (loaded every session)
.claude/              settings, hooks (session context, bash guard), 14 skills, explorer agent
knowledge/            INDEX, services/, architecture/, slo/, metrics/, adr/, rfc/, runbooks/, target/
work/                 NOW.md, tasks/, done/, journal/
state/                snapshots/ (git-ignored) + SUMMARY.md
workspace/            repo clones (git-ignored)
pblib/                pb implementation (Python, stdlib + pyyaml/boto3)
ci/github/            pr-review.yml, nightly-snapshot.yml
tests/                guard, cloudtrail, end-to-end (moto + fake kubectl + fake Prometheus)
```

## Automated PR review
Copy `ci/github/pr-review.yml` into each project repo. On every PR:
1. `pb check` runs the checks that apply to the changed files; optional read-only `terraform plan` → `pb tfplan`.
2. `pb pr context` bundles the linked task (T-NNN from branch/title/body), affected catalog services,
   architecture principles, risk flags, check results and plan risk.
3. Claude (`pr-review` skill) reviews task fit, security, architecture, reliability, tests and writes a
   ≤ 15-line description, a ≤ 25-line review and a verdict.
4. `pb pr publish` puts the description at the top of the PR body (author text kept below), posts one
   review comment and sets `pb:looks-good` / `pb:changes-suggested` / `pb:needs-discussion`.

It never approves or merges. You read the review and approve or ask for changes.
Needs secrets `ANTHROPIC_API_KEY`, `PB_BRAIN_TOKEN` and variable `PB_BRAIN_REPO`.

## Skills
onboard-project · infra-state · tasks · harvest-session · incident-triage · change-review ·
pr-author · pr-review · architecture-review · design-doc · threat-model · observability ·
security-audit · writing (human tone + length budgets for PRs, reviews, docs, messages)

## Safety
- Collectors use read-only calls only. Use `ReadOnlyAccess` + `SecurityAudit` and a read-only kube SA.
- `guard_bash.py` denies irreversible commands (destroy, `apply -auto-approve`, delete ns, `s3 rb`,
  `gh repo delete`) and asks before mutations (apply, delete, scale, helm upgrade, mutating aws, `gh pr create/merge`,
  `pb pr publish`). Rules + 65 test cases in `tests/test_guard.py`.
- `.env`, `*.tfstate`, kubeconfig, AWS credentials are denied for reading. Gitleaks reports are deleted after counting.

## Tests
```bash
python3 tests/test_guard.py && python3 tests/test_cloudtrail.py
pip install "moto[server]" && python3 tests/test_e2e.py     # full flow, no real cloud needed
```

## Later
One copy of this repo per project (isolated entry points, kubeconfig, profiles), `pb init/upgrade`,
read-only cross-project portfolio.
