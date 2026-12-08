#!/usr/bin/env python3
"""Keep the template repo generic: fail if it contains project-specific data.

Active only when `.pb-template` exists at the repo root (a project repo deletes it).
Usage: python3 scripts/template_check.py [--staged]
Rules: A project-data paths, B pristine placeholder files, C secrets/ids/emails,
D local denylist `.pb-template-deny` (git-ignored; never printed).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

DATA_DIRS = ("knowledge/services/", "knowledge/adr/", "knowledge/rfc/", "knowledge/runbooks/",
             "knowledge/slo/", "knowledge/architecture/reviews/", "work/tasks/", "work/done/",
             "work/journal/", "state/snapshots/", "workspace/")
GENERATED = {"knowledge/architecture/containers.md", "knowledge/architecture/context.md",
             "knowledge/architecture/coverage.md"}
EMPTY_KEYS = {"profile", "context", "kubeconfig", "org", "url", "token_env", "grafana_url", "role_arn"}
SELF = {"scripts/template_check.py", "tests/test_template_check.py"}
IGNORE = "template-check: ignore"

ACCOUNT_ID = r"(?<!\d)\d{12}(?!\d)"
CONTENT_RULES = [
    (re.compile(r"arn:[\w-]*:[\w-]*:[\w-]*:" + ACCOUNT_ID), "ARN with an AWS account id"),
    (re.compile(ACCOUNT_ID), "12-digit number (AWS account id?)"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "AWS access key id"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), "GitHub token"),
    (re.compile(r"\bxox[abprs]-"), "Slack token"),
]
EMAIL_RE = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
EMAIL_OK = re.compile(r"^(example\.(com|org|net)|users\.noreply\.github\.com)$", re.I)
EMAIL_OK_LOCAL = {"noreply@anthropic.com"}

Violation = tuple[str, int, str]


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=True).stdout


def is_placeholder(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    return base == ".gitkeep" or base.startswith("_TEMPLATE") or base == "0000-template.md"


def check_path(path: str) -> list[Violation]:
    if path in GENERATED:
        return [(path, 0, "generated file – belongs in a project repo")]
    if path.startswith(DATA_DIRS) and not is_placeholder(path):
        return [(path, 0, "project data path – belongs in a project repo")]
    return []


def walk_keys(node, path=""):
    """Yield (key, value) for every mapping entry in a parsed YAML tree."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield str(k), v
            yield from walk_keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk_keys(v)


def check_project_yaml(text: str) -> list[Violation]:
    out: list[Violation] = []
    p = "project.yaml"
    try:
        import yaml
        data = yaml.safe_load(text) or {}
    except ImportError:
        data = None
    if data is not None:
        if data.get("name") != "my-platform":
            out.append((p, 0, "name must stay 'my-platform'"))
        for k in ("description", "owner"):
            if data.get(k):
                out.append((p, 0, f"{k} must be empty"))
        for k, v in walk_keys(data):
            if k in EMPTY_KEYS and v:
                out.append((p, 0, f"{k} must be empty"))
        if (data.get("git") or {}).get("repos"):
            out.append((p, 0, "git.repos must be empty"))
        return out
    # regex fallback (no yaml module)
    for n, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^\s*(?:-\s+)?([\w]+):\s*(.*?)\s*(?:#.*)?$", line)
        if not m or line.lstrip().startswith("#"):
            continue
        k, v = m.group(1), m.group(2).strip("'\"")
        if k == "name" and not line.startswith(" ") and v != "my-platform":
            out.append((p, n, "name must stay 'my-platform'"))
        if k in EMPTY_KEYS | {"description", "owner"} and v:
            out.append((p, n, f"{k} must be empty"))
    if re.search(r"^\s*repos:\s*\[\s*[^\]\s]", text, re.M) or re.search(r"^\s*repos:\s*(#.*)?\n\s+-", text, re.M):
        out.append((p, 0, "git.repos must be empty"))
    return out


def check_pristine(path: str, text: str) -> list[Violation]:
    if path == "project.yaml":
        return check_project_yaml(text)
    if path == "work/NOW.md":
        out = []
        if "YYYY-MM-DD" not in text:
            out.append((path, 0, "NOW.md must keep the YYYY-MM-DD placeholder"))
        for n, line in enumerate(text.splitlines(), 1):
            if re.search(r"\bT-\d{3}\b", line):
                out.append((path, n, "NOW.md must not reference a task id"))
        return out
    if path == "state/SUMMARY.md" and "No snapshots yet" not in text:
        return [(path, 0, "SUMMARY.md must still say 'No snapshots yet'")]
    return []


def email_ok(match: re.Match, line: str) -> bool:
    if line[match.end():match.end() + 1] == ":":  # scp-style git remote, e.g. git@host:org/repo
        return True
    full = match.group(0).lower()
    return full in EMAIL_OK_LOCAL or full.startswith("noreply@") or bool(EMAIL_OK.match(match.group(1)))


def check_content(path: str, text: str, deny: list[str]) -> list[Violation]:
    out: list[Violation] = []
    for n, line in enumerate(text.splitlines(), 1):
        if IGNORE in line:
            continue
        for rx, why in CONTENT_RULES:
            if rx.search(line):
                out.append((path, n, why))
                break
        if any(not email_ok(m, line) for m in EMAIL_RE.finditer(line)):
            out.append((path, n, "email address"))
        low = line.lower()
        if any(t in low for t in deny):
            out.append((path, n, "matches a term from .pb-template-deny"))
    return out


def read_files(root: Path, staged: bool) -> dict[str, str | None]:
    if staged:
        names = git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0")
    else:
        names = git(root, "ls-files", "-z").split("\0")
    files: dict[str, str | None] = {}
    for name in filter(None, names):
        try:
            if staged:
                raw = subprocess.run(["git", "-C", str(root), "show", f":{name}"],
                                     capture_output=True, check=True).stdout
            else:
                raw = (root / name).read_bytes()
        except (subprocess.CalledProcessError, OSError):
            continue
        files[name] = None if b"\0" in raw[:8192] else raw.decode("utf-8", "replace")
    return files


def run(root: Path, staged: bool) -> list[Violation]:
    deny_file = root / ".pb-template-deny"
    deny = []
    if deny_file.is_file():
        deny = [ln.strip().lower() for ln in deny_file.read_text(errors="replace").splitlines()
                if ln.strip() and not ln.strip().startswith("#")]
    out: list[Violation] = []
    for path, text in read_files(root, staged).items():
        if path in SELF:
            continue
        out += check_path(path)
        if any(t in path.lower() for t in deny):
            out.append((path, 0, "path matches a term from .pb-template-deny"))
        if text is None:
            continue
        out += check_pristine(path, text)
        out += check_content(path, text, deny)
    return out


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    except (subprocess.CalledProcessError, OSError):
        print("template check: not a git repo – skipped")
        return 0
    if not (root / ".pb-template").exists():
        print("not the template repo – skipped")
        return 0
    violations = run(root, "--staged" in argv)
    for path, line, why in sorted(set(violations)):
        print(f"{path}:{line}: {why}")
    if violations:
        print(f"template check: {len(set(violations))} violation(s)")
        print("This is the template repo – keep it generic. Move project data to the project repo.")
        return 1
    print("template check: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
