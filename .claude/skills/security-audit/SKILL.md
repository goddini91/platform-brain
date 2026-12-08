---
name: security-audit
description: Run and triage security posture – AWS security signals, Security Hub, GuardDuty, CloudTrail sensitive actions and ClickOps, IaC/container/secret scans of repos – into a ranked list of real issues and tasks. Use for periodic audits, compliance prep, after incidents, or when asked "how secure are we", "check security".
---
# Security audit

## Collect
```bash
./pb snapshot --only aws,cloudtrail,security    # signals, Security Hub, GuardDuty, trivy/checkov/gitleaks
```
Drill down with jq (see infra-state): `.security_signals`, `.aws[].securityhub.top`,
`.repos[].scanners`, `.regions[].sensitive`, `.regions[].access_denied`.

## Triage – make it real, not a scanner dump
1. **Deduplicate** the same issue across tools (trivy + checkov + Security Hub often report one problem 3×).
2. **Context check** before calling it a finding: is the SG behind an internal LB? Is the public bucket a
   static site with CloudFront OAC? Is there an ADR accepting it? Unverified → "needs check".
3. **Rank:** exposure (internet-facing / internal) × data class of affected services (catalog) × exploitability.
   Order: leaked secrets → public data stores → IAM wildcards/old keys/root without MFA → open admin ports →
   unencrypted sensitive data → logging gaps (CloudTrail, EKS audit, GuardDuty off) → hygiene.
4. **Secrets found by gitleaks:** treat as compromised – rotation first, history rewrite second. Never
   print the secret; refer to rule/file/line.

## Output
`knowledge/security/audits/YYYY-MM-DD.md` (≤ 1 page): summary (3 lines), table
`| # | issue | evidence | affected | risk | fix |` (max 15), accepted risks with ADR links.
Tasks for the top items (`./pb task new ... --area security --priority high|critical`).
Fixes go through PRs (pr-author) – no direct changes to live infra.
