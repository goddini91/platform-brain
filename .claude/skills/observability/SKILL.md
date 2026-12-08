---
name: observability
description: Define and check SLOs, SLAs, error budgets, burn-rate alerts and business KPIs; design alerting and dashboards for services. Use when the user asks about SLO/SLA/SLI, error budget, alert design or noise, business metrics, "are we meeting our targets", or a tier-1 service lacks SLOs.
---
# Observability: SLO / SLA / KPIs / alerts

## Check status
```bash
./pb slo        # attainment, budget left, burn rates, status per SLO (exit 1 on breach/SLA risk)
./pb metrics    # business KPIs vs thresholds and week-over-week
./pb collect monitoring   # firing alerts, broken rules, targets down, CloudWatch alarms, silences
```
Status meaning: `sla-risk` (below contractual SLA) > `breached` (below SLO) > `burning` (burn-rate
threshold exceeded) > `at-risk` (< 25% budget left) > `ok`.

## Define an SLO (per tier-1/2 service)
1. Pick SLIs users feel: availability (non-5xx ratio), latency (share under threshold), freshness/
   correctness for pipelines. Find the metrics first: `curl -s $PROM/api/v1/label/__name__/values | jq` or
   ask the user for metric names; verify the query returns a single number.
2. Objective from history: current 30d attainment, minus a little headroom; never 100%. SLA (if any)
   must be looser than the SLO.
3. Write `knowledge/slo/<service>.yaml` from `_TEMPLATE.yaml`; set `observability.slo` in the service yaml.
4. Run `./pb slo` to validate. `no-data` = wrong query/labels.

## Alerting
- Page on SLO burn rate (multi-window: 1h/14.4 and 6h/6 for 30d SLOs), ticket on slow burn (3d/1).
- Cause-based alerts (pod restarts, disk) are tickets/dashboards, not pages – unless they have no SLO.
- Every page links a runbook. Alert with no action → delete or downgrade.
- Generate PrometheusRule YAML for burn-rate alerts into the service/gitops repo via a PR (pr-author).

## Business KPIs
Add to `knowledge/metrics/business.yaml`: query, unit, compare window, thresholds, owning services.
Agree thresholds with the business owner; KPI drop + SLO ok → look at product/marketing changes, not infra.

## Review alert noise (monthly)
From monitoring snapshots: alerts firing most, long-lived firing, silenced > 7 days, rules never firing,
targets down. Propose deletions/tuning as tasks.
