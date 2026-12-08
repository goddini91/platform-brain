"""Repositories of a project: sync local clones, show status and open PRs.

  pb repos sync [--discover]   clone missing / fast-forward clean default branches (local only, never pushes)
  pb repos status              branch, dirty, ahead/behind, last commit, open PRs
"""
from __future__ import annotations

import json

from .core import Project, run, which


def configured_repos(p: Project, discover: bool) -> list[dict]:
    repos = list(p.cfg("git", "repos", default=[]) or [])
    org = p.cfg("git", "org")
    if (discover or not repos) and org and which("gh"):
        rc, out, err = run(["gh", "repo", "list", org, "--limit", "300", "--no-archived",
                            "--json", "name,sshUrl,url,isArchived"], timeout=120)
        if rc == 0:
            known = {r["name"] for r in repos}
            for r in json.loads(out or "[]"):
                if r["name"] not in known:
                    repos.append({"name": r["name"], "url": r.get("sshUrl") or r.get("url"), "role": None,
                                  "_discovered": True})
        else:
            print(f"  gh repo list {org} failed: {err.strip()[:200]}")
    return repos


def sync(p: Project, discover: bool) -> list[str]:
    ws = p.workspace
    ws.mkdir(parents=True, exist_ok=True)
    out = []
    for r in configured_repos(p, discover):
        dest = ws / r["name"]
        if not (dest / ".git").exists():
            if not r.get("url"):
                out.append(f"  {r['name']}: no url")
                continue
            rc, _, err = run(["git", "clone", "--filter=blob:none", r["url"], str(dest)], timeout=900)
            out.append(f"  {r['name']}: {'cloned' if rc == 0 else 'clone FAILED ' + err.strip()[:150]}")
            continue
        run(["git", "-C", str(dest), "fetch", "--prune", "--quiet"], timeout=300)
        rc, branch, _ = run(["git", "-C", str(dest), "rev-parse", "--abbrev-ref", "HEAD"])
        rc2, default, _ = run(["git", "-C", str(dest), "rev-parse", "--abbrev-ref", "origin/HEAD"])
        default = default.strip().replace("origin/", "") if rc2 == 0 else None
        _, dirty, _ = run(["git", "-C", str(dest), "status", "--porcelain"])
        if branch.strip() == default and not dirty.strip():
            rc, _, err = run(["git", "-C", str(dest), "merge", "--ff-only", "--quiet", f"origin/{default}"])
            out.append(f"  {r['name']}: {'up to date' if rc == 0 else 'ff failed ' + err.strip()[:100]}")
        else:
            out.append(f"  {r['name']}: fetched only (on {branch.strip()}{', dirty' if dirty.strip() else ''})")
    return out or ["  no repos configured (git.repos or git.org in project.yaml)"]


def status(p: Project) -> list[str]:
    ws = p.workspace
    if not ws.is_dir():
        return ["no workspace yet – `pb repos sync`"]
    lines = [f"{'repo':<28}{'branch':<22}{'dirty':<6}{'↑/↓':<8}{'last commit':<12}PRs"]
    for d in sorted(x for x in ws.iterdir() if (x / ".git").exists()):
        g = lambda *a: run(["git", "-C", str(d), *a])[1].strip()  # noqa: E731
        branch = g("rev-parse", "--abbrev-ref", "HEAD")
        ab = g("rev-list", "--left-right", "--count", f"HEAD...@{{u}}") or "- -"
        ahead, behind = (ab.split() + ["-", "-"])[:2]
        last = g("log", "-1", "--format=%cr")
        prs = ""
        remote = g("remote", "get-url", "origin")
        if which("gh") and "github.com" in remote:
            rc, out, _ = run(["gh", "pr", "list", "-R", remote, "--state", "open", "--json", "number,isDraft"], timeout=60)
            if rc == 0:
                items = json.loads(out or "[]")
                prs = f"{len(items)} open"
        lines.append(f"{d.name[:27]:<28}{branch[:21]:<22}{'yes' if g('status', '--porcelain') else '':<6}"
                     f"{ahead + '/' + behind:<8}{last[:11]:<12}{prs}")
    return lines


def register(sub):
    r = sub.add_parser("repos", help="sync clones and show repo/PR status")
    rs = r.add_subparsers(dest="action", required=True)
    s = rs.add_parser("sync"); s.add_argument("--discover", action="store_true", help="add all org repos via gh")
    rs.add_parser("status")
    r.set_defaults(func=main)


def main(a, p: Project) -> int:
    print(f"workspace: {p.workspace}")
    print("\n".join(sync(p, a.discover) if a.action == "sync" else status(p)))
    return 0
