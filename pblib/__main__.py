"""pb – single entry point for the platform-brain framework.

  pb info | doctor
  pb snapshot [--only aws,k8s,...]      run collectors, then rebuild state/SUMMARY.md
  pb collect <aws|k8s|cloudtrail|repos|monitoring|security|slo|business>
  pb summary | slo | metrics
  pb map draft | map build [--create-tasks]
  pb task new|list|next|show|start|block|log|close
  pb repos sync|status
  pb check [path]          PR checks for changed files
  pb tfplan plan.json      terraform plan risk review
  pb triage <service>      incident triage (read-only)
  pb pr context | pr publish --pr N    automated PR review (context bundle, publish review)
"""
from __future__ import annotations

import argparse
import sys

from . import checks, gitops, pr, servicemap, slo, summary, tasks, tfplan, triage, __version__
from .collectors import aws, cloudtrail, k8s, monitoring, repos, security
from .core import Project, load_project, prometheus_for, run, safe, which

COLLECTORS = {"aws": aws.run, "k8s": k8s.run, "cloudtrail": cloudtrail.run, "repos": repos.run,
              "monitoring": monitoring.run, "security": security.run, "slo": slo.run_slo,
              "business": slo.run_business}
DEFAULT_ORDER = ["aws", "k8s", "cloudtrail", "repos", "monitoring", "security", "slo", "business"]


def cmd_snapshot(a, p: Project) -> int:
    only = [x.strip() for x in a.only.split(",")] if a.only else DEFAULT_ORDER
    skip = {x.strip() for x in (a.skip or "").split(",") if x.strip()}
    for name in only:
        if name in skip:
            continue
        if name not in COLLECTORS:
            print(f"unknown collector {name}")
            continue
        print(f"== {name}")
        for line in safe(errs := [], name, lambda n=name: COLLECTORS[n](p, a), []):
            print(line)
        for e in errs:
            print(f"  collector crashed: {e}")
    path, n = summary.build(p, a.keep)
    print(f"== summary: {path} ({n} attention items)")
    return 0


def cmd_collect(a, p: Project) -> int:
    for line in COLLECTORS[a.collector](p, a):
        print(line)
    return 0


def cmd_info(_a, p: Project) -> int:
    accts = p.cfg("aws", "accounts", default=[]) or []
    ctxs = p.cfg("kubernetes", "contexts", default=[]) or []
    c = tasks.counts(p)
    print(f"project: {p.name} – {p.cfg('description', default='')}\nroot: {p.dir}\nframework: {__version__}\n"
          f"aws: {', '.join(str(x.get('name')) for x in accts) or '–'}\n"
          f"kube contexts: {', '.join(str(x.get('name')) for x in ctxs) or '–'}\n"
          f"repos configured: {len(p.cfg('git', 'repos', default=[]) or [])} · workspace: {p.workspace}\n"
          f"prometheus: {p.cfg('monitoring', 'prometheus', 'url') or '–'}\n"
          f"tasks: {c}")
    return 0


def cmd_doctor(_a, p: Project) -> int:
    rows = []

    def add(area, status, detail):
        rows.append((area, status, detail))

    try:
        import boto3  # noqa: F401
        add("python", "ok", "pyyaml + boto3")
    except ImportError:
        add("python", "warn", "boto3 missing – pip install -r requirements.txt (AWS collectors disabled)")
        boto3 = None
    for tool, why in [("kubectl", "k8s collector, triage"), ("helm", "helm releases"), ("git", "repos"),
                      ("gh", "PR data, repo discovery"), ("terraform", "pb check, pb tfplan"), ("jq", "snapshot drill-down"),
                      ("trivy", "IaC/container scan"), ("checkov", "IaC policy scan"), ("gitleaks", "secret scan"),
                      ("tflint", "terraform lint"), ("kubeconform", "manifest validation"), ("yamllint", "yaml lint")]:
        add(f"tool {tool}", "ok" if which(tool) else ("fail" if tool in ("git",) else "warn"),
            "installed" if which(tool) else f"missing – {why}")
    if boto3:
        for acct in p.cfg("aws", "accounts", default=[]) or []:
            E = []
            sess = boto3.Session(profile_name=acct["profile"]) if acct.get("profile") else boto3.Session()
            ident = safe(E, "sts", lambda s=sess: s.client("sts").get_caller_identity(), {})
            add(f"aws {acct.get('name')}", "ok" if ident else "fail",
                ident.get("Arn", "") if ident else (E[0][:120] if E else "no credentials"))
    if which("kubectl"):
        kc = ["--kubeconfig", str(p.dir / p.cfg("kubernetes", "kubeconfig"))] if p.cfg("kubernetes", "kubeconfig") else []
        for c in p.cfg("kubernetes", "contexts", default=[]) or []:
            ctx = c.get("context") or c.get("name")
            if not ctx:
                add(f"k8s {c.get('name')}", "fail", "context not set in project.yaml")
                continue
            rc, _, err = run(["kubectl", *kc, "--context", ctx, "auth", "can-i", "list", "pods", "-A"], timeout=30)
            add(f"k8s {c.get('name')}", "ok" if rc == 0 else "fail", "can list pods" if rc == 0 else err.strip()[:120])
    if which("gh"):
        rc, _, err = run(["gh", "auth", "status"], timeout=20)
        add("github", "ok" if rc == 0 else "warn", "authenticated" if rc == 0 else "gh not authenticated (gh auth login)")
    prom = prometheus_for(p)
    if prom:
        E = []
        v = safe(E, "prom", lambda: prom.scalar("vector(1)"), None)
        add("prometheus", "ok" if v == 1 else "fail", prom.url if v == 1 else (E[0][:120] if E else "no answer"))
    else:
        add("prometheus", "warn", "monitoring.prometheus.url not set – SLO/alerts disabled")
    ws = p.workspace
    n = sum(1 for d in ws.iterdir() if (d / ".git").exists()) if ws.is_dir() else 0
    add("workspace", "ok" if n else "warn", f"{n} repos cloned" if n else "no clones – pb repos sync")
    icon = {"ok": "✓", "warn": "!", "fail": "✗"}
    for area, st, detail in rows:
        print(f"{icon[st]} {area:<22} {detail}")
    fails = sum(1 for r in rows if r[1] == "fail")
    print(f"\n{fails} failing, {sum(1 for r in rows if r[1] == 'warn')} warnings")
    return 1 if fails else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pb", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="project overview").set_defaults(func=cmd_info)
    sub.add_parser("doctor", help="check access and tools").set_defaults(func=cmd_doctor)

    def collector_args(x):
        x.add_argument("--account", help="only this aws account (name from project.yaml)")
        x.add_argument("--context", help="only this kube context/cluster name")
        x.add_argument("--days", type=int, help="cloudtrail lookback days")
        x.add_argument("--no-prs", action="store_true", help="repos: skip gh PR lookups")
        x.add_argument("--no-repos", action="store_true", help="security: skip repo scanners")

    s = sub.add_parser("snapshot", help="run collectors and rebuild SUMMARY.md")
    s.add_argument("--only", help=f"comma list from: {','.join(DEFAULT_ORDER)}")
    s.add_argument("--skip", help="comma list to skip")
    s.add_argument("--keep", type=int, default=30)
    collector_args(s)
    s.set_defaults(func=cmd_snapshot)
    c = sub.add_parser("collect", help="run one collector")
    c.add_argument("collector", choices=sorted(COLLECTORS))
    collector_args(c)
    c.set_defaults(func=cmd_collect)

    for mod in (summary, slo, servicemap, tasks, gitops, checks, tfplan, triage, pr):
        mod.register(sub)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    needs = getattr(a, "needs_project", True)
    p = load_project() if needs else safe([], "project", load_project_quiet, None)
    return a.func(a, p) or 0


def load_project_quiet():
    from .core import ROOT, Project as P, load_yaml
    if (ROOT / "project.yaml").exists():
        cfg = load_yaml(ROOT / "project.yaml", {}) or {}
        return P(cfg.get("name") or ROOT.name, ROOT, cfg)
    return None


if __name__ == "__main__":
    sys.exit(main())
