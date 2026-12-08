# PRs, reviews, commits

## PR description (≤ 15 lines)
```
**What:** <one sentence – the change>
**Why:** T-042 – <task goal in a few words> (link ticket if any)

**Changes**
- <the 2–4 things a reviewer must know, not a file list>

**Risk:** low | medium | high – <blast radius: which services/envs>
**Rollout / rollback:** <how it ships; how to undo in one line>
**Verified:** <checks, plan, tests, manual steps – facts only>
```
- No "This PR…" opener, no restating the title.
- Omit a line rather than writing "N/A".
- If the change is trivial (typo, bump), two lines are fine.

Good:
```
**What:** Move payments-api to the m7i nodegroup and raise memory limit to 1Gi.
**Why:** T-057 – stop OOMKills during settlement (12 restarts/night).

**Changes**
- nodeSelector → ng-m7i; requests 512Mi→768Mi, limit 768Mi→1Gi
- PDB minAvailable 2 so the move is rolling

**Risk:** medium – payments-api only; settlement window 00:00–00:30 UTC
**Rollout / rollback:** ArgoCD sync after 01:00 UTC; revert PR to roll back
**Verified:** helm lint, kubeconform, staging soak 24h with 0 OOMKills
```

## Review (whole comment ≤ 25 lines + collapsed nits)
```
**pb review** · ✅ looks good | 🔧 changes suggested | 💬 needs discussion · risk: low|medium|high
**Task fit:** T-042 – <full | partial: missing X | unclear: no task linked>

**Blockers**
1. `path/file.tf:42` – <problem>. <why it matters, one clause>. Fix: <concrete change>.

**Should fix**
- `path:line` – <problem> → <fix>

**Checks:** 11 passed · 1 failed (tflint `modules/vpc`) · plan: 2 high-risk changes

<details><summary>Nits (3)</summary>

- `path:line` – <nit>
</details>
```
- Every finding has a location and a fix. No location → it's an opinion; drop it or ask a question.
- Praise only if specific and useful ("good call adding the PDB"). One line max.
- Empty sections are omitted, not written as "None".
- Questions are fine when intent is unclear: "Is the 0.0.0.0/0 on 8443 intentional? If yes, an ADR."

## Commit messages
```
Fix OOMKills in payments-api during settlement

Memory limit was 768Mi; settlement batch peaks at ~900Mi. Raise to 1Gi
and spread across 3 nodes with a PDB. Refs T-057.
```
- Subject: imperative, ≤ 72 chars, says what changes, not "update files".
- Body: the why and anything surprising. Task id at the end.
