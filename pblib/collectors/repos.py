"""Scan local clones: IaC roots, charts, GitOps apps, pipelines, tests, ownership, open PRs.

Works on repos cloned into the project workspace (`pb repos sync`). Read-only.
PR data via `gh` (GitHub) when available.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import Counter
from pathlib import Path

from ..core import Project, run as sh, safe, utc_now, which, write_snapshot

SKIP_DIRS = {".git", "node_modules", ".terraform", "vendor", ".venv", "venv", "dist", "build", "__pycache__",
             ".idea", ".vscode", "target", ".next"}
TF_RES = re.compile(r'^\s*(resource|data)\s+"([a-z0-9_]+)"\s+"([^"]+)"', re.M)
TF_MOD = re.compile(r'^\s*module\s+"([^"]+)"\s*{[^}]*?source\s*=\s*"([^"]+)"', re.M | re.S)
TF_BACKEND = re.compile(r'backend\s+"([a-z0-9_]+)"')
CI_FILES = {".gitlab-ci.yml": "gitlab", "Jenkinsfile": "jenkins", "bitbucket-pipelines.yml": "bitbucket",
            "azure-pipelines.yml": "azure", ".drone.yml": "drone", "buildspec.yml": "codebuild"}


def walk(root: Path, max_files: int = 20000):
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            n += 1
            if n > max_files:
                return
            yield Path(dirpath) / f


def read(path: Path, limit: int = 512_000) -> str:
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def scan_repo(path: Path) -> dict:
    tf_dirs: dict[str, dict] = {}
    charts, argo_apps, flux, dockerfiles, ci, alert_files, k8s_manifests = [], [], [], [], [], [], 0
    tests, codeowners = Counter(), None
    for f in walk(path):
        rel = str(f.relative_to(path))
        name = f.name
        if name.endswith(".tf"):
            d = str(f.parent.relative_to(path)) or "."
            info = tf_dirs.setdefault(d, {"resources": Counter(), "modules": [], "backend": None, "root": False})
            txt = read(f)
            for kind, typ, _n in TF_RES.findall(txt):
                if kind == "resource":
                    info["resources"][typ] += 1
            info["modules"] += [src for _n, src in TF_MOD.findall(txt)]
            if (m := TF_BACKEND.search(txt)):
                info["backend"], info["root"] = m.group(1), True
            if re.search(r'^\s*provider\s+"', txt, re.M):
                info["root"] = True
        elif name == "Chart.yaml":
            meta = read(f)
            charts.append({"path": str(f.parent.relative_to(path)),
                           "name": (re.search(r"^name:\s*(\S+)", meta, re.M) or [None, None])[1],
                           "version": (re.search(r"^version:\s*(\S+)", meta, re.M) or [None, None])[1]})
        elif name.startswith("Dockerfile") or name.endswith(".Dockerfile"):
            dockerfiles.append(rel)
        elif name in CI_FILES:
            ci.append(f"{CI_FILES[name]}:{rel}")
        elif rel.startswith(".github/workflows/") and name.endswith((".yml", ".yaml")):
            ci.append(f"github:{rel}")
        elif name in {"CODEOWNERS"}:
            codeowners = rel
        elif name.endswith((".yaml", ".yml")):
            txt = read(f, 256_000)
            if "kind: Application" in txt and "argoproj.io" in txt:
                for doc in txt.split("\n---"):
                    if "kind: Application" in doc:
                        argo_apps.append({
                            "file": rel,
                            "name": (re.search(r"^\s{2}name:\s*(\S+)", doc, re.M) or [None, None])[1],
                            "repo": (re.search(r"repoURL:\s*(\S+)", doc) or [None, None])[1],
                            "path": (re.search(r"^\s+path:\s*(\S+)", doc, re.M) or [None, None])[1],
                            "namespace": (re.search(r"namespace:\s*(\S+)", doc.split("destination:")[-1]) or [None, None])[1]})
            elif "kind: Kustomization" in txt and "fluxcd" in txt or "kind: HelmRelease" in txt:
                flux.append(rel)
            if "kind: PrometheusRule" in txt or re.search(r"^\s*-?\s*alert:\s*\S+", txt, re.M):
                alert_files.append({"file": rel, "alerts": re.findall(r"alert:\s*(\S+)", txt)[:50]})
            if re.search(r"^kind:\s*(Deployment|StatefulSet|Service|Ingress|CronJob)\s*$", txt, re.M):
                k8s_manifests += 1
        if name.endswith(("_test.go", "_test.py")) or name.startswith("test_") and name.endswith(".py"):
            tests["unit"] += 1
        elif name.endswith(".tftest.hcl") or "terratest" in rel:
            tests["terraform"] += 1
        elif name.endswith((".spec.ts", ".test.ts", ".spec.js", ".test.js")):
            tests["js"] += 1

    tf = [{"dir": d, "root": v["root"], "backend": v["backend"], "resources": sum(v["resources"].values()),
           "resource_types": dict(v["resources"].most_common(15)), "modules": sorted(set(v["modules"]))[:20]}
          for d, v in sorted(tf_dirs.items())]
    return {"terraform": tf, "helm_charts": charts, "argocd_apps": argo_apps, "flux_files": flux[:50],
            "dockerfiles": dockerfiles[:50], "ci": ci, "alert_rules": alert_files[:50],
            "k8s_manifest_files": k8s_manifests, "tests": dict(tests), "codeowners": codeowners,
            "has_readme": any((path / n).exists() for n in ("README.md", "README.rst", "README"))}


def git_info(path: Path) -> dict:
    def g(*a):
        rc, out, _ = sh(["git", "-C", str(path), *a], timeout=30)
        return out.strip() if rc == 0 else None
    last = g("log", "-1", "--format=%cI")
    authors = g("shortlog", "-sne", "--since=90.days", "HEAD")
    return {"branch": g("rev-parse", "--abbrev-ref", "HEAD"), "remote": g("remote", "get-url", "origin"),
            "last_commit": last, "dirty": bool(g("status", "--porcelain")),
            "authors_90d": len(authors.splitlines()) if authors else 0}


def pr_info(slug: str, E: list) -> dict:
    def _gh():
        rc, out, err = sh(["gh", "pr", "list", "-R", slug, "--state", "open", "--limit", "100", "--json",
                            "number,title,author,createdAt,isDraft,reviewDecision,statusCheckRollup,headRefName"],
                           timeout=60)
        if rc:
            raise RuntimeError(err[:200])
        return json.loads(out or "[]")
    prs = safe(E, f"gh pr list {slug}", _gh, None)
    if prs is None:
        return {}
    now = utc_now()
    out = []
    for pr in prs:
        checks = pr.get("statusCheckRollup") or []
        failing = [c.get("name") or c.get("context") for c in checks
                   if (c.get("conclusion") or c.get("state") or "").upper() in {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED"}]
        age = (now - dt.datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00"))).days
        out.append({"number": pr["number"], "title": pr["title"][:90], "author": (pr.get("author") or {}).get("login"),
                    "age_days": age, "draft": pr.get("isDraft"), "review": pr.get("reviewDecision"),
                    "failing_checks": failing[:5]})
    return {"open": len(out), "stale_7d": sum(1 for x in out if x["age_days"] > 7 and not x["draft"]),
            "failing": sum(1 for x in out if x["failing_checks"]), "items": out[:30]}


def slug_of(remote: str | None) -> str | None:
    if not remote:
        return None
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+)", remote)
    return m.group(1) if m else None


def summarize(s: dict) -> list[str]:
    lines = [f"repos: {len(s['repos'])} scanned in {s['workspace']}"]
    for r in s["repos"]:
        tf_roots = sum(1 for t in r["scan"]["terraform"] if t["root"])
        pr = r.get("prs") or {}
        lines.append(f"  {r['name']}: tf-roots={tf_roots} charts={len(r['scan']['helm_charts'])} "
                     f"argo={len(r['scan']['argocd_apps'])} ci={len(r['scan']['ci'])} tests={r['scan']['tests'] or '–'}"
                     + (f" PRs open={pr.get('open')} stale={pr.get('stale_7d')} failing={pr.get('failing')}" if pr else ""))
    for m in s["missing"]:
        lines.append(f"  ! configured but not cloned: {m} (run `pb repos sync`)")
    return lines


def run_collector(p: Project, args) -> list[str]:
    ws = p.workspace
    configured = {r["name"]: r for r in (p.cfg("git", "repos", default=[]) or []) if r.get("name")}
    dirs = sorted(d for d in ws.iterdir() if (d / ".git").exists()) if ws.is_dir() else []
    E: list[str] = []
    repos = []
    use_gh = which("gh") and p.cfg("git", "provider", default="github") == "github" and not getattr(args, "no_prs", False)
    for d in dirs:
        info = git_info(d)
        entry = {"name": d.name, "role": configured.get(d.name, {}).get("role"), "git": info, "scan": scan_repo(d)}
        if use_gh and (slug := slug_of(info.get("remote"))):
            entry["prs"] = pr_info(slug, E)
        repos.append(entry)
    snap = {"kind": "repos", "workspace": str(ws), "repos": repos,
            "missing": sorted(set(configured) - {d.name for d in dirs}), "errors": E}
    path = write_snapshot(p, "repos", p.name, snap)
    return summarize(snap) + [f"  saved {path.name}"]


run = run_collector  # noqa: F811
