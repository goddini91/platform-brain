# Checklist (AWS Well-Architected + failure modes) – note gaps only

## Operational excellence
IaC for everything · GitOps deploys · runbooks for tier-1 alerts · post-incident reviews with actions ·
dashboards per service · change process with checks (pb check, plan review)

## Security
Least-privilege IAM, no long-lived keys (IRSA/pod identity, SSO) · encryption at rest/in transit ·
private data stores · WAF/Shield on public entry · secrets in a manager, rotated · logging: CloudTrail
all regions, EKS audit logs, VPC flow logs · GuardDuty/Security Hub on · image scanning · K8s RBAC/PSA/NetworkPolicies

## Reliability
Multi-AZ for tier 1 (nodes, DBs, LBs) · PDBs + ≥2 replicas · probes · autoscaling with sane limits ·
backups tested (restore drill date) · RTO/RPO defined and met · dependency timeouts/retries/circuit breakers ·
quotas monitored · DR plan for region loss (if required)

## Performance efficiency
Right-sized instances (Graviton where possible) · autoscaling signals match load · caching ·
DB indexes/connection pooling · load tested for peak

## Cost optimization
Tags service/owner/env · unused resources (unattached EBS, idle LBs, old snapshots) · Savings Plans/RIs ·
Spot for stateless · data transfer (NAT, cross-AZ) · storage lifecycle policies

## Sustainability
Utilisation targets · Graviton · scale to zero for non-prod · data retention limits

## Failure modes (critical path, per component)
| Failure | Ask |
|---|---|
| One AZ down | Still serving? Capacity left in other AZs? DB failover time? |
| Node/pod loss | PDB, replicas, anti-affinity? |
| Dependency down (DB, cache, queue, external API) | Timeouts, retries, degraded mode, alert? |
| Bad deploy | Canary/rolling, automatic rollback, how fast to revert? |
| Config/secret error | Validated in CI? Detected how fast? |
| DNS / certificate expiry | Who renews, alert before expiry? |
| Quota / limit hit | IPs in subnets, EKS pods per node, API rate limits, service quotas |
| Credential leak | Rotation path, blast radius of that credential |
| Region loss | Required? Backups cross-region? Runbook? |
| Cost runaway | Budgets/alerts, autoscaling max |
