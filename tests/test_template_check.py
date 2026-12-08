#!/usr/bin/env python3
"""Tests for scripts/template_check.py using throwaway git repos. Run: python3 tests/test_template_check.py"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "template_check.py"
PROJECT_YAML = 'name: my-platform\ndescription: ""\nowner: ""\naws:\n  accounts:\n    - name: prod\n      profile: ""\ngit:\n  repos: []\n'


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


def make_repo(marker: bool = True) -> Path:
    d = Path(tempfile.mkdtemp(prefix="tc-"))
    git(d, "init", "-q")
    files = {"project.yaml": PROJECT_YAML, "work/NOW.md": "# NOW (updated: YYYY-MM-DD)\n",
             "state/SUMMARY.md": "_No snapshots yet._\n", "knowledge/services/_TEMPLATE.yaml": "name: x\n",
             "README.md": "hello\n"}
    for name, text in files.items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text)
    if marker:
        (d / ".pb-template").write_text("")
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    return d


def check(d: Path, *args: str) -> tuple[int, str]:
    r = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=d, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def write(d: Path, name: str, text: str, add: bool = False) -> None:
    (d / name).parent.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text)
    if add:
        git(d, "add", name)


def main() -> int:
    results: list[tuple[bool, str]] = []

    def expect(ok: bool, msg: str) -> None:
        results.append((ok, msg))
        print(("  ok   " if ok else "  FAIL ") + msg)

    tmp: list[Path] = []

    def repo(marker: bool = True) -> Path:
        d = make_repo(marker)
        tmp.append(d)
        return d

    try:
        d = repo()
        rc, out = check(d)
        expect(rc == 0 and "clean" in out, "clean template repo passes")
        rc, out = check(d, "--staged")
        expect(rc == 0, "nothing staged passes")

        d = repo(marker=False)
        write(d, "knowledge/services/payments.yaml", "name: payments\n", add=True)
        rc, out = check(d, "--staged")
        expect(rc == 0 and "skipped" in out, "no marker: skipped")

        d = repo()
        write(d, "knowledge/services/payments.yaml", "name: payments\n", add=True)
        rc, out = check(d, "--staged")
        expect(rc == 1 and "knowledge/services/payments.yaml" in out, "staged service file fails")

        d = repo()
        write(d, "project.yaml", PROJECT_YAML.replace('profile: ""', "profile: acme-prod"))
        rc, out = check(d)
        expect(rc == 1 and "profile" in out, "filled profile fails")
        write(d, "project.yaml", PROJECT_YAML.replace("my-platform", "acme"))
        expect(check(d)[0] == 1, "renamed project fails")

        d = repo()
        write(d, "notes.md", "account 123456789012\n", add=True)
        rc, out = check(d, "--staged")
        expect(rc == 1 and "notes.md:1" in out, "12-digit account id fails")
        write(d, "notes.md", "account 123456789012  # template-check: ignore\n", add=True)
        expect(check(d, "--staged")[0] == 0, "ignore marker exempts a line")
        write(d, "notes.md", "mail bob@acme.io\n", add=True)
        expect(check(d, "--staged")[0] == 1, "email fails")
        write(d, "notes.md", "mail bob@example.com noreply@anthropic.com\n", add=True)
        expect(check(d, "--staged")[0] == 0, "allowed emails pass")

        d = repo()
        write(d, ".pb-template-deny", "# comment\nSecretCorp\n")
        write(d, "doc.md", "we run on secretcorp infra\n", add=True)
        rc, out = check(d, "--staged")
        expect(rc == 1 and "doc.md:1" in out and "secretcorp" not in out.lower(), "denylist term fails, not echoed")

        rc, out = check(ROOT)
        expect(rc == 0, "real repo is clean" + ("" if rc == 0 else f"\n{out}"))
    finally:
        for d in tmp:
            shutil.rmtree(d, ignore_errors=True)

    fails = sum(not ok for ok, _ in results)
    print(f"template_check: {len(results) - fails}/{len(results)} passed")
    return 1 if fails else 0


def test_main() -> None:
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
