"""Service catalog → architecture map, coverage matrix, gaps.

  pb map draft            create draft services/*.yaml from k8s/aws/repos snapshots (never overwrites)
  pb map build            generate architecture/{containers,context,coverage}.md and update INDEX.md
  pb map build --create-tasks   also turn gap groups into tasks (deduplicated by title)
"""
from __future__ import annotations

import os
import re
from collections import defaultdict
from pathlib import Path

from . import tasks
from .core import Project, dump_yaml, latest, load_yaml, today

DATASTORE_IMAGES = re.compile(r"postgres|mysql|mariadb|redis|mongo|elasticsearch|opensearch|kafka|rabbitmq|"
                              r"zookeeper|cassandra|clickhouse|minio|etcd|memcached", re.I)
TEXT_EXT = {".tf", ".tfvars", ".hcl", ".yaml", ".yml", ".json", ".sh", ".py", ".go", ".ts", ".js", ".env.example"}
SKIP = {".git", "node_modules", ".terraform", "vendor", ".venv", "dist", "build"}


def load_services(p: Project) -> dict[str, dict]:
    out = {}
    if p.services_dir.is_dir():
        for f in sorted(p.services_dir.glob("*.yaml")):
            if f.name.startswith("_"):
                continue
            doc = load_yaml(f, {}) or {}
            doc.setdefault("name", f.stem)
            doc["_file"] = f.name
            out[doc["name"]] = doc
    return out


def node_id(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


# ---------------------------------------------------------------- draft

def image_repo(image: str) -> str:
    base = image.split("@")[0].rsplit(":", 1)[0] if ":" in image.split("/")[-1] else image.split("@")[0]
    return base.rsplit("/", 1)[-1]


def tf_index(p: Project) -> list[tuple[str, str]]:
    """[(\"repo:dir\", text)] for every terraform/hcl file in the workspace."""
    out, ws = [], p.workspace
    if not ws.is_dir():
        return out
    for repo in (d for d in ws.iterdir() if (d / ".git").exists()):
        for dirpath, dirnames, filenames in os.walk(repo):
            dirnames[:] = [d for d in dirnames if d not in SKIP]
            for f in filenames:
                if f.endswith((".tf", ".tfvars", ".hcl")):
                    path = Path(dirpath) / f
                    try:
                        out.append((f"{repo.name}:{path.parent.relative_to(repo)}", path.read_text(errors="ignore")))
                    except OSError:
                        pass
    return out


def find_iac(index: list[tuple[str, str]], ident: str) -> str:
    pat = re.compile(rf'["\']{re.escape(ident)}["\']')
    return next((loc for loc, txt in index if pat.search(txt)), "")


def draft(p: Project) -> list[str]:
    existing = load_services(p)
    tfi = tf_index(p)
    repos = [r["name"] for s in latest(p, "repos") for r in s.get("repos", [])]
    argo = [a for s in latest(p, "repos") for r in s.get("repos", []) for a in r["scan"].get("argocd_apps", [])]
    created = []

    def write(name: str, doc: dict):
        if name in existing or (p.services_dir / f"{name}.yaml").exists():
            return
        doc = {"name": name, "status": "draft", **doc}
        dump_yaml(doc, p.services_dir / f"{name}.yaml")
        existing[name] = doc
        created.append(name)

    names_seen = defaultdict(int)
    k8s_snaps = latest(p, "k8s")
    for s in k8s_snaps:
        for w in s.get("workloads", []):
            names_seen[w["labels"].get("app.kubernetes.io/name") or w["name"]] += 1
    for s in k8s_snaps:
        hosts_by_backend = defaultdict(list)
        for ing in s.get("ingresses", []):
            for b in ing.get("backends", []):
                hosts_by_backend[(ing["ns"], b)] += ing.get("hosts", [])
        for w in s.get("workloads", []):
            base = w["labels"].get("app.kubernetes.io/name") or w["name"]
            name = base if names_seen[base] == 1 else f"{w['ns']}-{base}"
            imgs = [i for i in w.get("images", []) if i]
            is_ds = bool(imgs) and all(DATASTORE_IMAGES.search(i) for i in imgs)
            repo_guess = next((r for i in imgs for r in repos if image_repo(i).lower() in (r.lower(), r.lower() + "-app")
                               or r.lower() == image_repo(i).lower().replace("-api", "")), "")
            deploy = ""
            if w["labels"].get("helm.sh/chart"):
                deploy = f"helm:{w['labels']['helm.sh/chart']}"
            app = next((a for a in argo if a.get("namespace") == w["ns"]), None)
            if app:
                deploy = f"argocd:{app.get('name')} ({app.get('path')})"
            entry = sorted({h for (ns, b), hs in hosts_by_backend.items() if ns == w["ns"] and
                            (b == w["name"] or b.startswith(w["name"]) or w["name"].startswith(b)) for h in hs})
            write(name, {
                "type": "datastore" if is_ds else ("platform" if w["kind"] == "daemonset" else "service"),
                "description": "", "owner": w["labels"].get("team") or w["labels"].get("owner") or "",
                "tier": None, "criticality": None, "data_classification": None,
                "runtime": {"platform": "eks", "cluster": s.get("cluster"), "namespace": w["ns"],
                            "workload": f"{w['kind']}/{w['name']}", "images": imgs},
                "entry_points": entry, "depends_on": [],
                "repo": {"app": repo_guess, "iac": "", "deploy": deploy},
                "observability": {"dashboards": [], "alerts": [], "slo": ""},
                "resilience": {"multi_az": None, "backups": "", "rto": "", "rpo": ""},
                "runbooks": [], "notes": f"drafted {today()} from k8s snapshot – confirm and fill",
            })
    for a in latest(p, "aws"):
        for r in a.get("regions", []):
            for d in r.get("rds", []):
                write(f"rds-{d['id']}", {
                    "type": "datastore", "description": d["engine"], "owner": "", "tier": None,
                    "data_classification": None,
                    "runtime": {"platform": "rds", "account": a.get("account_name"), "region": r["region"],
                                "id": d["id"], "class": d.get("class")},
                    "depends_on": [], "repo": {"iac": find_iac(tfi, d["id"])},
                    "resilience": {"multi_az": d.get("multi_az"), "backups": f"automated, {d.get('backup_days')}d"
                                   if d.get("backup_days") else "NONE", "rto": "", "rpo": ""},
                    "observability": {"alerts": []}, "runbooks": [], "notes": f"drafted {today()} from aws snapshot"})
            for c in r.get("elasticache", []):
                write(f"cache-{c['id']}", {"type": "datastore", "description": c["engine"], "owner": "",
                                           "runtime": {"platform": "elasticache", "region": r["region"], "id": c["id"]},
                                           "repo": {"iac": find_iac(tfi, c["id"])}, "observability": {"alerts": []},
                                           "notes": f"drafted {today()} from aws snapshot"})
            if len(r.get("sqs", [])) <= 30:
                for q in r.get("sqs", []):
                    write(f"sqs-{q}", {"type": "queue", "owner": "", "runtime": {"platform": "sqs", "region": r["region"], "id": q},
                                       "repo": {"iac": find_iac(tfi, q)}, "notes": f"drafted {today()} from aws snapshot"})
    return created


# ---------------------------------------------------------------- build

def repo_corpus(p: Project, max_bytes: int = 200_000_000) -> str:
    """Concatenated text of IaC/config files in all clones – for 'is this resource in code?' checks."""
    parts, total = [], 0
    ws = p.workspace
    if not ws.is_dir():
        return ""
    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames[:] = [d for d in dirnames if d not in SKIP]
        for f in filenames:
            path = Path(dirpath) / f
            if path.suffix not in TEXT_EXT:
                continue
            try:
                if path.stat().st_size > 1_000_000:
                    continue
                txt = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            total += len(txt)
            if total > max_bytes:
                return "\n".join(parts)
            parts.append(txt)
    return "\n".join(parts)


def unmanaged_resources(p: Project, corpus: str) -> list[dict]:
    if not corpus:
        return []
    out = []
    for a in latest(p, "aws"):
        ids = []
        for r in a.get("regions", []):
            ids += [("eks", c["name"]) for c in r.get("eks", [])]
            ids += [("rds", d["id"]) for d in r.get("rds", []) if not d.get("cluster")]
            ids += [("dynamodb", t) for t in r.get("dynamodb", [])]
            ids += [("sqs", q) for q in r.get("sqs", [])]
            ids += [("lambda", f) for f in r.get("lambda", {}).get("names", [])]
            ids += [("elasticache", c["id"]) for c in r.get("elasticache", [])]
        ids += [("s3", b) for b in a.get("global", {}).get("s3_buckets", [])]
        for typ, ident in ids:
            if ident and ident not in corpus:
                out.append({"account": a.get("account_name"), "type": typ, "id": ident})
    return out


def coverage_rows(services: dict, monitoring: list[dict]) -> list[dict]:
    defined = {r["name"] for m in monitoring for r in (m.get("prometheus") or {}).get("alert_rules", [])}
    rows = []
    for name, s in sorted(services.items()):
        typ = s.get("type", "service")
        obs, res, repo = s.get("observability") or {}, s.get("resilience") or {}, s.get("repo") or {}
        tier = s.get("tier")
        alerts = obs.get("alerts") or []
        missing_alerts = [a for a in alerts if defined and a not in defined]
        row = {
            "name": name, "type": typ, "status": s.get("status", "draft"), "tier": tier,
            "owner": bool(s.get("owner")),
            "iac": bool(repo.get("iac")),
            "repo": bool(repo.get("app") or repo.get("deploy")) if typ in ("service", "job") else None,
            "alerts": bool(alerts) and not missing_alerts,
            "slo": bool(obs.get("slo")) if typ == "service" else None,
            "runbook": bool(s.get("runbooks")),
            "backups": bool(res.get("backups")) and res.get("backups") != "NONE" if typ == "datastore" else None,
            "multi_az": res.get("multi_az") if (tier == 1 or typ == "datastore") else None,
            "missing_alerts": missing_alerts,
        }
        checks = [v for k, v in row.items() if k in ("owner", "iac", "repo", "alerts", "slo", "runbook", "backups", "multi_az")
                  and v is not None]
        row["score"] = f"{sum(1 for v in checks if v)}/{len(checks)}"
        rows.append(row)
    return rows


def mermaid_containers(services: dict) -> str:
    lines = ["```mermaid", "flowchart LR", "  internet((Internet))"]
    groups = defaultdict(list)
    for name, s in services.items():
        rt = s.get("runtime") or {}
        groups[f"{rt.get('platform', '?')}:{rt.get('cluster') or rt.get('region') or ''}".rstrip(":")].append(name)
    externals = set()
    for g, names in sorted(groups.items()):
        lines.append(f"  subgraph {node_id(g)}[\"{g}\"]")
        for n in sorted(names):
            s, nid = services[n], node_id(n)
            typ = s.get("type", "service")
            shape = {"datastore": f"{nid}[(\"{n}\")]", "queue": f"{nid}>\"{n}\"]",
                     "platform": f"{nid}{{{{\"{n}\"}}}}"}.get(typ, f"{nid}[\"{n}\"]")
            lines.append(f"    {shape}")
        lines.append("  end")
    for n, s in sorted(services.items()):
        nid = node_id(n)
        if s.get("entry_points"):
            lines.append(f"  internet --> {nid}")
        for dep in s.get("depends_on") or []:
            if isinstance(dep, dict) and dep.get("service"):
                lines.append(f"  {nid} --> {node_id(dep['service'])}")
            elif isinstance(dep, dict) and dep.get("external"):
                externals.add(dep["external"])
                lines.append(f"  {nid} -.-> ext_{node_id(dep['external'])}")
            elif isinstance(dep, str):
                lines.append(f"  {nid} --> {node_id(dep)}")
        if s.get("status", "draft") == "draft":
            lines.append(f"  class {nid} draft")
    for e in sorted(externals):
        lines.append(f"  ext_{node_id(e)}[/\"{e}\"/]")
    lines += ["  classDef draft stroke-dasharray: 5 5,opacity:0.75", "```"]
    return "\n".join(lines)


def mark(v) -> str:
    return "–" if v is None else ("✓" if v else "✗")


def build(p: Project, create_tasks: bool = False) -> list[str]:
    services = load_services(p)
    arch = p.knowledge / "architecture"
    arch.mkdir(parents=True, exist_ok=True)
    monitoring = latest(p, "monitoring")
    rows = coverage_rows(services, monitoring)
    corpus = repo_corpus(p)
    unmanaged = unmanaged_resources(p, corpus)
    clickops = [c for s in latest(p, "cloudtrail") for r in s.get("regions", []) for c in r.get("clickops", [])]
    stamp = f"_Generated by `pb map build` on {today()} from knowledge/services. Do not edit; edit the catalog._"

    (arch / "containers.md").write_text(
        f"# {p.name} – containers (C4 level 2)\n\n{stamp}\n\nDashed = draft (unconfirmed).\n\n"
        f"{mermaid_containers(services)}\n", encoding="utf-8")

    externals = sorted({d["external"] for s in services.values() for d in (s.get("depends_on") or [])
                        if isinstance(d, dict) and d.get("external")})
    entries = sorted({(e, n) for n, s in services.items() for e in (s.get("entry_points") or [])})
    ctx = [f"# {p.name} – system context (C4 level 1)\n", stamp, "",
           "```mermaid", "flowchart LR", "  users((Users / clients))", f"  sys[\"{p.name} platform\"]", "  users --> sys"]
    ctx += [f"  sys -.-> ext_{node_id(e)}[/\"{e}\"/]" for e in externals]
    ctx += ["```", "", "## Entry points", ""] + ([f"- `{e}` → {n}" for e, n in entries] or ["- none recorded"])
    ctx += ["", "## External dependencies", ""] + ([f"- {e}" for e in externals] or ["- none recorded"])
    (arch / "context.md").write_text("\n".join(ctx) + "\n", encoding="utf-8")

    cov = [f"# {p.name} – coverage matrix\n", stamp, "",
           "| service | type | status | tier | owner | IaC | repo | alerts | SLO | runbook | backups | multi-AZ | score |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        cov.append(f"| {r['name']} | {r['type']} | {r['status']} | {r['tier'] or '?'} | {mark(r['owner'])} | {mark(r['iac'])} | "
                   f"{mark(r['repo'])} | {mark(r['alerts'])} | {mark(r['slo'])} | {mark(r['runbook'])} | "
                   f"{mark(r['backups'])} | {mark(r['multi_az'])} | {r['score']} |")

    gaps: dict[str, list[str]] = {
        "Confirm draft services in the catalog": [r["name"] for r in rows if r["status"] == "draft"],
        "Assign owners to services": [r["name"] for r in rows if not r["owner"]],
        "Set tier/criticality for services": [r["name"] for r in rows if not r["tier"]],
        "Define SLOs for tier-1 services": [r["name"] for r in rows if r["tier"] == 1 and r["slo"] is False],
        "Add alerting for services without alerts": [r["name"] for r in rows if r["type"] in ("service", "datastore")
                                                     and not r["alerts"]],
        "Fix alerts referenced in catalog but not defined in Prometheus":
            [f"{r['name']}: {', '.join(r['missing_alerts'])}" for r in rows if r["missing_alerts"]],
        "Verify backups for data stores": [r["name"] for r in rows if r["backups"] is False],
        "Write runbooks for tier-1 services": [r["name"] for r in rows if r["tier"] == 1 and not r["runbook"]],
        "Bring unmanaged AWS resources under IaC (not found in any repo)":
            [f"{u['type']}:{u['id']} ({u['account']})" for u in unmanaged],
        "Review console (ClickOps) changes from CloudTrail":
            sorted({f"{c['event']} by {c['who']}" for c in clickops})[:30],
    }
    cov += ["", "## Gaps", ""]
    for title, items in gaps.items():
        if items:
            cov.append(f"### {title} ({len(items)})")
            cov += [f"- {i}" for i in items[:40]] + ([f"- … {len(items) - 40} more"] if len(items) > 40 else []) + [""]
    if not corpus:
        cov.append("_IaC coverage of live resources not checked: no repos in workspace (`pb repos sync`)._")
    (arch / "coverage.md").write_text("\n".join(cov) + "\n", encoding="utf-8")

    idx = p.knowledge / "INDEX.md"
    if idx.exists():
        txt = idx.read_text(encoding="utf-8")
        gen = "<!-- generated:services -->\n" + "\n".join(
            f"- `services/{s['_file']}` – {s.get('type', 'service')}, {s.get('status', 'draft')}"
            f"{', tier ' + str(s.get('tier')) if s.get('tier') else ''}"
            f"{' – ' + s['description'] if s.get('description') else ''}" for s in services.values()) + \
            "\n<!-- /generated:services -->"
        if "<!-- generated:services -->" in txt:
            txt = re.sub(r"<!-- generated:services -->.*?<!-- /generated:services -->", lambda _m: gen, txt, flags=re.S)
        else:
            txt = txt.replace("## Services (`services/*.yaml`)\n", f"## Services (`services/*.yaml`)\n{gen}\n", 1)
        idx.write_text(txt, encoding="utf-8")

    out = [f"map: {len(services)} services → architecture/containers.md, context.md, coverage.md"]
    out += [f"  gap: {t} ({len(i)})" for t, i in gaps.items() if i]
    if create_tasks:
        for title, items in gaps.items():
            if not items or tasks.exists_with_title(p, title):
                continue
            body = {"Goal": f"Close the coverage gap: {title.lower()}.",
                    "Next": "\n".join(f"- [ ] {i}" for i in items[:40])}
            prio = "high" if any(k in title for k in ("unmanaged", "backups", "SLO", "ClickOps")) else "medium"
            path = tasks.create(p, title, priority=prio, area="coverage", body=body, source="pb map build")
            out.append(f"  task created: {path.name}")
    return out


def register(sub):
    m = sub.add_parser("map", help="service catalog drafts, architecture map, coverage, gaps")
    ms = m.add_subparsers(dest="action", required=True)
    ms.add_parser("draft")
    b = ms.add_parser("build"); b.add_argument("--create-tasks", action="store_true")
    m.set_defaults(func=main)


def main(a, p: Project) -> int:
    if a.action == "draft":
        created = draft(p)
        print(f"drafted {len(created)} services" + (f": {', '.join(created[:30])}" if created else
                                                    " (nothing new – run `pb snapshot` first?)"))
    else:
        print("\n".join(build(p, a.create_tasks)))
    return 0
