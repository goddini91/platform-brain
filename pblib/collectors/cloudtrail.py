"""CloudTrail activity: who changes infrastructure, ClickOps, sensitive actions, denied calls.

Uses cloudtrail:LookupEvents (management events, write-only, last N days, max 90).
LookupEvents is rate-limited (~2 req/s) – fine for days of activity; for months or
data events use Athena over the trail bucket or CloudTrail Lake.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict

from ..core import Project, safe, utc_now, write_snapshot

CI_PATTERNS = re.compile(r"github|gitlab|atlantis|spacelift|terraform|jenkins|circleci|argocd|flux|"
                         r"codebuild|codepipeline|buildkite|ci[-_]|[-_]ci\b|deploy", re.I)
SENSITIVE = {"CreateUser", "CreateAccessKey", "CreateLoginProfile", "AttachUserPolicy", "AttachRolePolicy",
             "PutUserPolicy", "PutRolePolicy", "UpdateAssumeRolePolicy", "CreateRole", "DeleteRolePolicy",
             "PutBucketPolicy", "DeleteBucketPolicy", "PutBucketAcl", "DeletePublicAccessBlock",
             "PutPublicAccessBlock", "StopLogging", "DeleteTrail", "UpdateTrail", "DisableKey",
             "ScheduleKeyDeletion", "PutKeyPolicy", "AuthorizeSecurityGroupIngress", "ModifyDBInstance",
             "DeleteDBInstance", "DeleteDBCluster", "DeleteBucket", "DisableSecurityHub", "DeleteDetector",
             "UpdateClusterConfig", "CreateAccessEntry", "AssociateAccessPolicy", "DeleteFlowLogs"}
NOISE = {"AssumeRole", "AssumeRoleWithWebIdentity", "AssumeRoleWithSAML", "GetSessionToken",
         "CreateLogStream", "PutLogEvents", "GenerateDataKey", "Decrypt", "Encrypt", "ConsoleLogin",
         "StartQuery", "CreateGrant", "RetireGrant", "SendMessage", "DeleteMessage", "PutMetricData",
         "CreateNetworkInterface", "DeleteNetworkInterface", "AttachNetworkInterface", "UpdateInstanceInformation",
         "CheckIn", "SendHeartbeat", "RegisterContainerInstance", "SubmitTaskStateChange"}


def principal_of(ev: dict) -> tuple[str, str]:
    ui = ev.get("userIdentity", {})
    t = ui.get("type", "?")
    if t == "AssumedRole":
        issuer = ui.get("sessionContext", {}).get("sessionIssuer", {}).get("userName", "?")
        session = ui.get("arn", "").rsplit("/", 1)[-1]
        name = f"role/{issuer}" + (f" ({session})" if session and "@" in session else "")
    elif t == "IAMUser":
        name = f"user/{ui.get('userName')}"
    elif t == "Root":
        name = "ROOT"
    elif t == "AWSService":
        name = f"service/{ui.get('invokedBy')}"
    else:
        name = f"{t}/{ui.get('principalId', '?')}"
    return name, t


def classify(ev: dict, name: str, t: str) -> str:
    ua = str(ev.get("userAgent", ""))
    if t in {"AWSService", "AWSAccount"} or ua.endswith(".amazonaws.com") and "console" not in ua:
        return "aws-service"
    if t == "Root":
        return "root"
    if ev.get("sessionCredentialFromConsole") == "true" or "console" in ua.lower() or "signin.amazonaws.com" in ua:
        return "console"
    if CI_PATTERNS.search(name) or "Terraform" in ua or "HashiCorp" in ua:
        return "ci/iac"
    return "cli/sdk"


def collect(session, region: str, days: int, max_events: int, E: list) -> dict:
    ct = session.client("cloudtrail", region_name=region)
    start = utc_now() - dt.timedelta(days=days)
    events = []

    def _fetch():
        pag = ct.get_paginator("lookup_events").paginate(
            LookupAttributes=[{"AttributeKey": "ReadOnly", "AttributeValue": "false"}], StartTime=start,
            PaginationConfig={"MaxItems": max_events, "PageSize": 50})
        for page in pag:
            events.extend(page.get("Events", []))
    safe(E, f"{region} lookup_events", _fetch, None)

    writers: dict[str, dict] = defaultdict(lambda: {"kind": "", "events": 0, "top": Counter()})
    by_kind, by_service, denied = Counter(), Counter(), Counter()
    clickops, sensitive, touched = [], [], Counter()
    for raw in events:
        try:
            ev = json.loads(raw.get("CloudTrailEvent", "{}"))
        except json.JSONDecodeError:
            continue
        name_ev = ev.get("eventName", raw.get("EventName", "?"))
        if name_ev in NOISE:
            continue
        who, t = principal_of(ev)
        kind = classify(ev, who, t)
        if kind == "aws-service":
            continue
        svc = ev.get("eventSource", "?").replace(".amazonaws.com", "")
        resources = [r.get("ResourceName") for r in raw.get("Resources", []) if r.get("ResourceName")]
        if ev.get("errorCode"):
            if "Denied" in ev["errorCode"] or "Unauthorized" in ev["errorCode"]:
                denied[who] += 1
            continue
        w = writers[who]
        w["kind"], w["events"] = kind, w["events"] + 1
        w["top"][f"{svc}:{name_ev}"] += 1
        by_kind[kind] += 1
        by_service[svc] += 1
        for r in resources:
            touched[r] += 1
        item = {"time": str(raw.get("EventTime", ""))[:19], "who": who, "event": f"{svc}:{name_ev}",
                "resources": resources[:3], "kind": kind}
        if kind in {"console", "root"} and len(clickops) < 100:
            clickops.append(item)
        if name_ev in SENSITIVE and len(sensitive) < 100:
            sensitive.append(item)

    top_writers = sorted(writers.items(), key=lambda kv: -kv[1]["events"])[:20]
    return {
        "region": region, "days": days, "events_scanned": len(events), "truncated": len(events) >= max_events,
        "by_kind": dict(by_kind), "by_service": dict(by_service.most_common(15)),
        "writers": [{"principal": k, "kind": v["kind"], "events": v["events"],
                     "top": dict(v["top"].most_common(5))} for k, v in top_writers],
        "clickops": clickops, "sensitive": sensitive,
        "access_denied": dict(denied.most_common(10)),
        "most_touched_resources": dict(touched.most_common(30)),
    }


def summarize(s: dict) -> list[str]:
    lines = [f"cloudtrail {s['account_name']}: last {s['days']}d"]
    for r in s["regions"]:
        lines.append(f"  {r['region']}: scanned {r['events_scanned']}{' (truncated)' if r['truncated'] else ''}, "
                     f"writes by kind {r['by_kind']}")
        if r["clickops"]:
            lines.append(f"  ! {len(r['clickops'])} console/root changes, e.g. "
                         + "; ".join(f"{c['who']} {c['event']}" for c in r["clickops"][:3]))
        if r["sensitive"]:
            lines.append(f"  ! {len(r['sensitive'])} sensitive actions, e.g. "
                         + "; ".join(f"{c['who']} {c['event']}" for c in r["sensitive"][:3]))
    return lines


def run(p: Project, args) -> list[str]:
    try:
        import boto3
    except ImportError:
        return ["cloudtrail: boto3 not installed"]
    out = []
    for acct in p.cfg("aws", "accounts", default=[]) or []:
        if args.account and acct.get("name") != args.account:
            continue
        ct_cfg = acct.get("cloudtrail") or {}
        if ct_cfg.get("enabled") is False:
            continue
        E: list[str] = []
        sess = boto3.Session(profile_name=acct["profile"]) if acct.get("profile") else boto3.Session()
        days = min(int(args.days or ct_cfg.get("days", 7)), 90)
        regions = acct.get("regions") or [sess.region_name or "eu-central-1"]
        snap = {"kind": "cloudtrail", "account_name": acct.get("name"),
                "regions": [collect(sess, r, days, int(ct_cfg.get("max_events", 5000)), E) for r in regions],
                "errors": E}
        path = write_snapshot(p, "cloudtrail", acct.get("name") or "default", snap)
        out += summarize(snap) + [f"  saved {path.name}"]
    return out or ["cloudtrail: no accounts configured"]
