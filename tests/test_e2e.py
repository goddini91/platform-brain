#!/usr/bin/env python3
"""End-to-end test of pb against fakes: moto (AWS), fake kubectl, fake Prometheus, local git repos.

Run: python3 tests/test_e2e.py   (needs: pip install boto3 "moto[server]" pyyaml)
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
sys.path.insert(0, str(HERE / "fixtures"))
import fake_prometheus  # noqa: E402

FAILS = []


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def sh(cmd, cwd=None, env=None, ok=(0,)):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    if r.returncode not in ok:
        print(f"  ! {' '.join(map(str, cmd))} -> {r.returncode}\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
    return r


def git_repo(path: Path, files: dict, env):
    path.mkdir(parents=True)
    for rel, txt in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(textwrap.dedent(txt))
    for c in (["git", "init", "-q", "-b", "main"], ["git", "add", "-A"], ["git", "commit", "-qm", "init"]):
        sh(c, cwd=path, env=env)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="pb-e2e-"))
    brain = tmp / "brain"
    shutil.copytree(SRC, brain, ignore=shutil.ignore_patterns("workspace", "__pycache__", ".pb", "*.json.tmp"))
    for f in (brain / "state" / "snapshots").glob("*.json"):
        f.unlink()

    # ---- fakes
    from moto.server import ThreadedMotoServer
    import boto3
    aws_port, prom_port = free_port(), free_port()
    moto = ThreadedMotoServer(port=aws_port, verbose=False); moto.start()
    prom = fake_prometheus.start(prom_port)
    fakebin = tmp / "bin"; fakebin.mkdir()
    (fakebin / "kubectl").write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fixtures' / 'fake_kubectl.py'} \"$@\"\n")
    (fakebin / "kubectl").chmod(0o755)
    env = {**os.environ, "PATH": f"{fakebin}:{os.environ['PATH']}", "PB_ROOT": str(brain), "PB_TMP": str(tmp / "pbtmp"),
           "AWS_ENDPOINT_URL": f"http://127.0.0.1:{aws_port}", "AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x",
           "AWS_DEFAULT_REGION": "eu-central-1", "FAKE_V": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    env.pop("AWS_PROFILE", None)

    kw = dict(endpoint_url=env["AWS_ENDPOINT_URL"], region_name="eu-central-1", aws_access_key_id="x", aws_secret_access_key="x")
    ec2, iam, rds, eks, s3 = (boto3.client(s, **kw) for s in ("ec2", "iam", "rds", "eks", "s3"))
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    sub = ec2.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
    sg = ec2.create_security_group(GroupName="admin", Description="x", VpcId=vpc)["GroupId"]
    ec2.authorize_security_group_ingress(GroupId=sg, IpPermissions=[{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                                                                     "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}])
    ec2.run_instances(ImageId="ami-12c6146b", MinCount=2, MaxCount=2, InstanceType="m6i.large")
    role = iam.create_role(RoleName="eks", AssumeRolePolicyDocument="{}")["Role"]["Arn"]
    eks.create_cluster(name="prod-eu", roleArn=role, resourcesVpcConfig={"subnetIds": [sub]}, version="1.32")
    eks.create_nodegroup(clusterName="prod-eu", nodegroupName="ng-main", subnets=[sub], nodeRole=role,
                         scalingConfig={"minSize": 2, "desiredSize": 3, "maxSize": 6})
    rds.create_db_instance(DBInstanceIdentifier="payments-db", DBInstanceClass="db.t3.medium", Engine="postgres",
                           MasterUsername="u", MasterUserPassword="passwordpassword", AllocatedStorage=20, PubliclyAccessible=True)
    rds.create_db_instance(DBInstanceIdentifier="legacy-reports", DBInstanceClass="db.t3.small", Engine="mysql",
                           MasterUsername="u", MasterUserPassword="passwordpassword", AllocatedStorage=20)
    s3.create_bucket(Bucket="acme-logs", CreateBucketConfiguration={"LocationConstraint": "eu-central-1"})
    iam.create_user(UserName="ci-bot"); iam.create_access_key(UserName="ci-bot")

    # ---- project config + knowledge
    cfg = (brain / "project.yaml").read_text()
    cfg = cfg.replace("name: my-platform", "name: acme").replace('profile: ""              # AWS CLI profile', 'profile: ""  # ')
    cfg = cfg.replace('context: ""              # exact kubeconfig context name', 'context: prod-eu')
    cfg = cfg.replace('url: ""                    # https://prometheus.example.com', f'url: http://127.0.0.1:{prom_port}  #')
    cfg = cfg.replace("scanners: [trivy, checkov, gitleaks]", "scanners: []")
    cfg = cfg.replace("base_branch: origin/main", "base_branch: main")
    (brain / "project.yaml").write_text(cfg)
    (brain / "knowledge" / "slo" / "payments-api.yaml").write_text(textwrap.dedent("""\
        service: payments-api
        sla: {target: 99.5, window: 30d}
        slos:
          - name: availability
            objective: 99.9
            window: 30d
            sli:
              good: sum(rate(http_requests_total{service="payments-api",code!~"5.."}[{{window}}]))
              total: sum(rate(http_requests_total{service="payments-api"}[{{window}}]))
        """))
    (brain / "knowledge" / "metrics" / "business.yaml").write_text(textwrap.dedent("""\
        metrics:
          - name: payment_success_rate
            unit: "%"
            query: 100 * sum(rate(payments_total{status="success"}[1h])) / sum(rate(payments_total[1h]))
            compare: 1w
            thresholds: {min: 97}
          - name: orders_per_minute
            query: sum(rate(orders_created_total[15m])) * 60
            compare: 1w
            thresholds: {drop_pct: 30}
        """))

    # ---- repos in workspace
    ws = brain / "workspace"
    git_repo(ws / "infra", {
        "terraform/payments/main.tf": 'terraform {\n  backend "s3" {}\n}\nprovider "aws" {}\n'
                                      'resource "aws_db_instance" "payments" {\n  identifier = "payments-db"\n}\n'
                                      'module "vpc" {\n  source = "terraform-aws-modules/vpc/aws"\n}\n',
        "terraform/eks/main.tf": 'provider "aws" {}\nresource "aws_eks_cluster" "prod" {\n  name = "prod-eu"\n}\n',
        "gitops/apps/payments.yaml": "apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: payments-api\n"
                                     "spec:\n  source:\n    repoURL: git@github.com:acme/payments-api.git\n    path: chart\n"
                                     "  destination:\n    namespace: payments\n",
        "alerts/payments.yaml": "groups:\n- name: payments\n  rules:\n  - alert: PaymentsApiHighErrorRate\n    expr: x > 1\n",
    }, env)
    git_repo(ws / "payments-api", {
        "Dockerfile": "FROM python:3.12-slim\nCOPY . /app\n",
        "app.py": "print('hi')\n",
        "tests/test_app.py": "def test_ok():\n    assert True\n",
        ".github/workflows/ci.yml": "on: push\njobs:\n  t:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo ok\n",
        "chart/Chart.yaml": "apiVersion: v2\nname: payments-api\nversion: 1.4.2\n",
    }, env)
    pa = ws / "payments-api"
    sh(["git", "switch", "-qc", "T-001-fix-oom"], cwd=pa, env=env)
    (pa / "chart" / "values.yaml").write_text("resources:\n  limits:\n    memory: 1Gi\n")
    (pa / "iam.tf").write_text('resource "aws_iam_role_policy" "p" {\n  policy = jsonencode({Statement=[{Action="*",Resource="*"}]})\n}\n')
    (pa / "app.py").write_text("print('hi')\nprint('more memory')\n")
    sh(["git", "add", "-A"], cwd=pa, env=env); sh(["git", "commit", "-qm", "Raise memory limit for payments-api"], cwd=pa, env=env)

    pb = [str(brain / "pb")]
    print("== doctor / info")
    r = sh(pb + ["doctor"], env=env, ok=(0, 1))
    check("aws prod" in r.stdout and "k8s prod-eu" in r.stdout and "prometheus" in r.stdout, "doctor checks aws, k8s, prometheus")
    check("✓ aws prod" in r.stdout, "doctor: aws reachable (moto)")
    check("✓ prometheus" in r.stdout, "doctor: prometheus reachable")

    print("== task before snapshot (linked by branch T-001)")
    r = sh(pb + ["task", "new", "Fix payments-api OOMKills", "--priority", "high", "--area", "payments"], env=env)
    tf = brain / "work" / "tasks" / "T-001-fix-payments-api-oomkills.md"
    tf.write_text(tf.read_text().replace("## Goal\n", "## Goal\nNo OOMKills in payments-api during settlement; raise memory to 1Gi.\n", 1))
    check(tf.exists(), "task T-001 created")

    print("== snapshot #1")
    r = sh(pb + ["snapshot"], env=env)
    out = r.stdout
    check("== aws" in out and "EKS prod-eu" in out, "aws collector ran (EKS seen)")
    check("k8s prod-eu" in out and "unhealthy 1" in out, "k8s collector ran (1 unhealthy pod)")
    check("repos: 2 scanned" in out, "repos collector scanned 2 repos")
    check("1 firing" in out, "monitoring: firing alert collected")
    check("BREACHED" in out, "slo: breach detected")
    check("payment_success_rate" in out and "orders_per_minute" in out, "business KPIs evaluated")
    print("== snapshot #2 (cluster changed → drift)")
    env2 = {**env, "FAKE_V": "2"}
    sh(pb + ["snapshot", "--only", "k8s"], env=env2)
    summary = (brain / "state" / "SUMMARY.md").read_text()
    check("## Needs attention" in summary and "ALERT PaymentsApiHighErrorRate" in summary, "summary: alert in attention list")
    check("SLO payments-api/availability BREACHED" in summary, "summary: SLO breach in attention list")
    check("KPI payment_success_rate" in summary and "KPI orders_per_minute" in summary, "summary: KPI problems in attention list")
    check("server v1.32.4-eks → v1.33.1-eks" in summary and "namespace added: batch" in summary, "summary: k8s drift")
    check("publicly accessible" in summary and "SG rules open" in summary, "summary: aws security signals")
    check(len(summary.splitlines()) <= 110, f"summary within budget ({len(summary.splitlines())} lines)")

    print("== map draft / build")
    r = sh(pb + ["map", "draft"], env=env)
    check("payments-api" in r.stdout and "rds-payments-db" in r.stdout, "draft services from k8s + rds")
    svc = brain / "knowledge" / "services" / "payments-api.yaml"
    import yaml
    d = yaml.safe_load(svc.read_text())
    check(d["entry_points"] == ["api.example.com"], "draft: ingress host mapped to service")
    check(d["repo"]["app"] == "payments-api" and "argocd:payments-api" in d["repo"]["deploy"], "draft: repo + argocd app guessed")
    rdsd = yaml.safe_load((brain / "knowledge" / "services" / "rds-payments-db.yaml").read_text())
    check(rdsd["repo"]["iac"] == "infra:terraform/payments", "draft: RDS located in terraform (repo.iac)")
    d.update(status="confirmed", tier=1, criticality="critical", data_classification="financial", owner="team-payments",
             depends_on=[{"service": "rds-payments-db"}, {"external": "stripe"}])
    d["observability"].update(alerts=["PaymentsApiHighErrorRate"], slo="slo/payments-api.yaml")
    d["repo"]["iac"] = "infra:terraform/payments"
    svc.write_text(yaml.safe_dump(d, sort_keys=False))
    r = sh(pb + ["map", "build", "--create-tasks"], env=env)
    cov = (brain / "knowledge" / "architecture" / "coverage.md").read_text()
    cont = (brain / "knowledge" / "architecture" / "containers.md").read_text()
    check("payments_api --> rds_payments_db" in cont and "ext_stripe" in cont, "containers.md: dependency edges")
    check("rds:legacy-reports" in cov and "rds:payments-db" not in cov, "coverage: unmanaged RDS found, managed one not flagged")
    check("s3:acme-logs" in cov, "coverage: unmanaged bucket flagged")
    check("task created" in r.stdout, "gap tasks created")
    check("services/payments-api.yaml" in (brain / "knowledge" / "INDEX.md").read_text(), "INDEX.md lists services")

    print("== slo / metrics / triage")
    r = sh(pb + ["slo", "--no-save"], env=env, ok=(1,))
    check("BREACHED" in r.stdout and "burn" in r.stdout, "pb slo shows breach and burn rates (exit 1)")
    r = sh(pb + ["metrics", "--no-save"], env=env)
    check("below min 97" in r.stdout and "dropped -40.0%" in r.stdout, "pb metrics: min threshold + WoW drop")
    r = sh(pb + ["triage", "payments-api"], env=env)
    check("OOMKilled" in r.stdout or "OOMKilled" in r.stdout, "triage: OOM hypothesis")
    check("rollout" in r.stdout.lower() and "PaymentsApiHighErrorRate" in r.stdout, "triage: rollout + alert in summary")
    check("breached" in r.stdout, "triage: SLO status included")

    print("== tasks")
    r = sh(pb + ["task", "next"], env=env)
    check("T-001" in r.stdout, "task next picks the high-priority task")

    print("== PR flow")
    r = sh(pb + ["check", str(pa), "--base", "main"], env=env, ok=(0, 1))
    check("report:" in r.stdout or "nothing to check" in r.stdout, "pb check produced a report")
    r = sh(pb + ["tfplan", str(HERE / "fixtures" / "plan.json")], env=env, ok=(1,))
    check("BLOCK" in r.stdout and "aws_db_instance.payments" in r.stdout, "tfplan: critical replacement blocks")
    env_pr = {**env, "PR_TITLE": "Raise payments-api memory", "PR_BODY": "Fixes OOM during settlement."}
    r = sh(pb + ["pr", "context", str(pa), "--base", "main", "--plan", str(HERE / "fixtures" / "plan.json")], env=env_pr)
    ctx = (tmp / "pbtmp" / "pr-context.md").read_text()
    check("task=T-001" in r.stdout and "No OOMKills" in ctx, "pr context: task linked from branch, goal included")
    check("payments-api: tier 1" in ctx, "pr context: affected service from catalog")
    check("IAM / permissions" in ctx and "deployment config" in ctx, "pr context: risk flags by path")
    check("Terraform plan risk" in ctx and "Everything in code" in ctx, "pr context: plan risk + principles")
    pbt = tmp / "pbtmp"
    (pbt / "pr-description.md").write_text("**What:** Raise memory limit to 1Gi.\n**Why:** T-001\n")
    (pbt / "pr-review.md").write_text("**pb review** · 🔧 changes suggested · risk: high\n")
    (pbt / "pr-verdict.json").write_text(json.dumps({"verdict": "changes", "risk": "high"}))
    r = sh(pb + ["pr", "publish", "--pr", "7", "--repo", "acme/payments-api", "--dir", str(pbt), "--dry-run"], env=env)
    merged = (pbt / "pr-body.merged.md").read_text()
    check("gh pr review 7" in r.stdout and "pb:changes-suggested" in r.stdout, "publish: review comment + label (dry run)")
    check("--approve" not in r.stdout, "publish never approves")
    check(merged.startswith("<!-- pb:summary:start -->"), "publish: summary block at top of PR body")

    print("== hooks")
    r = sh(["bash", str(brain / ".claude" / "hooks" / "session_start.sh")], env={**env, "CLAUDE_PROJECT_DIR": str(brain)})
    check("project acme" in r.stdout and "T-001" in r.stdout and "Needs attention" in r.stdout, "session start: project, tasks, attention")
    check(len(r.stdout) < 9000, f"session start context small ({len(r.stdout)} chars ≈ {len(r.stdout) // 4} tokens)")

    moto.stop(); prom.shutdown()
    print(f"\n{'ALL PASSED' if not FAILS else f'{len(FAILS)} FAILED'} – workdir {tmp}")
    return 1 if FAILS else 0


def test_main() -> None:
    import pytest
    pytest.importorskip("moto")
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
