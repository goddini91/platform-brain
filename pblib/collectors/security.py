"""Security snapshot: Security Hub, GuardDuty, and repo scanners (trivy, checkov, gitleaks).

Scanners run only if installed. Secret values are never stored: gitleaks findings keep
rule, file and line only.
"""
from __future__ import annotations

import json
from collections import Counter

from ..core import Project, run as sh, safe, tmp_path, utc_stamp, which, write_snapshot

SEV = ("critical", "high", "medium", "low")


def securityhub(sess, region: str, E: list) -> dict:
    sh_ = sess.client("securityhub", region_name=region)

    def _find():
        res = []
        pag = sh_.get_paginator("get_findings").paginate(
            Filters={"RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}],
                     "WorkflowStatus": [{"Value": "NEW", "Comparison": "EQUALS"},
                                        {"Value": "NOTIFIED", "Comparison": "EQUALS"}]},
            PaginationConfig={"MaxItems": 2000, "PageSize": 100})
        for page in pag:
            res += page.get("Findings", [])
        return res
    f = safe(E, f"securityhub {region}", _find, None)
    if f is None:
        return {}
    by_sev = Counter(x.get("Severity", {}).get("Label", "INFORMATIONAL").lower() for x in f)
    top = sorted((x for x in f if x.get("Severity", {}).get("Label") in ("CRITICAL", "HIGH")),
                 key=lambda x: x.get("Severity", {}).get("Normalized", 0), reverse=True)[:15]
    return {"total": len(f), "by_severity": dict(by_sev),
            "by_control": dict(Counter(x.get("Compliance", {}).get("SecurityControlId") or x.get("GeneratorId", "?")
                                       for x in f).most_common(10)),
            "top": [{"title": x.get("Title", "")[:120], "severity": x["Severity"]["Label"],
                     "resource": (x.get("Resources") or [{}])[0].get("Id", "")[-80:]} for x in top]}


def guardduty(sess, region: str, E: list) -> dict:
    gd = sess.client("guardduty", region_name=region)
    dets = safe(E, f"guardduty {region}", lambda: gd.list_detectors().get("DetectorIds", []), None)
    if not dets:
        return {"enabled": False} if dets == [] else {}
    stats = safe(E, f"guardduty stats {region}", lambda: gd.get_findings_statistics(
        DetectorId=dets[0], FindingStatisticTypes=["COUNT_BY_SEVERITY"],
        FindingCriteria={"Criterion": {"service.archived": {"Eq": ["false"]}}}), {})
    counts = stats.get("FindingStatistics", {}).get("CountBySeverity", {})
    high = sum(v for k, v in counts.items() if float(k) >= 7)
    med = sum(v for k, v in counts.items() if 4 <= float(k) < 7)
    return {"enabled": True, "high": high, "medium": med, "total": sum(counts.values())}


def scan_trivy(repo, E):
    out = tmp_path(f"trivy-{repo.name}-{utc_stamp()}.json")
    rc, _, err = sh(["trivy", "config", "--quiet", "--format", "json", "--output", str(out), str(repo)], timeout=600)
    if rc not in (0, 1) or not out.exists():
        E.append(f"trivy {repo.name}: {err[:150]}")
        return None
    data = json.loads(out.read_text() or "{}")
    mis = [m | {"target": r.get("Target")} for r in data.get("Results", []) or [] for m in r.get("Misconfigurations", []) or []]
    sev = Counter(m.get("Severity", "UNKNOWN").lower() for m in mis)
    top = [{"id": m.get("ID"), "title": m.get("Title", "")[:100], "severity": m.get("Severity"), "file": m.get("target")}
           for m in mis if m.get("Severity") in ("CRITICAL", "HIGH")][:15]
    return {"by_severity": dict(sev), "top": top}


def scan_checkov(repo, E):
    rc, out, err = sh(["checkov", "-d", str(repo), "-o", "json", "--quiet", "--compact"], timeout=900)
    if rc not in (0, 1):
        E.append(f"checkov {repo.name}: {err[:150]}")
        return None
    try:
        data = json.loads(out or "{}")
    except json.JSONDecodeError:
        return None
    reports = data if isinstance(data, list) else [data]
    failed = [c for r in reports for c in (r.get("results") or {}).get("failed_checks", [])]
    return {"failed": len(failed), "by_check": dict(Counter(c.get("check_id") for c in failed).most_common(10)),
            "top": [{"id": c.get("check_id"), "name": (c.get("check_name") or "")[:90], "file": c.get("file_path")}
                    for c in failed[:15]]}


def scan_gitleaks(repo, E):
    out = tmp_path(f"gitleaks-{repo.name}-{utc_stamp()}.json")
    rc, _, err = sh(["gitleaks", "detect", "--no-banner", "--redact", "--source", str(repo),
                     "--report-format", "json", "--report-path", str(out)], timeout=900)
    if rc not in (0, 1) or not out.exists():
        E.append(f"gitleaks {repo.name}: {err[:150]}")
        return None
    data = json.loads(out.read_text() or "[]")
    out.unlink(missing_ok=True)  # report may contain partial secrets even redacted – don't keep it
    return {"findings": len(data), "by_rule": dict(Counter(d.get("RuleID") for d in data).most_common(10)),
            "top": [{"rule": d.get("RuleID"), "file": d.get("File"), "line": d.get("StartLine"),
                     "commit": (d.get("Commit") or "")[:8]} for d in data[:15]]}


SCANNERS = {"trivy": scan_trivy, "checkov": scan_checkov, "gitleaks": scan_gitleaks}


def summarize(s: dict) -> list[str]:
    t = s["totals"]
    lines = [f"security: critical={t['critical']} high={t['high']} medium={t['medium']} "
             f"(scanners: {', '.join(s['scanners_run']) or 'none installed'})"]
    for a in s["aws"]:
        h = a.get("securityhub") or {}
        g = a.get("guardduty") or {}
        lines.append(f"  {a['account']}/{a['region']}: securityhub={h.get('by_severity', 'n/a')} "
                     f"guardduty={'off' if g.get('enabled') is False else g.get('high', 'n/a')} high")
    for r in s["repos"]:
        bits = [f"{k}={v.get('by_severity') or v.get('failed') or v.get('findings')}" for k, v in r["scanners"].items() if v]
        if bits:
            lines.append(f"  repo {r['name']}: " + " ".join(bits))
    return lines


def run(p: Project, args) -> list[str]:
    E: list[str] = []
    snap = {"kind": "security", "aws": [], "repos": [], "errors": E}
    cfg = p.cfg("security", default={}) or {}
    try:
        import boto3
    except ImportError:
        boto3 = None
    if boto3:
        for acct in p.cfg("aws", "accounts", default=[]) or []:
            sess = boto3.Session(profile_name=acct["profile"]) if acct.get("profile") else boto3.Session()
            for region in acct.get("regions") or [sess.region_name or "eu-central-1"]:
                entry = {"account": acct.get("name"), "region": region}
                if cfg.get("securityhub", True):
                    entry["securityhub"] = securityhub(sess, region, E)
                if cfg.get("guardduty", True):
                    entry["guardduty"] = guardduty(sess, region, E)
                snap["aws"].append(entry)
    wanted = [s for s in cfg.get("scanners", list(SCANNERS)) if s in SCANNERS and which(s)]
    snap["scanners_run"] = wanted
    ws = p.workspace
    if wanted and ws.is_dir() and not getattr(args, "no_repos", False):
        for repo in sorted(d for d in ws.iterdir() if (d / ".git").exists()):
            snap["repos"].append({"name": repo.name, "scanners": {s: SCANNERS[s](repo, E) for s in wanted}})
    totals = Counter()
    for a in snap["aws"]:
        for k, v in ((a.get("securityhub") or {}).get("by_severity") or {}).items():
            totals[k] += v
        totals["high"] += (a.get("guardduty") or {}).get("high", 0)
    for r in snap["repos"]:
        for k, v in ((r["scanners"].get("trivy") or {}).get("by_severity") or {}).items():
            totals[k] += v
        totals["high"] += (r["scanners"].get("gitleaks") or {}).get("findings", 0)
    snap["totals"] = {k: totals.get(k, 0) for k in SEV}
    path = write_snapshot(p, "security", p.name, snap)
    return summarize(snap) + [f"  saved {path.name}"]
