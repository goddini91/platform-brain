"""Build projects/<p>/state/SUMMARY.md: attention list first, then facts per domain, then drift.

Loaded at session start, so it is capped (~100 lines). Details stay in snapshots (query with jq).
"""
from __future__ import annotations

from collections import Counter

from .core import Project, read_json, snapshot_series, utc_now

MAX_LINES = 110


def _pairs(p: Project, kind: str):
    for key, files in sorted(snapshot_series(p).items()):
        if key.split("-", 1)[0] == kind:
            yield read_json(files[-1]), (read_json(files[-2]) if len(files) > 1 else None)


def aws_drift(prev: dict, cur: dict) -> list[str]:
    d = []
    em = lambda s: {(r["region"], c["name"]): c for r in s["regions"] for c in r.get("eks", [])}  # noqa: E731
    pm, cm = em(prev), em(cur)
    d += [f"EKS cluster added: {k[1]}" for k in cm.keys() - pm.keys()]
    d += [f"EKS cluster removed: {k[1]}" for k in pm.keys() - cm.keys()]
    for k in cm.keys() & pm.keys():
        a, b = pm[k], cm[k]
        if a.get("version") != b.get("version"):
            d.append(f"EKS {k[1]} version {a.get('version')} → {b.get('version')}")
        an, bn = {n["name"]: n for n in a["nodegroups"]}, {n["name"]: n for n in b["nodegroups"]}
        d += [f"EKS {k[1]} nodegroup added: {n}" for n in bn.keys() - an.keys()]
        d += [f"EKS {k[1]} nodegroup removed: {n}" for n in an.keys() - bn.keys()]
        for n in an.keys() & bn.keys():
            for f in ("version", "scaling", "instance_types"):
                if an[n].get(f) != bn[n].get(f):
                    d.append(f"EKS {k[1]}/{n} {f}: {an[n].get(f)} → {bn[n].get(f)}")
        for ad in set(a.get("addons", {})) | set(b.get("addons", {})):
            if a.get("addons", {}).get(ad) != b.get("addons", {}).get(ad):
                d.append(f"EKS {k[1]} addon {ad}: {a['addons'].get(ad)} → {b['addons'].get(ad)}")
    rm = lambda s: {x["id"]: x for r in s["regions"] for x in r.get("rds", [])}  # noqa: E731
    pr, cr = rm(prev), rm(cur)
    d += [f"RDS added: {k}" for k in cr.keys() - pr.keys()] + [f"RDS removed: {k}" for k in pr.keys() - cr.keys()]
    for k in cr.keys() & pr.keys():
        for f in ("engine", "class", "public", "multi_az"):
            if pr[k].get(f) != cr[k].get(f):
                d.append(f"RDS {k} {f}: {pr[k].get(f)} → {cr[k].get(f)}")
    pb_, cb = set(prev.get("global", {}).get("s3_buckets", [])), set(cur.get("global", {}).get("s3_buckets", []))
    d += [f"S3 bucket added: {b}" for b in sorted(cb - pb_)][:5] + [f"S3 bucket removed: {b}" for b in sorted(pb_ - cb)][:5]
    d += [f"NEW security signal: {s}" for s in sorted(set(cur.get("security_signals", [])) - set(prev.get("security_signals", [])))]
    pc, cc = prev.get("global", {}).get("cost_30d_total"), cur.get("global", {}).get("cost_30d_total")
    if pc and cc and abs(cc - pc) / pc > 0.15:
        d.append(f"30d cost changed {pc} → {cc} ({(cc - pc) / pc * 100:+.0f}%)")
    return d


def k8s_drift(prev: dict, cur: dict) -> list[str]:
    d = []
    if prev.get("server_version") != cur.get("server_version"):
        d.append(f"server {prev.get('server_version')} → {cur.get('server_version')}")
    if len(prev["nodes"]) != len(cur["nodes"]):
        d.append(f"nodes {len(prev['nodes'])} → {len(cur['nodes'])}")
    pk, ck = Counter(n["kubelet"] for n in prev["nodes"]), Counter(n["kubelet"] for n in cur["nodes"])
    if pk != ck:
        d.append(f"kubelet {dict(pk)} → {dict(ck)}")
    d += [f"namespace added: {n}" for n in sorted(set(cur["namespaces"]) - set(prev["namespaces"]))]
    d += [f"namespace removed: {n}" for n in sorted(set(prev["namespaces"]) - set(cur["namespaces"]))]
    ph = {(h["ns"], h["name"]): h for h in prev.get("helm_releases", [])}
    ch = {(h["ns"], h["name"]): h for h in cur.get("helm_releases", [])}
    d += [f"helm {k[0]}/{k[1]}: {ph[k].get('chart')} → {ch[k].get('chart')}" for k in ch.keys() & ph.keys()
          if ph[k].get("chart") != ch[k].get("chart")]
    d += [f"helm added: {k[0]}/{k[1]}" for k in ch.keys() - ph.keys()]
    d += [f"helm removed: {k[0]}/{k[1]}" for k in ph.keys() - ch.keys()]
    wl = lambda s: {(u["ns"], u["pod"].rsplit("-", 2)[0]) for u in s["unhealthy_pods"]}  # noqa: E731
    new_bad, recovered = sorted(wl(cur) - wl(prev)), sorted(wl(prev) - wl(cur))
    if new_bad:
        d.append("newly unhealthy: " + ", ".join(f"{a}/{b}" for a, b in new_bad[:8]))
    if recovered:
        d.append("recovered: " + ", ".join(f"{a}/{b}" for a, b in recovered[:8]))
    return d


def build(p: Project, keep: int = 30) -> tuple[str, int]:
    attention, body, drift = [], [], []

    for cur, _prev in _pairs(p, "monitoring"):
        fa = cur.get("firing_alerts", [])
        attention += [f"ALERT {a['name']} {a.get('labels', a.get('source', ''))} since {a.get('since', '?')}" for a in fa[:8]]
        pr = cur.get("prometheus") or {}
        body.append("## Monitoring")
        if pr:
            body.append(f"- Prometheus: {pr['alert_rules_total']} alert rules, {len(pr['firing_alerts'])} firing, "
                        f"targets down {len(pr['targets_down'])}/{pr['targets_total']} {pr.get('targets_down_by_job') or ''}")
            if pr.get("broken_rules"):
                body.append(f"- Broken alert rules: {', '.join(pr['broken_rules'][:5])}")
        if cur.get("alertmanager"):
            body.append(f"- Active silences: {cur['alertmanager']['active_silences']}")
        for cw in cur.get("cloudwatch", []):
            body.append(f"- CloudWatch {cw['account']}/{cw['region']}: {cw['total']} alarms, {len(cw['in_alarm'])} in ALARM, "
                        f"{cw['no_actions']} without actions")
        body.append("")

    for cur, _ in _pairs(p, "slo"):
        bad = [r for r in cur.get("slos", []) if r.get("status") not in ("ok",)]
        attention += [f"SLO {r['service']}/{r['name']} {r['status'].upper()}"
                      + (f" ({r.get('attainment')}% vs {r['objective']}%, budget {r.get('budget_remaining_pct')}%)"
                         if r.get("attainment") is not None else "") for r in bad if r["status"] != "no-data"][:6]
        body.append(f"## SLO ({cur['collected_at'][:16]})")
        body += [f"- {r['service']}/{r['name']}: {r.get('attainment', 'n/a')}% / {r['objective']}%"
                 f"{' (SLA ' + str(r['sla']) + '%)' if r.get('sla') else ''}, budget left {r.get('budget_remaining_pct', 'n/a')}%, "
                 f"{r['status']}" for r in cur.get("slos", [])[:12]]
        body.append("")
    for cur, _ in _pairs(p, "business"):
        body.append("## Business KPIs")
        for m in cur.get("metrics", [])[:10]:
            ch = f" ({m['change_pct']:+}% vs -{m['compare']})" if m.get("change_pct") is not None else ""
            body.append(f"- {m['name']}: {m['value']}{m.get('unit', '')}{ch} – {m['status']}")
            if m["status"] == "alert":
                attention.append(f"KPI {m['name']}: {'; '.join(m['problems'])}")
        body.append("")

    sec_lines = []
    for cur, prev in _pairs(p, "aws"):
        sec_lines += [f"- [{cur['account_name']}] {s}" for s in cur.get("security_signals", [])]
        body.append(f"## AWS {cur['account_name']} ({cur['account']}, {cur['collected_at'][:16]})")
        for r in cur["regions"]:
            body.append(f"- **{r['region']}**: EC2 {r['ec2']['by_state']}, RDS {len(r['rds'])}, Lambda {r['lambda']['count']}, "
                        f"SQS {len(r['sqs'])}, DynamoDB {len(r['dynamodb'])}, LBs {len(r['load_balancers'])}, "
                        f"VPCs {len(r['network']['vpcs'])}, TGW {r['network']['transit_gateways']}")
            for c in r.get("eks", []):
                ngs = ", ".join(f"{n['name']}({n.get('version')},{n.get('scaling')})" for n in c["nodegroups"])
                body.append(f"  - EKS `{c['name']}` v{c['version']}; nodegroups {ngs or '–'}")
        g = cur.get("global", {})
        if g.get("cost_30d_total") is not None:
            top = ", ".join(f"{k.replace('Amazon ', '').replace('AWS ', '')} ${v}" for k, v in list(g["cost_30d_by_service"].items())[:5])
            body.append(f"- Cost 30d: ${g['cost_30d_total']} (top: {top})")
        if cur.get("hygiene_signals"):
            body.append(f"- Hygiene: " + "; ".join(cur["hygiene_signals"][:4]))
        if cur.get("errors"):
            body.append(f"- Collector errors: {len(cur['errors'])} (permissions?) e.g. {cur['errors'][0][:100]}")
        body.append("")
        if prev:
            drift += [f"[aws {cur['account_name']}] {x}" for x in aws_drift(prev, cur)]

    for cur, _ in _pairs(p, "security"):
        t = cur.get("totals", {})
        if t.get("critical") or t.get("high"):
            attention.append(f"SECURITY critical={t.get('critical', 0)} high={t.get('high', 0)} (security snapshot)")
        for a in cur.get("aws", []):
            h, gd = a.get("securityhub") or {}, a.get("guardduty") or {}
            sec_lines.append(f"- [{a['account']}/{a['region']}] SecurityHub {h.get('by_severity', 'n/a')}; "
                             f"GuardDuty {'DISABLED' if gd.get('enabled') is False else str(gd.get('high', 'n/a')) + ' high'}")
        for r in cur.get("repos", []):
            sc = r["scanners"]
            bits = []
            if sc.get("trivy"):
                bits.append(f"trivy {sc['trivy']['by_severity']}")
            if sc.get("checkov"):
                bits.append(f"checkov failed {sc['checkov']['failed']}")
            if sc.get("gitleaks"):
                bits.append(f"gitleaks {sc['gitleaks']['findings']}")
            if bits:
                sec_lines.append(f"- repo {r['name']}: " + ", ".join(bits))
    if sec_lines:
        body += ["## Security", *sec_lines[:15], ""]
        if len(sec_lines) > 15:
            body.insert(-1, f"- … {len(sec_lines) - 15} more")

    for cur, prev in _pairs(p, "k8s"):
        nodes = cur["nodes"]
        ready = sum(n["ready"] for n in nodes)
        if cur["unhealthy_pods"]:
            attention.append(f"K8S {cur['cluster']}: {len(cur['unhealthy_pods'])} unhealthy pods, "
                             f"{len(cur['degraded_workloads'])} degraded workloads")
        body += [f"## K8s {cur['cluster']} {cur['server_version']} ({cur['collected_at'][:16]})",
                 f"- Nodes {ready}/{len(nodes)} ready; kubelet {dict(Counter(n['kubelet'] for n in nodes))}; "
                 f"groups {dict(Counter(n.get('nodegroup') or '?' for n in nodes))}",
                 f"- Pods {cur['pods_total']} in {len(cur['namespaces'])} ns; workloads {len(cur.get('workloads', []))}; "
                 f"ingresses {len(cur.get('ingresses', []))}; pending PVCs {len(cur['pending_pvcs'])}"]
        pressure = [f"{n['name']}({','.join(n['pressure'])})" for n in nodes if n["pressure"]]
        if pressure:
            body.append(f"- Node pressure: {', '.join(pressure[:5])}")
        body += [f"  - ! `{u['ns']}/{u['pod']}` {u['phase']} {','.join(u['reasons'])} restarts={u['restarts']}"
                 for u in cur["unhealthy_pods"][:5]]
        body += [f"  - degraded {w['kind']} `{w['ns']}/{w['name']}` {w['ready']}" for w in cur["degraded_workloads"][:4]]
        nolim = sum(1 for w in cur.get("workloads", []) if w.get("no_limits"))
        if nolim:
            body.append(f"- Workloads without resource limits: {nolim}")
        bad_helm = [h for h in cur.get("helm_releases", []) if h.get("status") not in ("deployed", None)]
        if bad_helm:
            body.append("- Helm not deployed: " + ", ".join(f"{h['ns']}/{h['name']}={h['status']}" for h in bad_helm[:5]))
        body.append("")
        if prev:
            drift += [f"[k8s {cur['cluster']}] {x}" for x in k8s_drift(prev, cur)]

    for cur, _ in _pairs(p, "cloudtrail"):
        body.append(f"## Activity – CloudTrail {cur['account_name']}")
        for r in cur["regions"]:
            writers = ", ".join(f"{w['principal']}[{w['kind']}]={w['events']}" for w in r["writers"][:4])
            body.append(f"- {r['region']} last {r['days']}d: writes {r['by_kind']}; top writers {writers or '–'}")
            if r["clickops"]:
                attention.append(f"CLICKOPS {len(r['clickops'])} console/root changes in {cur['account_name']}/{r['region']}")
            if r["sensitive"]:
                body.append(f"- Sensitive actions: {len(r['sensitive'])}, e.g. " +
                            "; ".join(f"{s['who']} {s['event']}" for s in r["sensitive"][:3]))
            if r["access_denied"]:
                body.append(f"- AccessDenied by principal: {dict(list(r['access_denied'].items())[:4])}")
        body.append("")

    for cur, _ in _pairs(p, "repos"):
        body.append(f"## Repos ({len(cur['repos'])})")
        for r in cur["repos"][:12]:
            pr = r.get("prs") or {}
            tf = sum(1 for t in r["scan"]["terraform"] if t["root"])
            body.append(f"- {r['name']}: tf-roots {tf}, charts {len(r['scan']['helm_charts'])}, ci {len(r['scan']['ci'])}, "
                        f"tests {r['scan']['tests'] or '–'}" +
                        (f", PRs {pr['open']} open / {pr['stale_7d']} stale / {pr['failing']} failing" if pr else ""))
        if cur.get("missing"):
            body.append(f"- Not cloned: {', '.join(cur['missing'])}")
        body.append("")

    now = utc_now().strftime("%Y-%m-%d %H:%M UTC")
    out = [f"# {p.name} – state summary (generated {now})",
           "_`pb summary` from state/snapshots. Do not edit. Query details with jq on the snapshots._", ""]
    out += ["## Needs attention"] + ([f"- {a}" for a in attention[:15]] or ["- nothing flagged"]) + [""]
    out += body
    out += ["## Drift since previous snapshot"] + ([f"- {x}" for x in drift[:20]] or
                                                   ["- none detected (or fewer than two snapshots per series)"])
    if len(out) > MAX_LINES:
        out = out[:MAX_LINES - 1] + [f"_… truncated ({len(out) - MAX_LINES + 1} lines). See snapshots._"]
    (p.state / "SUMMARY.md").write_text("\n".join(out) + "\n", encoding="utf-8")

    if keep:
        for files in snapshot_series(p).values():
            for old in files[:-keep]:
                old.unlink()
    return str(p.state / "SUMMARY.md"), len(attention)


def register(sub):
    s = sub.add_parser("summary", help="rebuild state/SUMMARY.md")
    s.add_argument("--keep", type=int, default=30, help="snapshots kept per series (0 = all)")
    s.set_defaults(func=main)


def main(a, p: Project) -> int:
    path, n = build(p, a.keep)
    print(f"wrote {path} ({n} attention items)")
    return 0
