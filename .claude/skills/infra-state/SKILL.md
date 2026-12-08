---
name: infra-state
description: Current facts about the platform – AWS (EKS, nodegroups, RDS, network, cost), Kubernetes (workloads, unhealthy pods, ingress, helm), CloudTrail activity, monitoring, security findings – plus refreshing snapshots and drift. Use before answering what is running now, planning upgrades, or when asked what changed.
---
# Infra state

Facts come from read-only collectors into `state/`. Never edit `state/` by hand.

## 1. Read before querying
`state/SUMMARY.md` (in context at session start): "Needs attention", facts per domain, drift.
If it answers and is fresh (< 24h), use it and say how old it is.

## 2. Refresh
```bash
./pb snapshot                         # everything, then SUMMARY.md
./pb snapshot --only k8s,monitoring   # subset
./pb collect aws --account prod       # one collector
./pb collect cloudtrail --days 3
./pb summary                          # rebuild from existing snapshots
```

## 3. Drill down with jq (never cat a snapshot)
```bash
last() { ls -t state/snapshots/$1-*.json | head -1; }
jq '.unhealthy_pods[] | select(.ns=="payments")' "$(last k8s)"
jq '.workloads[] | select(.no_limits) | "\(.ns)/\(.name)"' "$(last k8s)"
jq '.ingresses[] | {hosts, backends}' "$(last k8s)"
jq '.regions[].eks[] | {name, version, ngs: [.nodegroups[] | {name, version, scaling}]}' "$(last aws)"
jq '.global.cost_30d_by_service' "$(last aws)"
jq '.regions[].clickops[] | "\(.time) \(.who) \(.event) \(.resources)"' "$(last cloudtrail)"
jq '.regions[].writers[] | "\(.principal) [\(.kind)] \(.events)"' "$(last cloudtrail)"
jq '.prometheus.firing_alerts' "$(last monitoring)"
jq '.aws[].securityhub.top' "$(last security)"
```
For details not in snapshots: targeted live reads (`kubectl get ... -o json | jq`, `aws ... --query`).
Large output → `/tmp/pb/`, read only the relevant part.

## 4. Interpreting
- Drift = change between the last two snapshots of a series. Unplanned drift (no task/PR) → flag it.
- ClickOps (console/root writes in CloudTrail) on resources that are in IaC → drift risk; not in IaC → coverage gap.
- Security signals are heuristics; verify context before calling it an issue.
- Collector `errors` usually mean missing IAM/RBAC – say which permission.

Schema: `references/snapshot-schema.md`.
