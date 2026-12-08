# Architecture principles – my-platform

Short, testable rules. Every RFC and architecture review checks against them.
Edit to match the project; delete what does not apply.

1. **Everything in code.** Infrastructure via Terraform, workloads via Helm/GitOps. Console changes are incidents.
2. **Read-only by default.** Humans and automation get least privilege; break-glass is audited.
3. **Stateless in Kubernetes, state in managed services.** Databases, queues, caches are managed (RDS, SQS, ElastiCache).
4. **Every tier-1 service has an owner, SLO, alerts on SLO burn, a runbook and tested backups.**
5. **Multi-AZ for tier 1.** Single-AZ only with an ADR.
6. **Encrypt everything.** At rest (KMS) and in transit (TLS); no public data stores.
7. **No long-lived credentials.** IRSA / pod identity, SSO; access keys only with an ADR and rotation.
8. **Change through PRs with checks.** fmt/validate/lint/security scan/plan review before merge.
9. **Cost is a design input.** Each RFC states monthly cost; tags `service`, `owner`, `env` are mandatory.
