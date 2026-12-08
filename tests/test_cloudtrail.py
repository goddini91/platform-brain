#!/usr/bin/env python3
"""CloudTrail classification test with a stubbed boto3 session (moto lacks lookup_events)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pblib.collectors import cloudtrail  # noqa: E402


def ev(name, source, ui, ua="aws-cli/2", resources=(), error=None, console=False):
    body = {"eventName": name, "eventSource": f"{source}.amazonaws.com", "userIdentity": ui, "userAgent": ua}
    if error:
        body["errorCode"] = error
    if console:
        body["sessionCredentialFromConsole"] = "true"
    return {"EventName": name, "EventTime": "2026-12-08T10:00:00Z", "CloudTrailEvent": json.dumps(body),
            "Resources": [{"ResourceName": r} for r in resources]}


ROLE = lambda n, s="x": {"type": "AssumedRole", "arn": f"arn:aws:sts::1:assumed-role/{n}/{s}",  # noqa: E731
                         "sessionContext": {"sessionIssuer": {"userName": n}}}
EVENTS = [
    ev("ModifyDBInstance", "rds", ROLE("AWSReservedSSO_Admin", "dmytro@acme.com"), ua="console.amazonaws.com",  # template-check: ignore
       resources=["payments-db"], console=True),
    ev("AuthorizeSecurityGroupIngress", "ec2", ROLE("AWSReservedSSO_Admin", "dmytro@acme.com"), console=True, resources=["sg-1"]),  # template-check: ignore
    ev("UpdateNodegroupConfig", "eks", ROLE("github-actions-terraform"), ua="APN/1.0 HashiCorp/1.0 Terraform/1.9.8"),
    ev("PutObject", "s3", ROLE("app-role")),
    ev("CreateAccessKey", "iam", {"type": "IAMUser", "userName": "bob"}),
    ev("DeleteBucket", "s3", ROLE("dev-role"), error="AccessDenied"),
    ev("AssumeRole", "sts", ROLE("x")),  # noise
    ev("CreateNetworkInterface", "ec2", {"type": "AWSService", "invokedBy": "eks.amazonaws.com"}),
    ev("StopLogging", "cloudtrail", {"type": "Root"}, ua="console.amazonaws.com"),
]


class Pag:
    def paginate(self, **_):
        yield {"Events": EVENTS}


class Client:
    def get_paginator(self, _):
        return Pag()


class Sess:
    def client(self, *_a, **_k):
        return Client()


def main():
    r = cloudtrail.collect(Sess(), "eu-central-1", 7, 5000, [])
    kinds = {w["principal"]: w["kind"] for w in r["writers"]}
    checks = [
        (r["by_kind"].get("console") == 2, "2 console writes"),
        (kinds.get("role/github-actions-terraform") == "ci/iac", "terraform CI role classified ci/iac"),
        (kinds.get("ROOT") == "root", "root detected"),
        (len(r["clickops"]) == 3, "clickops = console + root changes"),
        ({s["event"] for s in r["sensitive"]} >= {"ec2:AuthorizeSecurityGroupIngress", "iam:CreateAccessKey",
                                                  "cloudtrail:StopLogging", "rds:ModifyDBInstance"}, "sensitive actions"),
        (r["access_denied"] == {"role/dev-role": 1}, "AccessDenied counted, not as a write"),
        ("sts" not in r["by_service"] and all("eks.amazonaws" not in w["principal"] for w in r["writers"]), "noise + aws services skipped"),
        (r["most_touched_resources"].get("payments-db") == 1, "touched resources tracked"),
        (any("dmytro@acme.com" in w["principal"] for w in r["writers"]), "SSO session name kept for humans"),  # template-check: ignore
    ]
    fails = 0
    for ok, msg in checks:
        print(("  ok   " if ok else "  FAIL ") + msg)
        fails += not ok
    print(f"cloudtrail: {len(checks) - fails}/{len(checks)} passed")
    return 1 if fails else 0


def test_main() -> None:
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
