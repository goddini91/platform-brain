"""Terraform plan risk review.

  pb tfplan plan.json            # from: terraform show -json tfplan > plan.json
  pb tfplan tfplan --dir envs/prod   # binary plan; runs `terraform show -json` in --dir

Classifies every resource change, flags destructive/stateful/IAM/network risk, maps
changes to catalog services (via repo.iac paths), writes a markdown report.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .core import Project, run, tmp_path, utc_stamp

STATEFUL = ("aws_db_instance", "aws_rds_cluster", "aws_s3_bucket", "aws_dynamodb_table", "aws_efs_file_system",
            "aws_elasticache_", "aws_kms_key", "aws_ebs_volume", "aws_eks_cluster", "aws_route53_zone",
            "aws_docdb_", "aws_neptune_", "aws_opensearch_domain", "aws_elasticsearch_domain", "aws_msk_cluster",
            "aws_secretsmanager_secret", "aws_backup_vault", "aws_redshift_cluster", "aws_sqs_queue",
            "kubernetes_persistent_volume", "helm_release")
IAM = ("aws_iam_", "aws_kms_key_policy", "aws_s3_bucket_policy", "aws_s3_bucket_public_access_block",
       "aws_s3_bucket_acl", "aws_eks_access_", "aws_organizations_", "aws_ssoadmin_", "aws_lambda_permission",
       "aws_ecr_repository_policy", "aws_sns_topic_policy", "aws_sqs_queue_policy")
NETWORK = ("aws_security_group", "aws_vpc_security_group_", "aws_network_acl", "aws_route", "aws_route_table",
           "aws_vpc", "aws_subnet", "aws_nat_gateway", "aws_internet_gateway", "aws_lb", "aws_alb",
           "aws_lb_listener", "aws_route53_record", "aws_cloudfront_distribution", "aws_wafv2_", "aws_ec2_transit_gateway",
           "aws_vpc_peering_connection")
ROLLING = ("aws_eks_node_group", "aws_autoscaling_group", "aws_launch_template", "aws_eks_addon", "aws_ecs_service",
           "aws_lambda_function", "kubernetes_deployment")
RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def classify(rc: dict) -> tuple[str, str, str]:
    actions = rc.get("change", {}).get("actions", [])
    t = rc.get("type", "")
    if actions == ["no-op"] or actions == ["read"]:
        return "none", "", ""
    if "delete" in actions and "create" in actions:
        action = "replace"
    elif "delete" in actions:
        action = "delete"
    elif "create" in actions:
        action = "create"
    else:
        action = "update"
    stateful, iam, net = t.startswith(STATEFUL), t.startswith(IAM), t.startswith(NETWORK)
    if action in ("delete", "replace") and stateful:
        return action, "critical", "destroys a stateful resource – data loss / outage possible"
    if action in ("delete", "replace") and (net or iam):
        return action, "high", "removes/replaces network or access control – connectivity or auth breakage"
    if action == "replace":
        return action, "high", "resource is recreated – downtime unless create_before_destroy"
    if iam:
        return action, "high", "changes permissions or policies – review least privilege and blast radius"
    if net and action == "update":
        return action, "high", "changes network path or exposure"
    if action == "delete":
        return action, "medium", "resource removed"
    if t.startswith(ROLLING) and action == "update":
        return action, "medium", "rolling update of compute – watch capacity and PDBs"
    if stateful and action == "update":
        return action, "medium", "in-place change on a stateful resource – check for maintenance/restart"
    return action, "low", ""


def replace_paths(rc: dict) -> list[str]:
    return ["/".join(map(str, p)) for p in rc.get("change", {}).get("replace_paths", []) or []][:5]


def services_for(p: Project | None, plan_dir: str | None) -> list[str]:
    if not p or not plan_dir:
        return []
    from .servicemap import load_services
    hits = []
    for name, s in load_services(p).items():
        iac = ((s.get("repo") or {}).get("iac") or "").split(":", 1)[-1]
        if iac and (iac.rstrip("/") in plan_dir or plan_dir.rstrip("/").endswith(iac.rstrip("/"))):
            hits.append(name)
    return hits


def analyze(plan: dict) -> dict:
    rows = []
    for rc in plan.get("resource_changes", []):
        action, risk, why = classify(rc)
        if action == "none":
            continue
        rows.append({"address": rc.get("address"), "type": rc.get("type"), "action": action, "risk": risk, "why": why,
                     "replace_because": replace_paths(rc)})
    rows.sort(key=lambda r: (RANK[r["risk"]], r["address"]))
    drift = [d.get("address") for d in plan.get("resource_drift", []) or []]
    return {"changes": rows, "by_action": dict(Counter(r["action"] for r in rows)),
            "by_risk": dict(Counter(r["risk"] for r in rows)), "drift": drift,
            "terraform_version": plan.get("terraform_version")}


def render(res: dict, src: str, services: list[str]) -> str:
    br = res["by_risk"]
    verdict = ("🔴 BLOCK – needs explicit sign-off" if br.get("critical") else
               "🟠 CAREFUL – review high-risk changes" if br.get("high") else
               "🟡 OK with review" if br.get("medium") else "🟢 low risk")
    lines = [f"# Terraform plan review – `{src}`", "", f"**Verdict:** {verdict}", "",
             f"- Changes: {res['by_action'] or 'none'}", f"- Risk: {br or 'none'}",
             f"- Affected catalog services: {', '.join(services) or 'unknown (no repo.iac match)'}"]
    if res["drift"]:
        lines.append(f"- ⚠️ Drift detected outside Terraform: {', '.join(res['drift'][:10])}")
    lines += ["", "| risk | action | address | why |", "|---|---|---|---|"]
    for r in res["changes"][:80]:
        why = r["why"] + (f" (forced by: {', '.join(r['replace_because'])})" if r["replace_because"] else "")
        lines.append(f"| {r['risk']} | {r['action']} | `{r['address']}` | {why} |")
    if len(res["changes"]) > 80:
        lines.append(f"| | | … {len(res['changes']) - 80} more | |")
    lines += ["", "## Before apply", "- Critical/high items: confirm intent, backups/snapshots, maintenance window.",
              "- Replacements: can `create_before_destroy` or `moved {}` blocks avoid recreation?",
              "- IAM/network: who/what loses or gains access? Check dependent services above.",
              "- Rollback: revert PR + apply, or restore from snapshot – write it down for critical changes."]
    return "\n".join(lines) + "\n"


def register(sub):
    t = sub.add_parser("tfplan", help="risk review of a terraform plan")
    t.add_argument("plan", help="plan JSON, or binary plan with --dir")
    t.add_argument("--dir", help="terraform working dir (for binary plans and service mapping)")
    t.add_argument("--report", help="markdown output path")
    t.set_defaults(func=main, needs_project=False)


def main(a, p: Project | None = None) -> int:
    path = Path(a.plan)
    try:
        plan = json.loads(path.read_text())
    except (UnicodeDecodeError, json.JSONDecodeError):
        rc, out, err = run(["terraform", "show", "-json", str(path.resolve())], cwd=a.dir or ".", timeout=300)
        if rc:
            print(f"cannot read plan: {err.strip()[:300]}")
            return 2
        plan = json.loads(out)
    res = analyze(plan)
    md = render(res, a.plan, services_for(p, a.dir or str(path.parent.resolve())))
    out = Path(a.report) if a.report else tmp_path(f"tfplan-{utc_stamp()}.md")
    out.write_text(md, encoding="utf-8")
    print(md.split("\n| risk")[0].strip())
    for r in [x for x in res["changes"] if x["risk"] in ("critical", "high")][:15]:
        print(f"  {r['risk'].upper():<8} {r['action']:<8} {r['address']}")
    print(f"report: {out}")
    return 1 if res["by_risk"].get("critical") else 0
