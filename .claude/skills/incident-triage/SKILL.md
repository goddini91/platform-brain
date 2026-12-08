---
name: incident-triage
description: Triage a live incident or alert – evidence capture, impact, likely causes, safe mitigation proposal, status updates, and afterwards a short postmortem with follow-up tasks. Use when something is down or degraded, an alert fires, users report errors, or the user says "incident", "інцидент", "prod is broken".
---
# Incident triage

Read-only investigation; every mitigation is proposed to the human (the guard asks anyway).
Mitigate first, root-cause second.

## 1. Scope (2 minutes)
- Which service? Map the symptom to the catalog (`knowledge/services/`); unknown → check alerts
  (`./pb collect monitoring`) and SUMMARY "Needs attention".
- Impact: SLO status (`./pb slo`), business KPIs (`./pb metrics`), affected entry points.
- Severity: tier-1 + user impact → SEV1/2. Tell the user in one line.

## 2. Evidence
```bash
./pb triage <service>     # pods, terminations, events, rollout age, helm history, alerts, SLO, dependencies → report
```
Then targeted reads as the hypotheses suggest: `kubectl logs --previous`, `kubectl describe`,
`kubectl top`, ingress/LB checks, recent CloudTrail changes (`./pb collect cloudtrail --days 1`),
recent PRs/merges in the service repo (`gh pr list --state merged --limit 5`).
Follow dependencies from the catalog before concluding the service itself is broken.

## 3. Mitigate (propose, don't execute)
Order of preference: roll back the last change → scale/restart → feature flag off → failover.
For each proposal: exact command, expected effect, how to verify, how to undo, risk.

## 4. Communicate
Status updates using `writing/references/messages.md` (incident template): time, impact, action, next update.
Draft them; the user sends.

## 5. After
- Postmortem ≤ 1 page in `knowledge/incidents/YYYY-MM-DD-<service>.md`: timeline, impact (numbers),
  root cause, what went well/badly, action items as tasks (`./pb task new ... --area incident`).
- Runbook: create/update for this symptom; add a History line.
- Missing alert or SLO that would have caught it earlier → task.
