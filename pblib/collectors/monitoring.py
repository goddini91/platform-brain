"""Monitoring snapshot: Prometheus rules/alerts/targets, Alertmanager silences, CloudWatch alarms."""
from __future__ import annotations

import json
import urllib.request
from collections import Counter

from ..core import Project, prometheus_for, safe, write_snapshot

KEY_LABELS = ("namespace", "service", "job", "app", "team", "cluster", "severity")


def collect_prometheus(p: Project, E: list) -> dict:
    prom = prometheus_for(p)
    if not prom:
        return {}
    groups = safe(E, "prometheus rules", prom.rules, [])
    alert_rules, record_rules = [], 0
    for g in groups:
        for r in g.get("rules", []):
            if r.get("type") == "alerting":
                alert_rules.append({"name": r.get("name"), "group": g.get("name"),
                                    "severity": (r.get("labels") or {}).get("severity"),
                                    "state": r.get("state"), "health": r.get("health")})
            else:
                record_rules += 1
    firing = []
    for a in safe(E, "prometheus alerts", prom.alerts, []):
        if a.get("state") != "firing":
            continue
        lb = a.get("labels", {})
        firing.append({"name": lb.get("alertname"), "since": a.get("activeAt", "")[:19],
                       "labels": {k: lb[k] for k in KEY_LABELS if k in lb},
                       "summary": ((a.get("annotations") or {}).get("summary") or "")[:160]})
    targets = safe(E, "prometheus targets", prom.targets, [])
    down = [{"job": t.get("labels", {}).get("job"), "instance": t.get("labels", {}).get("instance"),
             "error": (t.get("lastError") or "")[:120]} for t in targets if t.get("health") != "up"]
    return {"url": prom.url, "alert_rules": alert_rules, "alert_rules_total": len(alert_rules),
            "recording_rules": record_rules,
            "broken_rules": [r["name"] for r in alert_rules if r.get("health") not in (None, "ok")],
            "firing_alerts": firing, "targets_total": len(targets), "targets_down": down[:50],
            "targets_down_by_job": dict(Counter(d["job"] for d in down))}


def collect_alertmanager(url: str, E: list) -> dict:
    def _get():
        with urllib.request.urlopen(f"{url.rstrip('/')}/api/v2/silences", timeout=20) as r:
            return json.loads(r.read().decode())
    sil = safe(E, "alertmanager silences", _get, [])
    active = [s for s in sil if (s.get("status") or {}).get("state") == "active"]
    return {"active_silences": len(active),
            "silences": [{"by": s.get("createdBy"), "until": s.get("endsAt", "")[:19], "comment": (s.get("comment") or "")[:100],
                          "matchers": [f"{m['name']}={m['value']}" for m in s.get("matchers", [])][:4]} for s in active[:20]]}


def collect_cloudwatch(p: Project, E: list) -> list[dict]:
    try:
        import boto3
    except ImportError:
        return []
    out = []
    for acct in p.cfg("aws", "accounts", default=[]) or []:
        sess = boto3.Session(profile_name=acct["profile"]) if acct.get("profile") else boto3.Session()
        for region in acct.get("regions") or [sess.region_name or "eu-central-1"]:
            cw = sess.client("cloudwatch", region_name=region)

            def _alarms(c=cw):
                res = []
                for page in c.get_paginator("describe_alarms").paginate():
                    res += page.get("MetricAlarms", []) + page.get("CompositeAlarms", [])
                return res
            alarms = safe(E, f"cloudwatch {acct.get('name')}/{region}", _alarms, [])
            out.append({"account": acct.get("name"), "region": region, "total": len(alarms),
                        "in_alarm": [{"name": a["AlarmName"], "since": str(a.get("StateUpdatedTimestamp", ""))[:19],
                                      "reason": (a.get("StateReason") or "")[:140]}
                                     for a in alarms if a.get("StateValue") == "ALARM"][:30],
                        "insufficient_data": sum(1 for a in alarms if a.get("StateValue") == "INSUFFICIENT_DATA"),
                        "no_actions": sum(1 for a in alarms if not a.get("AlarmActions"))})
    return out


def summarize(s: dict) -> list[str]:
    lines = ["monitoring:"]
    pr = s.get("prometheus") or {}
    if pr:
        lines.append(f"  prometheus: {pr['alert_rules_total']} alert rules, {len(pr['firing_alerts'])} firing, "
                     f"targets down {len(pr['targets_down'])}/{pr['targets_total']}")
        for a in pr["firing_alerts"][:6]:
            lines.append(f"  ! {a['name']} {a['labels']} since {a['since']}")
    else:
        lines.append("  prometheus: not configured")
    if s.get("alertmanager"):
        lines.append(f"  alertmanager: {s['alertmanager']['active_silences']} active silences")
    for cw in s.get("cloudwatch", []):
        lines.append(f"  cloudwatch {cw['account']}/{cw['region']}: {cw['total']} alarms, {len(cw['in_alarm'])} in ALARM, "
                     f"{cw['no_actions']} without actions")
    if s["errors"]:
        lines.append(f"  collector errors: {len(s['errors'])} – {s['errors'][0][:140]}")
    return lines


def run(p: Project, args) -> list[str]:
    E: list[str] = []
    snap = {"kind": "monitoring", "prometheus": collect_prometheus(p, E), "errors": E}
    am = p.cfg("monitoring", "alertmanager", "url") if isinstance(p.cfg("monitoring", "alertmanager"), dict) else None
    if am:
        snap["alertmanager"] = collect_alertmanager(am, E)
    if p.cfg("monitoring", "cloudwatch_alarms", default=True) and p.cfg("aws", "accounts"):
        snap["cloudwatch"] = collect_cloudwatch(p, E)
    snap["firing_alerts"] = (snap["prometheus"] or {}).get("firing_alerts", []) + \
        [{"name": a["name"], "source": f"cloudwatch:{c['account']}", "since": a["since"]}
         for c in snap.get("cloudwatch", []) for a in c["in_alarm"]]
    path = write_snapshot(p, "monitoring", p.name, snap)
    return summarize(snap) + [f"  saved {path.name}"]
