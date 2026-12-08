# Threat model – my-platform

- **Last reviewed:** YYYY-MM-DD · **Scope:** (system / service)
- Produced with the `threat-model` skill from `architecture/containers.md`.

## Trust boundaries
- Internet → edge (CDN/WAF/ALB)
- Edge → cluster
- Cluster → data stores
- CI/CD → cloud accounts
- Third parties

## Sensitive data flows
| Flow | Data class | Encrypted in transit | AuthN/AuthZ |
|---|---|---|---|

## Findings (STRIDE)
| ID | Component / flow | Category | Threat | Existing control | Risk | Mitigation (task) |
|---|---|---|---|---|---|---|
