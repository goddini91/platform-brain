#!/usr/bin/env python3
"""Fake kubectl for tests. FAKE_V=1|2 switches cluster state (to produce drift)."""
import json
import os
import sys

a = sys.argv[1:]
for flag in ("--context", "--kubeconfig", "-n", "-l"):
    while flag in a:
        i = a.index(flag)
        a = a[:i] + a[i + 2:]
v = os.environ.get("FAKE_V", "1")


def out(o):
    print(json.dumps(o))
    sys.exit(0)


def deploy(ns, name, image, want, have, labels=None):
    return {"metadata": {"namespace": ns, "name": name, "labels": labels or {"app.kubernetes.io/name": name},
                         "creationTimestamp": "2026-12-08T08:00:00Z"},
            "spec": {"replicas": want, "selector": {"matchLabels": {"app": name}},
                     "template": {"spec": {"containers": [{"name": name, "image": image,
                                                           "resources": {"limits": {"memory": "512Mi"}} if name != "worker" else {},
                                                           "readinessProbe": {"httpGet": {}}}]}}},
            "status": {"readyReplicas": have}}


DEPLOYS = [deploy("payments", "payments-api", "123.dkr.ecr.eu-central-1.amazonaws.com/payments-api:1.4.2", 3, 2 if v == "1" else 3,
                  {"app.kubernetes.io/name": "payments-api", "team": "payments", "app.kubernetes.io/instance": "payments-api"}),
           deploy("web", "checkout-web", "123.dkr.ecr.eu-central-1.amazonaws.com/checkout-web:2.0.0", 2, 2),
           deploy("batch", "worker", "123.dkr.ecr.eu-central-1.amazonaws.com/worker:0.9", 1, 1)]
PODS = [
    {"metadata": {"namespace": "payments", "name": "payments-api-7d9f-abc", "labels": {"app": "payments-api"}},
     "spec": {"nodeName": "ip-10-0-1"},
     "status": {"phase": "Running", "containerStatuses": [{"name": "payments-api", "ready": v != "1", "restartCount": 14,
                "state": {"waiting": {"reason": "CrashLoopBackOff"}} if v == "1" else {"running": {}},
                "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137, "finishedAt": "2026-12-08T08:55:00Z"}} if v == "1" else {}}]}},
    {"metadata": {"namespace": "web", "name": "checkout-web-1-x", "labels": {"app": "checkout-web"}}, "spec": {},
     "status": {"phase": "Running", "containerStatuses": [{"name": "checkout-web", "ready": True, "restartCount": 0, "state": {"running": {}}}]}},
]
if v == "2":
    PODS.append({"metadata": {"namespace": "batch", "name": "worker-5c-zz", "labels": {"app": "worker"}}, "spec": {},
                 "status": {"phase": "Pending"}})

if not a:
    sys.exit(1)
if a[:2] == ["config", "current-context"]:
    print("prod-eu"); sys.exit(0)
if a[:2] == ["auth", "can-i"]:
    print("yes"); sys.exit(0)
if a[0] == "version":
    out({"serverVersion": {"gitVersion": "v1.32.4-eks" if v == "1" else "v1.33.1-eks"}})
if a[0] == "logs":
    print("starting payments-api 1.4.2\nconnecting to postgres-payments:5432\nERROR java.lang.OutOfMemoryError: Java heap space\nfatal: exiting")
    sys.exit(0)
if a[0] == "get":
    kind = a[1]
    if kind == "nodes":
        n = 3 if v == "1" else 4
        out({"items": [{"metadata": {"name": f"ip-10-0-{i}", "labels": {"eks.amazonaws.com/nodegroup": "ng-main",
                                                                      "node.kubernetes.io/instance-type": "m6i.large",
                                                                      "topology.kubernetes.io/zone": f"eu-central-1{'abc'[i % 3]}"}},
                        "spec": {}, "status": {"conditions": [{"type": "Ready", "status": "True"},
                                                              {"type": "DiskPressure", "status": "True" if i == 0 else "False"}],
                                               "nodeInfo": {"kubeletVersion": "v1.32.4" if v == "1" else "v1.33.1"}}}
                       for i in range(n)]})
    if kind == "pods":
        out({"items": PODS})
    if kind == "deployments":
        out({"items": DEPLOYS})
    if kind.startswith("deployment/"):
        out(next(d for d in DEPLOYS if d["metadata"]["name"] == kind.split("/")[1]))
    if kind == "rs":
        out({"items": [{"metadata": {"name": "payments-api-7d9f", "creationTimestamp": "2026-12-08T08:40:00Z"},
                        "spec": {"template": {"spec": {"containers": [{"image": DEPLOYS[0]["spec"]["template"]["spec"]["containers"][0]["image"]}]}}}}]})
    if kind in ("statefulsets", "daemonsets", "pvc"):
        out({"items": []})
    if kind == "ingress":
        out({"items": [{"metadata": {"namespace": "payments", "name": "payments"},
                        "spec": {"ingressClassName": "alb", "rules": [{"host": "api.example.com", "http": {"paths": [
                            {"backend": {"service": {"name": "payments-api"}}}]}}]}},
                       {"metadata": {"namespace": "web", "name": "web"},
                        "spec": {"rules": [{"host": "shop.example.com", "http": {"paths": [
                            {"backend": {"service": {"name": "checkout-web"}}}]}}]}}]})
    if kind == "svc":
        out({"items": [{"metadata": {"namespace": "ingress", "name": "nlb"}, "spec": {"type": "LoadBalancer"}}]})
    if kind == "events":
        out({"items": [{"type": "Warning", "reason": "BackOff", "involvedObject": {"kind": "Pod", "namespace": "payments",
                                                                                   "name": "payments-api-7d9f-abc"},
                        "message": "Back-off restarting failed container", "count": 20, "lastTimestamp": "2026-12-08T09:00:00Z"}]})
print(f"fake kubectl: unsupported {a}", file=sys.stderr)
sys.exit(1)
