---
name: change-review
description: Assess the risk of an infrastructure change before it is applied – terraform plan analysis, blast radius via the service catalog, rollout and rollback plan. Use when the user has a terraform plan, wants to apply IaC, upgrade a cluster/addon/database, or asks "is this safe to apply".
---
# Change review

## Steps
1. **Plan as JSON**
   ```bash
   terraform plan -out=/tmp/pb/tfplan && terraform show -json /tmp/pb/tfplan > /tmp/pb/plan.json
   ./pb tfplan /tmp/pb/plan.json --dir <terraform-dir>
   ```
   Verdict: 🔴 critical (stateful destroy/replace) · 🟠 high (IAM, network, replacements) · 🟡 medium · 🟢 low.
2. **Blast radius.** Affected catalog services (from the report or by matching resources to
   `repo.iac` and `depends_on`). Tier, criticality, SLO budget left (`./pb slo`) – don't ship risky
   changes on a service with an exhausted budget.
3. **Explain every critical/high item:** why it changes (`replace_because`), can it be avoided
   (`moved {}`, `create_before_destroy`, `lifecycle.ignore_changes`, split the change)?
4. **Drift in the plan** (`resource_drift`): someone changed it outside Terraform – check CloudTrail
   (`jq '.regions[].clickops' ...`) and resolve before applying.
5. **Rollout plan** (≤ 10 lines): order, window, pre-checks (backups/snapshots for stateful),
   verification (metrics/alerts), rollback steps and trigger.

## Upgrades (EKS, addons, RDS engine)
Check deprecated APIs (`pluto`/`kubent` if installed), addon compatibility matrix, PDBs, node drain
behaviour, provider/module versions; staging first; record findings in the task.

## Output
Verdict line, risky items with fixes, blast radius, rollout/rollback. Apply is the human's call.
