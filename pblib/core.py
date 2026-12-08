"""Shared helpers: paths, project resolution, config, snapshots, subprocess, Prometheus."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install -r requirements.txt")

ROOT = Path(os.environ.get("PB_ROOT") or Path(__file__).resolve().parents[1])
TMP = Path(os.environ.get("PB_TMP", "/tmp/pb"))


# ---------------------------------------------------------------- time / io

def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc_iso() -> str:
    return utc_now().isoformat(timespec="seconds")


def utc_stamp() -> str:
    return utc_now().strftime("%Y%m%dT%H%M%SZ")


def today() -> str:
    return dt.date.today().isoformat()


def load_yaml(path: Path, default=None):
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return default if data is None else data


def dump_yaml(data, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def tmp_path(name: str) -> Path:
    TMP.mkdir(parents=True, exist_ok=True)
    return TMP / name


def die(msg: str, code: int = 1):
    print(f"pb: {msg}", file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------- project

@dataclass
class Project:
    name: str
    dir: Path
    config: dict = field(default_factory=dict)

    @property
    def knowledge(self) -> Path: return self.dir / "knowledge"
    @property
    def work(self) -> Path: return self.dir / "work"
    @property
    def tasks_dir(self) -> Path: return self.work / "tasks"
    @property
    def done_dir(self) -> Path: return self.work / "done"
    @property
    def state(self) -> Path: return self.dir / "state"
    @property
    def snapshots(self) -> Path: return self.state / "snapshots"
    @property
    def services_dir(self) -> Path: return self.knowledge / "services"

    @property
    def workspace(self) -> Path:
        ws = (self.config.get("git") or {}).get("workspace") or "workspace"
        p = Path(ws)
        return p if p.is_absolute() else ROOT / p

    def cfg(self, *keys, default=None):
        cur = self.config
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur if cur is not None else default


def load_project() -> Project:
    """The repository root is the project (one project per repo copy)."""
    if not (ROOT / "project.yaml").exists():
        die(f"project.yaml not found in {ROOT}")
    cfg = load_yaml(ROOT / "project.yaml", {}) or {}
    return Project(cfg.get("name") or ROOT.name, ROOT, cfg)


# ---------------------------------------------------------------- snapshots

def write_snapshot(project: Project, kind: str, series: str, data: dict) -> Path:
    project.snapshots.mkdir(parents=True, exist_ok=True)
    safe_series = "".join(c if c.isalnum() or c in "._" else "_" for c in series)[-60:] or "default"
    data.setdefault("kind", kind)
    data.setdefault("collected_at", utc_iso())
    path = project.snapshots / f"{kind}-{safe_series}-{utc_stamp()}.json"
    path.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    return path


def snapshot_series(project: Project) -> dict[str, list[Path]]:
    """{'k8s-prod_eu': [older..newer], ...} keyed by file name without timestamp."""
    out: dict[str, list[Path]] = {}
    if project.snapshots.is_dir():
        for p in sorted(project.snapshots.glob("*.json")):
            out.setdefault(p.stem.rsplit("-", 1)[0], []).append(p)
    return out


def latest(project: Project, kind: str) -> list[dict]:
    """Latest snapshot of every series of a kind."""
    res = []
    for key, files in snapshot_series(project).items():
        if key.split("-", 1)[0] == kind:
            try:
                res.append(read_json(files[-1]))
            except (OSError, json.JSONDecodeError):
                pass
    return res


# ---------------------------------------------------------------- subprocess

def which(tool: str) -> bool:
    return shutil.which(tool) is not None


def run(cmd: list[str], cwd: Path | str | None = None, timeout: int = 300,
        env: dict | None = None) -> tuple[int, str, str]:
    try:
        res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                             env={**os.environ, **(env or {})})
        return res.returncode, res.stdout, res.stderr
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{' '.join(cmd)}: timed out after {timeout}s"


def run_json(cmd: list[str], **kw):
    rc, out, err = run(cmd, **kw)
    if rc != 0:
        raise RuntimeError(f"{' '.join(cmd[:4])}…: {err.strip()[:300]}")
    return json.loads(out or "null")


def safe(errors: list, label: str, fn, default):
    """Collectors must never crash on one failing call; record and continue."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{label}: {type(exc).__name__}: {str(exc)[:200]}")
        return default


# ---------------------------------------------------------------- Prometheus

class Prometheus:
    def __init__(self, url: str, token_env: str | None = None, timeout: int = 30):
        self.url = url.rstrip("/")
        self.token = os.environ.get(token_env) if token_env else None
        self.timeout = timeout
        self.ctx = ssl.create_default_context()

    def _get(self, path: str, params: dict | None = None):
        q = f"?{urllib.parse.urlencode(params)}" if params else ""
        req = urllib.request.Request(f"{self.url}{path}{q}")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=self.timeout, context=self.ctx) as resp:
            body = json.loads(resp.read().decode())
        if body.get("status") != "success":
            raise RuntimeError(body.get("error", "prometheus error"))
        return body["data"]

    def scalar(self, query: str, at: dt.datetime | None = None) -> float | None:
        params = {"query": query}
        if at:
            params["time"] = f"{at.timestamp():.0f}"
        data = self._get("/api/v1/query", params)
        result = data.get("result")
        if data.get("resultType") == "scalar":
            return float(result[1])
        if not result:
            return None
        return float(result[0]["value"][1])

    def rules(self):
        return self._get("/api/v1/rules").get("groups", [])

    def alerts(self):
        return self._get("/api/v1/alerts").get("alerts", [])

    def targets(self):
        return self._get("/api/v1/targets", {"state": "active"}).get("activeTargets", [])


def prometheus_for(project: Project) -> Prometheus | None:
    url = project.cfg("monitoring", "prometheus", "url")
    if not url:
        return None
    return Prometheus(url, project.cfg("monitoring", "prometheus", "token_env"))


def parse_window(w: str) -> dt.timedelta:
    units = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
    return dt.timedelta(seconds=int(w[:-1]) * units[w[-1]])
