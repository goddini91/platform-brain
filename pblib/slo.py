"""SLO / SLA evaluation and business KPIs against Prometheus.

SLO files: knowledge/slo/*.yaml. Business KPIs: knowledge/metrics/business.yaml.
Error budget math (ratio SLIs):
  attainment      = good / total over the SLO window (percent)
  budget          = 1 - objective
  budget_remaining= 1 - (1 - attainment) / budget          (1.0 = untouched, <0 = exhausted)
  burn_rate(w)    = (1 - sli_w) / budget                     (1.0 = exactly on budget)
Status: ok | burning (any burn-rate threshold exceeded) | at-risk (<25% budget left)
        | breached (attainment < objective) | sla-risk (attainment < SLA target) | no-data
"""
from __future__ import annotations

from .core import Project, die, load_yaml, parse_window, prometheus_for, safe, utc_now, write_snapshot

STATUS_ORDER = ["sla-risk", "breached", "burning", "at-risk", "no-data", "ok"]


def ratio(prom, sli: dict, window: str, E: list, label: str) -> float | None:
    good = safe(E, f"{label} good[{window}]", lambda: prom.scalar(sli["good"].replace("{{window}}", window)), None)
    total = safe(E, f"{label} total[{window}]", lambda: prom.scalar(sli["total"].replace("{{window}}", window)), None)
    if good is None or not total:
        return None
    return max(0.0, min(1.0, good / total))


def evaluate_file(prom, doc: dict, E: list) -> list[dict]:
    out = []
    sla = doc.get("sla") or {}
    burn_cfg = doc.get("burn_rates") or [{"window": "1h", "threshold": 14.4}, {"window": "6h", "threshold": 6}]
    for s in doc.get("slos", []):
        label = f"{doc.get('service')}/{s['name']}"
        objective = float(s["objective"]) / 100
        budget = 1 - objective
        att = ratio(prom, s["sli"], s.get("window", "30d"), E, label)
        res = {"service": doc.get("service"), "name": s["name"], "objective": s["objective"],
               "window": s.get("window", "30d"), "sla": sla.get("target")}
        if att is None:
            out.append(res | {"status": "no-data"})
            continue
        remaining = 1 - (1 - att) / budget if budget > 0 else (1.0 if att >= objective else -1.0)
        burns = {}
        for b in burn_cfg:
            sli_w = ratio(prom, s["sli"], b["window"], E, label)
            if sli_w is not None and budget > 0:
                burns[b["window"]] = round((1 - sli_w) / budget, 2)
        burning = [b["window"] for b in burn_cfg if burns.get(b["window"], 0) >= float(b["threshold"])]
        status = "ok"
        if remaining < 0.25:
            status = "at-risk"
        if burning:
            status = "burning"
        if att < objective:
            status = "breached"
        if sla.get("target") is not None and att * 100 < float(sla["target"]):
            status = "sla-risk"
        out.append(res | {"attainment": round(att * 100, 4), "budget_remaining_pct": round(remaining * 100, 1),
                          "burn_rates": burns, "burning_windows": burning, "status": status})
    return out


def eval_slos(p: Project) -> dict:
    prom = prometheus_for(p)
    E: list[str] = []
    files = sorted(f for f in (p.knowledge / "slo").glob("*.yaml") if not f.name.startswith("_"))
    if not prom:
        return {"kind": "slo", "slos": [], "errors": ["monitoring.prometheus.url not set in project.yaml"],
                "files": [f.name for f in files]}
    results = []
    for f in files:
        doc = load_yaml(f, {}) or {}
        results += evaluate_file(prom, doc, E)
    results.sort(key=lambda r: STATUS_ORDER.index(r["status"]))
    return {"kind": "slo", "slos": results, "errors": E, "files": [f.name for f in files]}


def eval_business(p: Project) -> dict:
    prom = prometheus_for(p)
    doc = load_yaml(p.knowledge / "metrics" / "business.yaml", {}) or {}
    E: list[str] = []
    out = []
    if not prom:
        return {"kind": "business", "metrics": [], "errors": ["monitoring.prometheus.url not set"]}
    now = utc_now()
    for m in doc.get("metrics") or []:
        val = safe(E, m["name"], lambda q=m["query"]: prom.scalar(q), None)
        cmp_window = m.get("compare", "1w")
        prev = safe(E, f"{m['name']} -{cmp_window}",
                    lambda q=m["query"]: prom.scalar(q, now - parse_window(cmp_window)), None) if cmp_window else None
        th = m.get("thresholds") or {}
        change = round((val - prev) / prev * 100, 1) if val is not None and prev else None
        problems = []
        if val is None:
            problems.append("no data")
        else:
            if "min" in th and val < th["min"]:
                problems.append(f"below min {th['min']}")
            if "max" in th and val > th["max"]:
                problems.append(f"above max {th['max']}")
            if change is not None and "drop_pct" in th and change <= -abs(th["drop_pct"]):
                problems.append(f"dropped {change}% vs -{cmp_window}")
            if change is not None and "rise_pct" in th and change >= abs(th["rise_pct"]):
                problems.append(f"rose {change}% vs -{cmp_window}")
        out.append({"name": m["name"], "unit": m.get("unit", ""), "value": None if val is None else round(val, 4),
                    "previous": None if prev is None else round(prev, 4), "change_pct": change,
                    "compare": cmp_window, "status": "alert" if problems and val is not None else
                    ("no-data" if val is None else "ok"), "problems": problems, "services": m.get("services", [])})
    return {"kind": "business", "metrics": out, "errors": E}


def fmt_slo(r: dict) -> str:
    if r["status"] == "no-data":
        return f"{r['service']}/{r['name']}: no data"
    sla = f" SLA {r['sla']}%" if r.get("sla") is not None else ""
    return (f"{r['service']}/{r['name']}: {r['attainment']}% vs {r['objective']}%{sla} over {r['window']}, "
            f"budget left {r['budget_remaining_pct']}%, burn {r['burn_rates']} → {r['status'].upper()}")


def fmt_metric(m: dict) -> str:
    ch = f" ({m['change_pct']:+}% vs -{m['compare']})" if m.get("change_pct") is not None else ""
    return f"{m['name']}: {m['value']}{m['unit']}{ch} → {m['status'].upper()}" + \
        (f" [{'; '.join(m['problems'])}]" if m["problems"] else "")


def register(sub):
    s = sub.add_parser("slo", help="evaluate SLOs/SLA (error budget, burn rate)")
    s.add_argument("--no-save", action="store_true")
    s.set_defaults(func=main_slo)
    m = sub.add_parser("metrics", help="evaluate business KPIs")
    m.add_argument("--no-save", action="store_true")
    m.set_defaults(func=main_metrics)


def main_slo(a, p: Project) -> int:
    snap = eval_slos(p)
    if not snap["files"]:
        print("no SLO files in knowledge/slo/ – copy _TEMPLATE.yaml or use the observability skill")
        return 0
    for r in snap["slos"]:
        print(fmt_slo(r))
    for e in snap["errors"][:5]:
        print(f"  error: {e}")
    if not a.no_save and snap["slos"]:
        print(f"saved {write_snapshot(p, 'slo', p.name, snap).name}")
    return 1 if any(r["status"] in ("sla-risk", "breached") for r in snap["slos"]) else 0


def main_metrics(a, p: Project) -> int:
    snap = eval_business(p)
    if not snap["metrics"] and not snap["errors"]:
        print("no metrics in knowledge/metrics/business.yaml")
        return 0
    for m in snap["metrics"]:
        print(fmt_metric(m))
    for e in snap["errors"][:5]:
        print(f"  error: {e}")
    if not a.no_save and snap["metrics"]:
        print(f"saved {write_snapshot(p, 'business', p.name, snap).name}")
    return 0


def run_slo(p: Project, _args) -> list[str]:
    snap = eval_slos(p)
    if not snap["files"]:
        return ["slo: no SLO files"]
    path = write_snapshot(p, "slo", p.name, snap)
    bad = [r for r in snap["slos"] if r["status"] != "ok"]
    return [f"slo: {len(snap['slos'])} evaluated, {len(bad)} not ok"] + [f"  ! {fmt_slo(r)}" for r in bad[:6]] + \
        [f"  saved {path.name}"]


def run_business(p: Project, _args) -> list[str]:
    snap = eval_business(p)
    if not snap["metrics"]:
        return ["business: no metrics defined"] if not snap["errors"] else [f"business: {snap['errors'][0]}"]
    path = write_snapshot(p, "business", p.name, snap)
    bad = [m for m in snap["metrics"] if m["status"] != "ok"]
    return [f"business: {len(snap['metrics'])} KPIs, {len(bad)} need attention"] + \
        [f"  ! {fmt_metric(m)}" for m in bad[:6]] + [f"  saved {path.name}"]


if __name__ == "__main__":  # pragma: no cover
    die("use `pb slo` / `pb metrics`")
