"""Incident triage for one catalog service: evidence first, hypotheses second. Read-only.

  pb triage <service> [--tail 40]

Collects: catalog entry, workload + pods + last terminations, warning events, recent
rollouts/helm history, firing alerts for the service/namespace, SLO burn, dependency
health. Writes /tmp/pb/triage-<service>-<stamp>.md and prints the executive summary.
"""
from __future__ import annotations

import json
import re

from .core import Project, latest, load_yaml, prometheus_for, run, run_json, safe, tmp_path, utc_now, utc_stamp, which
from .servicemap import load_services
from .slo import evaluate_file


def kube_ctx(p: Project, cluster: str | None) -> tuple[str | None, list[str]]:
    for c in p.cfg("kubernetes", "contexts", default=[]) or []:
        if cluster in (c.get("name"), c.get("context")):
            ctx = c.get("context") or c.get("name")
            break
    else:
        ctx = cluster
    base = ["kubectl"] + (["--kubeconfig", str(p.dir / kc)] if (kc := p.cfg("kubernetes", "kubeconfig")) else [])
    return ctx, base + (["--context", ctx] if ctx else [])


def k8s_evidence(p: Project, svc: dict, tail: int, E: list) -> dict:
    rt = svc.get("runtime") or {}
    ctx, k = kube_ctx(p, rt.get("cluster"))
    ns, workload = rt.get("namespace"), rt.get("workload")
    if not (ns and workload and which("kubectl")):
        return {}
    obj = safe(E, "workload", lambda: run_json(k + ["-n", ns, "get", workload, "-o", "json"]), {})
    sel = (obj.get("spec", {}).get("selector") or {}).get("matchLabels") or {}
    selector = ",".join(f"{a}={b}" for a, b in sel.items())
    pods = safe(E, "pods", lambda: run_json(k + ["-n", ns, "get", "pods", "-l", selector, "-o", "json"]), {}).get("items", []) \
        if selector else []
    pod_rows, crashing = [], None
    for po in pods:
        st = po.get("status", {})
        for c in st.get("containerStatuses", []) or []:
            waiting = (c.get("state") or {}).get("waiting") or {}
            last = (c.get("lastState") or {}).get("terminated") or {}
            pod_rows.append({"pod": po["metadata"]["name"], "container": c["name"], "ready": c.get("ready"),
                             "restarts": c.get("restartCount", 0), "waiting": waiting.get("reason"),
                             "last_terminated": last.get("reason"), "exit_code": last.get("exitCode"),
                             "last_finished": last.get("finishedAt"), "node": po.get("spec", {}).get("nodeName"),
                             "phase": st.get("phase")})
            if not crashing and (waiting.get("reason") == "CrashLoopBackOff" or last.get("reason") in ("Error", "OOMKilled")):
                crashing = (po["metadata"]["name"], c["name"])
    log_excerpt, log_file = [], None
    if crashing:
        rc, out, _ = run(k + ["-n", ns, "logs", crashing[0], "-c", crashing[1], "--previous", f"--tail={tail}"], timeout=60)
        if rc == 0 and out:
            log_file = tmp_path(f"logs-{crashing[0]}-{utc_stamp()}.log")
            log_file.write_text(out)
            log_excerpt = [ln[:200] for ln in out.splitlines()
                           if re.search(r"error|exception|fatal|panic|refused|timeout|denied|oom", ln, re.I)][-10:]
    names = {po["metadata"]["name"] for po in pods}
    ev = safe(E, "events", lambda: run_json(k + ["-n", ns, "get", "events", "-o", "json"]), {}).get("items", [])
    events = [{"reason": e.get("reason"), "object": e.get("involvedObject", {}).get("name"), "type": e.get("type"),
               "message": (e.get("message") or "")[:160], "count": e.get("count", 1), "last": e.get("lastTimestamp")}
              for e in ev if e.get("type") == "Warning" and (e.get("involvedObject", {}).get("name") in names or
                                                            workload.split("/")[-1] in (e.get("involvedObject", {}).get("name") or ""))]
    events = sorted(events, key=lambda e: e.get("last") or "", reverse=True)[:12]
    rollout = {}
    rs = safe(E, "replicasets", lambda: run_json(k + ["-n", ns, "get", "rs", "-l", selector, "-o", "json"]), {}).get("items", []) \
        if selector and workload.startswith("deployment") else []
    if rs:
        newest = max(rs, key=lambda r: r["metadata"].get("creationTimestamp", ""))
        created = newest["metadata"].get("creationTimestamp")
        age_min = None
        if created:
            from datetime import datetime
            age_min = int((utc_now() - datetime.fromisoformat(created.replace("Z", "+00:00"))).total_seconds() // 60)
        rollout = {"newest_replicaset": newest["metadata"]["name"], "created": created, "age_minutes": age_min,
                   "images": [c.get("image") for c in newest.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])]}
    helm = []
    release = (obj.get("metadata", {}).get("labels") or {}).get("app.kubernetes.io/instance")
    if release and which("helm"):
        rc, out, _ = run(["helm", "-n", ns, "history", release, "--max", "5", "-o", "json"] + (["--kube-context", ctx] if ctx else []), timeout=60)
        if rc == 0:
            helm = [{"rev": h.get("revision"), "updated": h.get("updated", "")[:19], "status": h.get("status"),
                     "chart": h.get("chart"), "desc": (h.get("description") or "")[:80]} for h in json.loads(out or "[]")]
    spec = obj.get("spec", {})
    return {"context": ctx, "namespace": ns, "workload": workload,
            "replicas": f"{obj.get('status', {}).get('readyReplicas', 0)}/{spec.get('replicas', '?')}",
            "pods": pod_rows, "events": events, "rollout": rollout, "helm_history": helm,
            "log_excerpt": log_excerpt, "log_file": str(log_file) if log_file else None}


def alerts_for(p: Project, svc: dict, E: list) -> list[dict]:
    prom = prometheus_for(p)
    name, ns = svc.get("name"), (svc.get("runtime") or {}).get("namespace")
    listed = set((svc.get("observability") or {}).get("alerts") or [])
    if not prom:
        snaps = latest(p, "monitoring")
        alerts = [a for s in snaps for a in s.get("firing_alerts", [])]
    else:
        alerts = [{"name": a["labels"].get("alertname"), "labels": a["labels"], "since": a.get("activeAt", "")[:19],
                   "summary": (a.get("annotations") or {}).get("summary", "")[:160]}
                  for a in safe(E, "alerts", prom.alerts, []) if a.get("state") == "firing"]
    out = []
    for a in alerts:
        lb = a.get("labels", {})
        if a.get("name") in listed or lb.get("service") == name or (ns and lb.get("namespace") == ns) or \
                (name and name in json.dumps(lb)):
            out.append(a)
    return out


def hypotheses(ev: dict, alerts: list, slo: list, deps: list) -> list[str]:
    h = []
    pods = ev.get("pods", [])
    if any(r["last_terminated"] == "OOMKilled" for r in pods):
        h.append("Containers are OOMKilled → memory limit too low or a leak; compare usage vs limits, check recent changes.")
    if any(r["waiting"] in ("ImagePullBackOff", "ErrImagePull") for r in pods):
        h.append("Image cannot be pulled → wrong tag, missing image, or registry auth/IRSA problem.")
    if any(r["waiting"] == "CreateContainerConfigError" for r in pods):
        h.append("Container config error → missing Secret/ConfigMap key referenced by the pod spec.")
    if any(r["waiting"] == "CrashLoopBackOff" for r in pods):
        recent = (ev.get("rollout") or {}).get("age_minutes")
        if recent is not None and recent < 180:
            h.append(f"CrashLoop started with a rollout {recent} min ago → suspect the new version/config; consider rollback.")
        else:
            h.append("CrashLoop without recent rollout → dependency or environment change (DB, secrets, network); see log excerpt.")
    if any(r["phase"] == "Pending" for r in pods) or any(e["reason"] in ("FailedScheduling",) for e in ev.get("events", [])):
        h.append("Pods Pending/FailedScheduling → capacity, taints/affinity, or PVC binding; check nodegroups/Karpenter.")
    if any(e["reason"] in ("Unhealthy",) for e in ev.get("events", [])):
        h.append("Probes failing → app slow to start or dependency down; check probe timings and dependencies.")
    bad_deps = [d for d in deps if d["status"] not in ("ok", "unknown")]
    if bad_deps:
        h.append("Dependencies unhealthy: " + ", ".join(f"{d['name']}({d['status']})" for d in bad_deps) +
                 " → the problem may be upstream.")
    if any(s.get("status") in ("burning", "breached", "sla-risk") for s in slo):
        h.append("SLO budget is burning → user impact confirmed; prioritise mitigation over root cause.")
    if not h and alerts:
        h.append("Alerts firing but workload looks healthy → check edge (ingress/LB/DNS) and dependencies.")
    if not h:
        h.append("No obvious failure signal in the workload; widen scope: edge, recent infra changes (CloudTrail), cost/quotas.")
    return h


def dep_health(p: Project, svc: dict, services: dict) -> list[dict]:
    out = []
    k8s = latest(p, "k8s")
    aws = latest(p, "aws")
    for d in svc.get("depends_on") or []:
        name = d.get("service") if isinstance(d, dict) else d
        if not name:
            if isinstance(d, dict) and d.get("external"):
                out.append({"name": d["external"], "status": "unknown", "detail": "external"})
            continue
        dep = services.get(name, {})
        rt = dep.get("runtime") or {}
        status, detail = "unknown", ""
        if rt.get("platform") == "rds":
            rec = next((x for a in aws for r in a.get("regions", []) for x in r.get("rds", []) if x["id"] == rt.get("id")), None)
            if rec:
                status = "ok" if rec.get("status") == "available" else rec.get("status")
                detail = "from latest aws snapshot"
        elif rt.get("namespace"):
            bad = [u for s in k8s for u in s.get("unhealthy_pods", []) if u["ns"] == rt["namespace"]
                   and (rt.get("workload", "/").split("/")[-1] in u["pod"])]
            status, detail = ("degraded", f"{len(bad)} unhealthy pods (snapshot)") if bad else ("ok", "snapshot")
        out.append({"name": name, "status": status, "detail": detail})
    return out


def register(sub):
    t = sub.add_parser("triage", help="incident triage for a catalog service (read-only)")
    t.add_argument("service")
    t.add_argument("--tail", type=int, default=60)
    t.set_defaults(func=main)


def main(a, p: Project) -> int:
    services = load_services(p)
    svc = services.get(a.service)
    if not svc:
        cand = [n for n in services if a.service in n]
        print(f"service '{a.service}' not in catalog." + (f" Did you mean: {', '.join(cand[:8])}" if cand else
                                                          " Run `pb map draft` or add knowledge/services/<name>.yaml"))
        return 2
    E: list[str] = []
    ev = k8s_evidence(p, svc, a.tail, E)
    alerts = alerts_for(p, svc, E)
    slo = []
    slo_file = (svc.get("observability") or {}).get("slo")
    prom = prometheus_for(p)
    if slo_file and prom and (p.knowledge / slo_file).exists():
        slo = evaluate_file(prom, load_yaml(p.knowledge / slo_file, {}), E)
    deps = dep_health(p, svc, services)
    hyp = hypotheses(ev, alerts, slo, deps)

    unhealthy = [r for r in ev.get("pods", []) if not r["ready"] or r["waiting"] or r["last_terminated"]]
    md = [f"# Triage: {a.service} ({utc_now().strftime('%Y-%m-%d %H:%M UTC')})", "",
          "## Executive summary",
          f"- Owner: {svc.get('owner') or 'UNKNOWN'} · tier {svc.get('tier') or '?'} · criticality {svc.get('criticality') or '?'}",
          f"- Workload: {ev.get('workload', 'n/a')} in {ev.get('namespace', 'n/a')} ({ev.get('context', 'n/a')}), ready {ev.get('replicas', 'n/a')}, "
          f"unhealthy containers {len(unhealthy)}",
          f"- Firing alerts: {len(alerts)}" + (f" ({', '.join(sorted({x.get('name') or '?' for x in alerts}))})" if alerts else ""),
          f"- SLO: " + ("; ".join(f"{s['name']} {s['status']}" for s in slo) or "not defined/available"),
          f"- Last rollout: {(ev.get('rollout') or {}).get('age_minutes', 'n/a')} min ago",
          "", "## Hypotheses (most likely first)", *[f"{i + 1}. {x}" for i, x in enumerate(hyp)],
          "", "## Evidence", "### Containers", "| pod | container | ready | restarts | waiting | last terminated | node |",
          "|---|---|---|---|---|---|---|"]
    md += [f"| {r['pod']} | {r['container']} | {r['ready']} | {r['restarts']} | {r['waiting'] or ''} | "
           f"{(r['last_terminated'] or '') + (' (' + str(r['exit_code']) + ')' if r['exit_code'] is not None else '')} | {r['node']} |"
           for r in ev.get("pods", [])[:20]]
    md += ["", "### Warning events"] + [f"- {e['reason']} {e['object']} ×{e['count']}: {e['message']}" for e in ev.get("events", [])] or ["- none"]
    if ev.get("log_excerpt"):
        md += ["", f"### Log excerpt (previous container; full log: {ev['log_file']})", "```", *ev["log_excerpt"], "```"]
    md += ["", "### Recent changes", f"- Rollout: {ev.get('rollout') or 'n/a'}"]
    md += [f"- helm rev {h['rev']} {h['updated']} {h['status']} {h['chart']} – {h['desc']}" for h in ev.get("helm_history", [])]
    md += ["", "### Dependencies"] + ([f"- {d['name']}: {d['status']} {d['detail']}" for d in deps] or ["- none in catalog"])
    md += ["", "### Alerts"] + ([f"- {x.get('name')} since {x.get('since')} {x.get('summary', '')}" for x in alerts] or ["- none"])
    md += ["", "## Runbooks"] + ([f"- knowledge/{r}" for r in svc.get("runbooks") or []] or ["- none – consider writing one after this incident"])
    if E:
        md += ["", "## Collection errors"] + [f"- {e}" for e in E[:10]]
    out = tmp_path(f"triage-{a.service}-{utc_stamp()}.md")
    out.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:md.index("## Evidence")]))
    print(f"report: {out}")
    return 0
