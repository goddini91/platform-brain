"""Pull-request automation: build a review context bundle and publish the review.

  pb pr context [PATH] [--base origin/main] [--task T-042] [--plan plan.json] [--out FILE]
      Collects diff stats, linked task, affected catalog services, architecture principles,
      risk flags, `pb check` results and terraform plan risk into ONE compact markdown file
      for the reviewer (Claude in CI or locally). Full diff goes to /tmp/pb/pr.diff.

  pb pr publish --pr N [--repo owner/name] [--dir /tmp/pb] [--dry-run]
      Reads pr-description.md, pr-review.md, pr-verdict.json written by the reviewer and:
      updates the PR body between pb markers (author's own text is kept), posts ONE review
      comment (never approves), sets a verdict label, writes the GitHub step summary.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import checks, tfplan
from .core import Project, TMP, run, tmp_path, which
from .servicemap import load_services

TASK_RE = re.compile(r"\bT-(\d{2,5})\b", re.I)
TICKET_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b")
RISK_PATTERNS = [
    (r"(^|/)(iam|policies?)/|\biam\b.*\.tf$|aws_iam_", "IAM / permissions"),
    (r"security[_-]?group|\bsg\b|network[_-]?acl|firewall|waf", "network exposure"),
    (r"\.github/workflows/|\.gitlab-ci|Jenkinsfile|buildspec", "CI/CD pipeline"),
    (r"(^|/)Dockerfile|\.Dockerfile$", "container image"),
    (r"auth|login|session|token|jwt|oauth|saml|password|crypto|secret", "auth / secrets handling"),
    (r"migrations?/|\.sql$|schema", "database schema"),
    (r"(^|/)(charts?|helm)/|values.*\.ya?ml$|kustomiz", "deployment config"),
    (r"\.tf$|\.tfvars$|\.hcl$", "infrastructure (terraform)"),
    (r"rbac|clusterrole|rolebinding|serviceaccount|psp|networkpolicy", "kubernetes access/network"),
]
START, END = "<!-- pb:summary:start -->", "<!-- pb:summary:end -->"


def git(repo: Path, *args) -> str:
    rc, out, _ = run(["git", "-C", str(repo), *args], timeout=120)
    return out if rc == 0 else ""


def repo_name(repo: Path) -> str:
    remote = git(repo, "remote", "get-url", "origin").strip()
    m = re.search(r"[:/]([^/]+?)(\.git)?$", remote)
    return m.group(1) if m else repo.name


def find_task(p: Project | None, texts: list[str], explicit: str | None) -> tuple[str | None, str]:
    tid = explicit
    if not tid:
        for t in texts:
            if (m := TASK_RE.search(t or "")):
                tid = f"T-{int(m.group(1)):03d}"
                break
    if not tid or not p:
        return tid, ""
    for d in (p.tasks_dir, p.done_dir):
        hits = sorted(d.glob(f"{tid.upper()}-*.md")) if d.is_dir() else []
        if hits:
            txt = re.sub(r"<!--.*?-->", "", hits[0].read_text(encoding="utf-8"), flags=re.S)
            keep = []
            for sec in ("Goal", "Context", "Next", "Findings / gotchas"):
                m = re.search(rf"## {re.escape(sec)}\n(.*?)(\n## |\Z)", txt, re.S)
                if m and m.group(1).strip():
                    body = "\n".join(m.group(1).strip().splitlines()[:15])
                    keep.append(f"**{sec}:**\n{body}")
            title = (re.search(r"^title:\s*(.*)$", txt, re.M) or [None, ""])[1]
            return tid, f"{tid} – {title}\n\n" + "\n\n".join(keep)
    return tid, f"{tid} – not found in the project's work/tasks (closed or wrong id?)"


def affected_services(p: Project | None, repo: str, files: list[str]) -> list[dict]:
    if not p:
        return []
    out = []
    for name, s in load_services(p).items():
        r = s.get("repo") or {}
        iac = r.get("iac") or ""
        iac_repo, _, iac_path = iac.partition(":")
        hit = r.get("app") == repo or (iac_repo == repo and any(f.startswith(iac_path.rstrip("/")) for f in files)) \
            or any(repo in (img or "") for img in (s.get("runtime") or {}).get("images", []) or [])
        if hit:
            out.append({k: s.get(k) for k in ("name", "tier", "criticality", "data_classification", "owner")} |
                       {"slo": (s.get("observability") or {}).get("slo"), "depends_on": s.get("depends_on") or []})
    return out


def principles(p: Project | None) -> list[str]:
    if not p:
        return []
    f = p.knowledge / "architecture" / "principles.md"
    if not f.exists():
        return []
    return [re.sub(r"\*\*", "", ln).strip() for ln in f.read_text(encoding="utf-8").splitlines() if re.match(r"^\d+\.", ln)][:15]


def build_context(p: Project | None, repo: Path, base: str, task: str | None, plan: str | None,
                  with_checks: bool = True) -> tuple[str, dict]:
    name = repo_name(repo)
    mb = git(repo, "merge-base", base, "HEAD").strip() or base
    numstat = [ln.split("\t") for ln in git(repo, "diff", "--numstat", f"{mb}...HEAD").splitlines() if ln.count("\t") == 2]
    files = [f for _a, _d, f in numstat]
    added = sum(int(a) for a, _d, _f in numstat if a.isdigit())
    deleted = sum(int(d) for _a, d, _f in numstat if d.isdigit())
    commits = git(repo, "log", "--format=%s", f"{mb}..HEAD").splitlines()[:30]
    branch = os.environ.get("GITHUB_HEAD_REF") or git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    pr_title, pr_body = os.environ.get("PR_TITLE", ""), os.environ.get("PR_BODY", "")
    diff = git(repo, "diff", "--unified=3", f"{mb}...HEAD")
    diff_path = tmp_path("pr.diff")
    diff_path.write_text(diff, encoding="utf-8")

    tid, task_md = find_task(p, [branch, pr_title, pr_body, *commits], task)
    tickets = sorted({t for t in TICKET_RE.findall(" ".join([branch, pr_title, pr_body, *commits])) if not t.startswith("T-")})
    services = affected_services(p, name, files)
    flags = sorted({label for f in files for pat, label in RISK_PATTERNS if re.search(pat, f, re.I)})

    check_rows, check_report = [], None
    if with_checks:
        disabled = set((p.cfg("checks", "disabled", default=[]) if p else []) or [])
        check_rows, meta = checks.run_checks(repo, base, False, disabled)
        check_report = tmp_path("check.md")
        check_report.write_text(checks.report(check_rows, meta, repo, base), encoding="utf-8")
    plan_res = None
    if plan and Path(plan).exists():
        plan_res = tfplan.analyze(json.loads(Path(plan).read_text()))

    L = [f"# PR review context – {name}", "",
         f"- Branch `{branch}` → `{base}` · {len(files)} files, +{added}/−{deleted} · {len(commits)} commits",
         f"- Title: {pr_title or '(local run)'}",
         f"- Full diff: `{diff_path}` (read only the parts you need)", ""]
    L += ["## Linked task", task_md or ("No task id found (expected T-NNN in branch, title, body or commits)."
                                        " Flag this in the review."), ""]
    if tickets:
        L.append(f"External tickets mentioned: {', '.join(tickets)}\n")
    L += ["## Author's description", (pr_body.strip()[:1500] if pr_body.strip() else "(empty)"), ""]
    L += ["## Changed files"] + [f"- `{f}` (+{a}/−{d})" for a, d, f in numstat[:60]]
    if len(numstat) > 60:
        L.append(f"- … {len(numstat) - 60} more")
    L += ["", "## Risk flags (by path)"] + ([f"- {x}" for x in flags] or ["- none"])
    L += ["", "## Affected services (catalog)"]
    L += [f"- {s['name']}: tier {s['tier'] or '?'}, {s['criticality'] or '?'} criticality, data {s['data_classification'] or '?'}, "
          f"owner {s['owner'] or '?'}, SLO {s['slo'] or 'none'}, depends on {s['depends_on'] or '–'}" for s in services] \
        or ["- none matched (repo not in catalog?)"]
    pr_ = principles(p)
    if pr_:
        L += ["", "## Architecture principles to check against"] + [f"- {x}" for x in pr_]
    if p and (p.knowledge / "architecture" / "threat-model.md").exists():
        L.append(f"\nThreat model: `{p.knowledge / 'architecture' / 'threat-model.md'}`")
    L += ["", "## Automated checks"]
    if check_rows:
        L += [f"- {r['status']}: {r['check']} `{r['target']}`" + (f" – {r['detail']}" if r["status"] == "skipped" else "")
              for r in check_rows]
        L.append(f"- Failures with output: `{check_report}`")
    else:
        L.append("- nothing applicable" if with_checks else "- not run")
    if plan_res:
        L += ["", "## Terraform plan risk", f"- {plan_res['by_action']} · risk {plan_res['by_risk']}"]
        L += [f"- {r['risk'].upper()} {r['action']} `{r['address']}` – {r['why']}"
              for r in plan_res["changes"] if r["risk"] in ("critical", "high")][:15]
    meta = {"repo": name, "task": tid, "files": len(files), "added": added, "deleted": deleted,
            "flags": flags, "services": [s["name"] for s in services],
            "checks_failed": sum(1 for r in check_rows if r["status"] == "fail"),
            "plan_risk": plan_res["by_risk"] if plan_res else None}
    return "\n".join(L) + "\n", meta


def merge_body(old: str, summary: str) -> str:
    block = f"{START}\n{summary.strip()}\n{END}"
    if START in old and END in old:
        return re.sub(re.escape(START) + r".*?" + re.escape(END), lambda _m: block, old, flags=re.S)
    rest = old.strip()
    return block + ("\n\n---\n**Author notes**\n\n" + rest if rest else "") + "\n"


VERDICT_LABEL = {"approve": ("pb:looks-good", "0e8a16"), "changes": ("pb:changes-suggested", "d93f0b"),
                 "discuss": ("pb:needs-discussion", "fbca04")}


def publish(pr: str, repo: str | None, d: Path, dry: bool) -> int:
    desc, review, verdict_f = d / "pr-description.md", d / "pr-review.md", d / "pr-verdict.json"
    missing = [f.name for f in (desc, review, verdict_f) if not f.exists()]
    if missing:
        print(f"missing reviewer outputs in {d}: {', '.join(missing)}")
        return 2
    verdict = json.loads(verdict_f.read_text())
    v = verdict.get("verdict", "discuss")
    R = ["-R", repo] if repo else []
    rc, out, err = run(["gh", "pr", "view", pr, *R, "--json", "body"], timeout=60) if not dry else (0, '{"body": ""}', "")
    if rc:
        print(f"gh pr view failed: {err[:200]}")
        return 2
    body = merge_body(json.loads(out).get("body") or "", desc.read_text())
    label, color = VERDICT_LABEL.get(v, VERDICT_LABEL["discuss"])
    steps = [
        ["gh", "pr", "edit", pr, *R, "--body-file", str(d / "pr-body.merged.md")],
        ["gh", "label", "create", label, *R, "--color", color, "--force"],
        ["gh", "pr", "edit", pr, *R, "--remove-label", ",".join(l for l, _c in VERDICT_LABEL.values() if l != label)],
        ["gh", "pr", "edit", pr, *R, "--add-label", label],
        ["gh", "pr", "review", pr, *R, "--comment", "--body-file", str(review)],
    ]
    (d / "pr-body.merged.md").write_text(body, encoding="utf-8")
    for cmd in steps:
        if dry:
            print("DRY:", " ".join(cmd))
            continue
        rc, _o, err = run(cmd, timeout=60)
        if rc and "remove-label" not in cmd:
            print(f"failed: {' '.join(cmd[:4])}: {err.strip()[:200]}")
    if (summ := os.environ.get("GITHUB_STEP_SUMMARY")):
        with open(summ, "a", encoding="utf-8") as fh:
            fh.write(review.read_text() + "\n")
    print(f"published: verdict={v} label={label}")
    return 0


def register(sub):
    pr = sub.add_parser("pr", help="PR review context and publishing")
    ps = pr.add_subparsers(dest="action", required=True)
    c = ps.add_parser("context")
    c.add_argument("path", nargs="?", default=".")
    c.add_argument("--base")
    c.add_argument("--task")
    c.add_argument("--plan", help="terraform plan JSON to include")
    c.add_argument("--no-checks", action="store_true")
    c.add_argument("--out", default=str(TMP / "pr-context.md"))
    s = ps.add_parser("publish")
    s.add_argument("--pr", required=True)
    s.add_argument("--repo")
    s.add_argument("--dir", default=str(TMP))
    s.add_argument("--dry-run", action="store_true")
    pr.set_defaults(func=main, needs_project=False)


def main(a, p: Project | None = None) -> int:
    if a.action == "context":
        rc, top, _ = run(["git", "-C", a.path, "rev-parse", "--show-toplevel"])
        if rc:
            print("not a git repository")
            return 2
        base = a.base or (p.cfg("checks", "base_branch") if p else None) or "origin/main"
        md, meta = build_context(p, Path(top.strip()), base, a.task, a.plan, not a.no_checks)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(md, encoding="utf-8")
        tmp_path("pr-meta.json").write_text(json.dumps(meta, indent=1))
        print(f"context: {a.out} ({len(md.splitlines())} lines) · task={meta['task']} · services={meta['services']} · "
              f"flags={meta['flags']} · checks failed={meta['checks_failed']}")
        return 0
    if not which("gh") and not a.dry_run:
        print("gh CLI required")
        return 2
    return publish(a.pr, a.repo, Path(a.dir), a.dry_run)
