# Review checklist (scan, don't recite)

## Security
- Secrets/tokens/keys in code, values files, CI vars printed to logs
- IAM: `*` actions/resources, `iam:PassRole` broad, new users/access keys, trust policies open to `*` or other accounts
- Network: 0.0.0.0/0 ingress (except 80/443 on public LB), public subnets for data, public S3/RDS/OpenSearch, missing WAF on new public endpoints
- Encryption: storage_encrypted/kms disabled, TLS off, http listeners without redirect
- K8s: privileged, hostNetwork/hostPath, runAsRoot, no securityContext, wide RBAC (cluster-admin, `*` verbs), secrets in env from plain ConfigMaps
- Supply chain: images from unknown registries, `latest` tags, unpinned actions (`@main`), curl | sh
- App: injection (SQL, shell, template), authz checks removed, logging of PII/tokens

## Architecture (against principles.md)
- Change done outside IaC/GitOps, or manual steps in the description
- New stateful component in the cluster instead of a managed service
- Tier-1 path without multi-AZ / redundancy; new single point of failure
- Missing tags (service, owner, env); naming inconsistent with conventions
- Contradicts an ADR, or a significant decision without one → 💬 and suggest an ADR

## Reliability & ops
- Deploy safety: readiness/liveness probes, resources requests/limits, PDB, replicas ≥ 2 for tier 1
- DB migrations backward compatible (expand → migrate → contract); long locks on big tables
- Terraform: replacements of stateful resources, `prevent_destroy` removed, `moved {}` missing on renames
- Rollback path exists and is stated; feature flags for risky behaviour
- Observability: new service/endpoint has metrics, alerts, dashboard; SLO of affected services considered

## Correctness & tests
- Logic matches the task; edge cases (empty, null, timeouts, retries, idempotency)
- Tests added/updated for new behaviour; failing or skipped tests
- Config defaults safe for prod
