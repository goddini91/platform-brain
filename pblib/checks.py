"""PR checks: run the right linters/scanners/tests for what changed. Same command locally and in CI.

  pb check [PATH] [--base origin/main] [--all] [--report out.md]

Detects changed files vs base (plus uncommitted), groups them by stack and runs every
applicable check whose tool is installed. Missing tools are reported as skipped.
Exit code 1 if any check failed – usable as a CI gate.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .core import run, tmp_path, utc_stamp, which

TAIL = 25


@dataclass
class Check:
    name: str
    tool: str
    targets: Callable[[dict], list]          # groups -> list of targets
    cmd: Callable[[object, dict], list[str]]  # (target, ctx) -> argv
    cwd: Callable[[object], Path | None] = lambda t: None
    ok_codes: tuple = (0,)


def changed_files(repo: Path, base: str | None, all_files: bool) -> list[Path]:
    if all_files:
        rc, out, _ = run(["git", "-C", str(repo), "ls-files"])
        return [repo / f for f in out.splitlines() if f]
    files: set[str] = set()
    if base:
        rc, out, err = run(["git", "-C", str(repo), "diff", "--name-only", "--diff-filter=ACMR", f"{base}...HEAD"])
        if rc == 0:
            files |= set(out.split())
        else:
            print(f"warning: cannot diff against {base}: {err.strip()[:120]} – using uncommitted changes only")
    for args in (["diff", "--name-only", "--diff-filter=ACMR"], ["diff", "--name-only", "--cached", "--diff-filter=ACMR"],
                 ["ls-files", "--others", "--exclude-standard"]):
        files |= set(run(["git", "-C", str(repo), *args])[1].split())
    return [repo / f for f in sorted(files) if (repo / f).exists()]


def group(files: list[Path], repo: Path) -> dict:
    g: dict = {k: set() for k in ("tf_dirs", "charts", "k8s", "yaml", "docker", "shell", "python", "go_mods",
                                  "workflows", "all")}
    for f in files:
        rel = f.relative_to(repo)
        g["all"].add(f)
        if f.suffix in (".tf", ".tfvars") or f.name.endswith(".tftest.hcl"):
            g["tf_dirs"].add(f.parent)
        if f.suffix in (".yaml", ".yml"):
            if str(rel).startswith(".github/workflows/"):
                g["workflows"].add(f)
            chart = next((p for p in [f.parent, *f.parents] if (p / "Chart.yaml").exists() and repo in [p, *p.parents]), None)
            if chart:
                g["charts"].add(chart)
            else:
                g["yaml"].add(f)
                try:
                    if re.search(r"^apiVersion:\s*\S+", f.read_text(errors="ignore"), re.M) and \
                            re.search(r"^kind:\s*\S+", f.read_text(errors="ignore"), re.M):
                        g["k8s"].add(f)
                except OSError:
                    pass
        if f.name.startswith("Dockerfile") or f.suffix == ".Dockerfile":
            g["docker"].add(f)
        if f.suffix in (".sh", ".bash"):
            g["shell"].add(f)
        if f.suffix == ".py":
            g["python"].add(f)
        if f.suffix == ".go":
            mod = next((p for p in [f.parent, *f.parents] if (p / "go.mod").exists()), None)
            if mod:
                g["go_mods"].add(mod)
    return {k: sorted(v) for k, v in g.items()}


def has_pytests(repo: Path) -> bool:
    return any(repo.glob("tests/test_*.py")) or any(repo.glob("**/test_*.py"))


CHECKS = [
    Check("terraform-fmt", "terraform", lambda g: g["tf_dirs"],
          lambda t, c: ["terraform", "fmt", "-check", "-diff", "-no-color", str(t)]),
    Check("terraform-validate", "terraform", lambda g: g["tf_dirs"],
          lambda t, c: ["sh", "-c", "terraform init -backend=false -input=false -no-color >/dev/null && "
                                    "terraform validate -no-color"], cwd=lambda t: t),
    Check("tflint", "tflint", lambda g: g["tf_dirs"], lambda t, c: ["tflint", "--chdir", str(t), "--no-color"]),
    Check("trivy-config", "trivy", lambda g: g["tf_dirs"] + g["charts"] + sorted({f.parent for f in g["k8s"] + g["docker"]}),
          lambda t, c: ["trivy", "config", "--quiet", "--exit-code", "1", "--severity", "HIGH,CRITICAL", str(t)]),
    Check("checkov", "checkov", lambda g: g["tf_dirs"],
          lambda t, c: ["checkov", "-d", str(t), "--quiet", "--compact", "--framework", "terraform"]),
    Check("helm-lint", "helm", lambda g: g["charts"], lambda t, c: ["helm", "lint", str(t)]),
    Check("kubeconform", "kubeconform", lambda g: [g["k8s"]] if g["k8s"] else [],
          lambda t, c: ["kubeconform", "-summary", "-ignore-missing-schemas", *map(str, t)]),
    Check("yamllint", "yamllint", lambda g: [g["yaml"] + g["workflows"]] if (g["yaml"] or g["workflows"]) else [],
          lambda t, c: ["yamllint", "-f", "parsable", "-d", "{extends: relaxed, rules: {line-length: disable}}", *map(str, t)]),
    Check("actionlint", "actionlint", lambda g: [g["workflows"]] if g["workflows"] else [],
          lambda t, c: ["actionlint", *map(str, t)]),
    Check("hadolint", "hadolint", lambda g: g["docker"], lambda t, c: ["hadolint", str(t)]),
    Check("shellcheck", "shellcheck", lambda g: [g["shell"]] if g["shell"] else [],
          lambda t, c: ["shellcheck", *map(str, t)]),
    Check("ruff", "ruff", lambda g: [g["python"]] if g["python"] else [], lambda t, c: ["ruff", "check", *map(str, t)]),
    Check("pytest", "pytest", lambda g: ["tests"] if g["python"] else [],
          lambda t, c: ["pytest", "-q", "-x"], cwd=lambda t: None, ok_codes=(0, 5)),
    Check("go-test", "go", lambda g: g["go_mods"], lambda t, c: ["go", "test", "./..."], cwd=lambda t: t),
    Check("gitleaks", "gitleaks", lambda g: ["repo"] if g["all"] else [],
          lambda t, c: (["gitleaks", "detect", "--no-banner", "--redact", "--source", str(c["repo"]),
                         "--log-opts", f"{c['base']}..HEAD"] if c["base"] and not c["all"] else
                        ["gitleaks", "detect", "--no-banner", "--redact", "--no-git", "--source", str(c["repo"])])),
]


def run_checks(repo: Path, base: str | None, all_files: bool, disabled: set[str]) -> tuple[list[dict], dict]:
    files = changed_files(repo, base, all_files)
    groups = group(files, repo)
    ctx = {"repo": repo, "base": base, "all": all_files}
    results = []
    for chk in CHECKS:
        if chk.name in disabled:
            continue
        targets = chk.targets(groups)
        if chk.name == "pytest" and not has_pytests(repo):
            targets = []
        if not targets:
            continue
        if not which(chk.tool):
            results.append({"check": chk.name, "target": f"{len(targets)} target(s)", "status": "skipped",
                            "detail": f"{chk.tool} not installed"})
            continue
        for t in targets:
            label = (f"{len(t)} files" if isinstance(t, list) else
                     (str(Path(t).relative_to(repo)) if isinstance(t, Path) and repo in [Path(t), *Path(t).parents] else str(t)))
            rc, out, err = run(chk.cmd(t, ctx), cwd=chk.cwd(t) or repo, timeout=900)
            text = (out + ("\n" + err if err.strip() else "")).strip()
            results.append({"check": chk.name, "target": label or ".",
                            "status": "pass" if rc in chk.ok_codes else "fail",
                            "detail": "\n".join(text.splitlines()[-TAIL:]) if rc not in chk.ok_codes else ""})
    return results, {"files": len(files), **{k: len(v) for k, v in groups.items() if k != "all" and v}}


def report(results: list[dict], meta: dict, repo: Path, base: str | None) -> str:
    icon = {"pass": "✅", "fail": "❌", "skipped": "⏭️"}
    lines = [f"# pb check – {repo.name}", "", f"- Base: `{base or 'uncommitted only'}` · changed files: {meta['files']} · "
             f"groups: {', '.join(f'{k}={v}' for k, v in meta.items() if k != 'files') or '–'}", "",
             "| check | target | result |", "|---|---|---|"]
    lines += [f"| {r['check']} | `{r['target']}` | {icon[r['status']]} {r['status']}"
              f"{' – ' + r['detail'] if r['status'] == 'skipped' else ''} |" for r in results]
    for r in results:
        if r["status"] == "fail":
            lines += ["", f"### ❌ {r['check']} – `{r['target']}`", "```", r["detail"] or "(no output)", "```"]
    return "\n".join(lines) + "\n"


def register(sub):
    c = sub.add_parser("check", help="run PR checks for changed files (lint, validate, scan, test)")
    c.add_argument("path", nargs="?", default=".")
    c.add_argument("--base", help="base ref (default: checks.base_branch or origin/main)")
    c.add_argument("--all", action="store_true", help="check all tracked files")
    c.add_argument("--report", help="write markdown report here (default /tmp/pb/check-*.md)")
    c.set_defaults(func=main, needs_project=False)


def main(a, p=None) -> int:
    rc, top, _ = run(["git", "-C", a.path, "rev-parse", "--show-toplevel"])
    if rc:
        print("not a git repository")
        return 2
    repo = Path(top.strip())
    base = a.base or (p.cfg("checks", "base_branch") if p else None) or "origin/main"
    disabled = set((p.cfg("checks", "disabled", default=[]) if p else []) or [])
    results, meta = run_checks(repo, base, a.all, disabled)
    md = report(results, meta, repo, base)
    out = Path(a.report) if a.report else tmp_path(f"check-{repo.name}-{utc_stamp()}.md")
    out.write_text(md, encoding="utf-8")
    if not results:
        print(f"nothing to check ({meta['files']} changed files)")
        return 0
    for r in results:
        print(f"{r['status']:<8} {r['check']:<20} {r['target']}" + (f"  ({r['detail']})" if r["status"] == "skipped" else ""))
    failed = [r for r in results if r["status"] == "fail"]
    print(f"\n{len(failed)} failed, {sum(r['status'] == 'pass' for r in results)} passed, "
          f"{sum(r['status'] == 'skipped' for r in results)} skipped – report: {out}")
    return 1 if failed else 0
