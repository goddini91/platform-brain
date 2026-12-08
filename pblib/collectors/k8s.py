"""Kubernetes snapshot per configured context: nodes, workloads, health, ingress, helm.

Uses kubectl/helm read verbs only. Stores a compact view, not raw objects.
"""
from __future__ import annotations

import json
from collections import Counter

from ..core import Project, run as sh, run_json, safe, which, write_snapshot

BAD_WAITING = {"CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError",
               "CreateContainerError", "InvalidImageName", "RunContainerError"}


KUBECONFIG: list[str] = []  # set from project.yaml kubernetes.kubeconfig


def _k(ctx: str, *args, timeout: int = 180):
    return run_json(["kubectl", *KUBECONFIG, "--context", ctx, *args], timeout=timeout)


def collect(ctx: str, ignore_ns: set[str]) -> dict:
    E: list[str] = []
    version = safe(E, "version", lambda: _k(ctx, "version", "-o", "json"), {})
    nodes = []
    for n in safe(E, "nodes", lambda: _k(ctx, "get", "nodes", "-o", "json"), {}).get("items", []):
        conds = {c["type"]: c["status"] for c in n.get("status", {}).get("conditions", [])}
        lb = n["metadata"].get("labels", {})
        nodes.append({"name": n["metadata"]["name"], "ready": conds.get("Ready") == "True",
                      "pressure": [t for t in ("MemoryPressure", "DiskPressure", "PIDPressure") if conds.get(t) == "True"],
                      "kubelet": n.get("status", {}).get("nodeInfo", {}).get("kubeletVersion"),
                      "instance_type": lb.get("node.kubernetes.io/instance-type"),
                      "zone": lb.get("topology.kubernetes.io/zone"),
                      "nodegroup": lb.get("eks.amazonaws.com/nodegroup") or lb.get("karpenter.sh/nodepool"),
                      "capacity_type": lb.get("eks.amazonaws.com/capacityType") or lb.get("karpenter.sh/capacity-type"),
                      "unschedulable": bool(n.get("spec", {}).get("unschedulable"))})

    pods = safe(E, "pods", lambda: _k(ctx, "get", "pods", "-A", "-o", "json", timeout=300), {}).get("items", [])
    unhealthy, restarts, ns_count = [], [], Counter()
    for p in pods:
        md, st = p["metadata"], p.get("status", {})
        ns_count[md["namespace"]] += 1
        cs = st.get("containerStatuses", []) or []
        total = sum(c.get("restartCount", 0) for c in cs)
        reasons = []
        for c in cs:
            w = (c.get("state") or {}).get("waiting") or {}
            if w.get("reason") in BAD_WAITING:
                reasons.append(f"{c['name']}:{w['reason']}")
            if ((c.get("lastState") or {}).get("terminated") or {}).get("reason") == "OOMKilled":
                reasons.append(f"{c['name']}:OOMKilled(last)")
        phase = st.get("phase")
        not_ready = phase == "Running" and any(not c.get("ready") for c in cs)
        if phase in {"Pending", "Failed", "Unknown"} or reasons or not_ready:
            unhealthy.append({"ns": md["namespace"], "pod": md["name"], "phase": phase,
                              "reasons": reasons or (["NotReady"] if not_ready else []),
                              "restarts": total, "node": p.get("spec", {}).get("nodeName")})
        if total:
            restarts.append({"ns": md["namespace"], "pod": md["name"], "restarts": total})
    restarts.sort(key=lambda x: -x["restarts"])

    workloads, degraded = [], []
    for kind in ("deployments", "statefulsets", "daemonsets"):
        for o in safe(E, kind, lambda k=kind: _k(ctx, "get", k, "-A", "-o", "json"), {}).get("items", []):
            st, spec, md = o.get("status", {}), o.get("spec", {}), o["metadata"]
            if kind == "daemonsets":
                want, have = st.get("desiredNumberScheduled", 0), st.get("numberReady", 0)
            else:
                want, have = spec.get("replicas", 1), st.get("readyReplicas", 0) or 0
            containers = spec.get("template", {}).get("spec", {}).get("containers", [])
            w = {"kind": kind[:-1], "ns": md["namespace"], "name": md["name"], "ready": f"{have}/{want}",
                 "images": [c.get("image") for c in containers],
                 "labels": {k: v for k, v in (md.get("labels") or {}).items()
                            if k in ("app.kubernetes.io/name", "app.kubernetes.io/part-of", "app", "team",
                                     "owner", "helm.sh/chart", "app.kubernetes.io/instance")},
                 "no_limits": any(not (c.get("resources") or {}).get("limits") for c in containers),
                 "no_probes": any(not c.get("readinessProbe") for c in containers)}
            if md["namespace"] not in ignore_ns:
                workloads.append(w)
            if want and have < want:
                degraded.append({k: w[k] for k in ("kind", "ns", "name", "ready")})

    ingresses = []
    for i in safe(E, "ingress", lambda: _k(ctx, "get", "ingress", "-A", "-o", "json"), {}).get("items", []):
        rules = i.get("spec", {}).get("rules", []) or []
        backends = sorted({p.get("backend", {}).get("service", {}).get("name") for r in rules
                           for p in (r.get("http") or {}).get("paths", []) if p.get("backend")} - {None})
        ingresses.append({"ns": i["metadata"]["namespace"], "name": i["metadata"]["name"],
                          "hosts": [r.get("host") for r in rules if r.get("host")], "backends": backends,
                          "class": i.get("spec", {}).get("ingressClassName")})
    lb_svcs = [{"ns": s["metadata"]["namespace"], "name": s["metadata"]["name"]}
               for s in safe(E, "services", lambda: _k(ctx, "get", "svc", "-A", "-o", "json"), {}).get("items", [])
               if s.get("spec", {}).get("type") == "LoadBalancer"]

    pvc = safe(E, "pvc", lambda: _k(ctx, "get", "pvc", "-A", "-o", "json"), {}).get("items", [])
    ev = safe(E, "events", lambda: _k(ctx, "get", "events", "-A", "--field-selector", "type=Warning", "-o", "json"), {}).get("items", [])
    recent = []
    for e in sorted(ev, key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "", reverse=True)[:10]:
        io = e.get("involvedObject", {})
        recent.append({"reason": e.get("reason"), "object": f"{io.get('kind')}/{io.get('namespace')}/{io.get('name')}",
                       "message": (e.get("message") or "")[:160], "count": e.get("count", 1)})

    helm = []
    if which("helm"):
        def _helm():
            rc, out, err = sh(["helm", "list", "-A", "-a", "-o", "json", "--kube-context", ctx]
                              + (["--kubeconfig", KUBECONFIG[1]] if KUBECONFIG else []), timeout=120)
            if rc:
                raise RuntimeError(err[:300])
            return json.loads(out or "[]")
        helm = [{"name": r.get("name"), "ns": r.get("namespace"), "chart": r.get("chart"),
                 "app_version": r.get("app_version"), "status": r.get("status"), "updated": r.get("updated")}
                for r in safe(E, "helm", _helm, [])]

    return {"server_version": (version.get("serverVersion") or {}).get("gitVersion"), "nodes": nodes,
            "namespaces": dict(sorted(ns_count.items())), "pods_total": len(pods), "unhealthy_pods": unhealthy,
            "top_restarts": restarts[:15], "workloads": workloads, "degraded_workloads": degraded,
            "ingresses": ingresses, "lb_services": lb_svcs,
            "pending_pvcs": [{"ns": x["metadata"]["namespace"], "name": x["metadata"]["name"]}
                             for x in pvc if x.get("status", {}).get("phase") != "Bound"],
            "warning_events": {"by_reason": dict(Counter(e.get("reason", "?") for e in ev).most_common(15)),
                               "recent": recent},
            "helm_releases": helm, "errors": E}


def summarize(s: dict) -> list[str]:
    ready = sum(n["ready"] for n in s["nodes"])
    lines = [f"k8s {s['cluster']} ({s['context']}) {s['server_version']}: nodes {ready}/{len(s['nodes'])}, "
             f"pods {s['pods_total']}, unhealthy {len(s['unhealthy_pods'])}, degraded {len(s['degraded_workloads'])}, "
             f"workloads {len(s['workloads'])}, ingresses {len(s['ingresses'])}"]
    for u in s["unhealthy_pods"][:6]:
        lines.append(f"  ! {u['ns']}/{u['pod']} {u['phase']} {','.join(u['reasons'])} restarts={u['restarts']}")
    if s["errors"]:
        lines.append(f"  collector errors: {len(s['errors'])} – {s['errors'][0][:140]}")
    return lines


def run_collector(p: Project, args) -> list[str]:
    if not which("kubectl"):
        return ["k8s: kubectl not found"]
    if p.cfg("kubernetes", "kubeconfig"):
        KUBECONFIG[:] = ["--kubeconfig", str(p.dir / p.cfg("kubernetes", "kubeconfig"))]
    contexts = p.cfg("kubernetes", "contexts", default=[]) or []
    if args.context:
        contexts = [c for c in contexts if args.context in (c.get("name"), c.get("context"))] or \
                   [{"name": args.context, "context": args.context}]
    if not contexts:
        rc, out, _ = sh(["kubectl", *KUBECONFIG, "config", "current-context"])
        if rc or not out.strip():
            return ["k8s: no contexts configured and no current context"]
        contexts = [{"name": out.strip(), "context": out.strip()}]
    ignore = set(p.cfg("kubernetes", "ignore_namespaces", default=[]) or [])

    out = []
    for c in contexts:
        ctx = c.get("context") or c.get("name")
        snap = {"kind": "k8s", "cluster": c.get("name") or ctx, "context": ctx, "env": c.get("env"),
                **collect(ctx, ignore)}
        path = write_snapshot(p, "k8s", snap["cluster"], snap)
        out += summarize(snap) + [f"  saved {path.name}"]
    return out


run = run_collector  # noqa: F811  (module interface: run(project, args))
