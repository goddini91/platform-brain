"""AWS inventory per configured account: compute, data, network, edge, cost, security signals.

Only Describe/List/Get calls. AccessDenied on one service is recorded in `errors`.
"""
from __future__ import annotations

import datetime as dt
from collections import Counter

from ..core import Project, safe, utc_now, write_snapshot

OLD_KEY_DAYS = 90
CAP = 500
DEPRECATED_LAMBDA = ("python2", "python3.6", "python3.7", "python3.8", "nodejs10", "nodejs12",
                     "nodejs14", "nodejs16", "dotnetcore", "ruby2", "go1.x", "java8")


def _pag(client, op, key, **kw):
    out = []
    for page in client.get_paginator(op).paginate(**kw):
        out += page.get(key, [])
    return out


def collect_region(s, region: str, E: list) -> dict:
    r: dict = {"region": region}
    eks = s.client("eks", region_name=region)
    clusters = []
    for name in safe(E, f"{region} eks list", lambda: _pag(eks, "list_clusters", "clusters"), []):
        c = safe(E, f"{region} eks {name}", lambda n=name: eks.describe_cluster(name=n)["cluster"], {})
        vpc = c.get("resourcesVpcConfig", {})
        ngs = []
        for ng in safe(E, f"{region} eks {name} ng", lambda n=name: _pag(eks, "list_nodegroups", "nodegroups", clusterName=n), []):
            d = safe(E, f"{region} eks {name}/{ng}",
                     lambda n=name, g=ng: eks.describe_nodegroup(clusterName=n, nodegroupName=g)["nodegroup"], {})
            sc = d.get("scalingConfig", {})
            ngs.append({"name": ng, "version": d.get("version"), "release": d.get("releaseVersion"),
                        "status": d.get("status"), "ami": d.get("amiType"), "instance_types": d.get("instanceTypes"),
                        "capacity": d.get("capacityType"),
                        "scaling": f"{sc.get('minSize')}/{sc.get('desiredSize')}/{sc.get('maxSize')}"})
        addons = {}
        for ad in safe(E, f"{region} eks {name} addons", lambda n=name: _pag(eks, "list_addons", "addons", clusterName=n), []):
            addons[ad] = safe(E, f"{region} eks {name} addon {ad}",
                              lambda n=name, a=ad: eks.describe_addon(clusterName=n, addonName=a)["addon"], {}).get("addonVersion")
        clusters.append({"name": name, "version": c.get("version"), "platform": c.get("platformVersion"),
                         "status": c.get("status"), "public_endpoint": vpc.get("endpointPublicAccess"),
                         "public_cidrs": vpc.get("publicAccessCidrs"),
                         "logging": [t for lg in c.get("logging", {}).get("clusterLogging", []) if lg.get("enabled")
                                     for t in lg.get("types", [])],
                         "nodegroups": ngs, "addons": addons})
    r["eks"] = clusters

    ec2 = s.client("ec2", region_name=region)
    inst = [i for res in safe(E, f"{region} ec2", lambda: _pag(ec2, "describe_instances", "Reservations"), [])
            for i in res.get("Instances", [])]
    r["ec2"] = {"by_state": dict(Counter(i["State"]["Name"] for i in inst)),
                "running_by_type": dict(Counter(i["InstanceType"] for i in inst if i["State"]["Name"] == "running").most_common(10)),
                "untagged_running": sum(1 for i in inst if i["State"]["Name"] == "running" and not i.get("Tags"))}
    vpcs = safe(E, f"{region} vpcs", lambda: _pag(ec2, "describe_vpcs", "Vpcs"), [])
    r["network"] = {
        "vpcs": [{"id": v["VpcId"], "cidr": v.get("CidrBlock"), "default": v.get("IsDefault"),
                  "name": next((t["Value"] for t in v.get("Tags", []) if t["Key"] == "Name"), None)} for v in vpcs],
        "peerings": len(safe(E, f"{region} peering", lambda: _pag(ec2, "describe_vpc_peering_connections", "VpcPeeringConnections"), [])),
        "transit_gateways": len(safe(E, f"{region} tgw", lambda: _pag(ec2, "describe_transit_gateways", "TransitGateways"), [])),
        "vpn_connections": len(safe(E, f"{region} vpn", lambda: ec2.describe_vpn_connections().get("VpnConnections", []), [])),
        "nat_gateways": len(safe(E, f"{region} nat", lambda: _pag(ec2, "describe_nat_gateways", "NatGateways"), [])),
    }
    open_sg = []
    for sg in safe(E, f"{region} sgs", lambda: _pag(ec2, "describe_security_groups", "SecurityGroups"), []):
        for perm in sg.get("IpPermissions", []):
            if any(x.get("CidrIp") == "0.0.0.0/0" for x in perm.get("IpRanges", [])):
                port = perm.get("FromPort", "all")
                if port not in (80, 443):
                    open_sg.append(f"{sg['GroupId']}({sg.get('GroupName')}):{port}")
    r["sg_open_to_world"] = open_sg[:50]
    vols = safe(E, f"{region} ebs", lambda: _pag(ec2, "describe_volumes", "Volumes"), [])
    r["ebs"] = {"total": len(vols), "unattached": sum(1 for v in vols if v.get("State") == "available"),
                "unencrypted": sum(1 for v in vols if not v.get("Encrypted"))}

    rds = s.client("rds", region_name=region)
    r["rds"] = [{"id": d["DBInstanceIdentifier"], "engine": f"{d.get('Engine')} {d.get('EngineVersion')}",
                 "class": d.get("DBInstanceClass"), "multi_az": d.get("MultiAZ"), "public": d.get("PubliclyAccessible"),
                 "encrypted": d.get("StorageEncrypted"), "status": d.get("DBInstanceStatus"),
                 "backup_days": d.get("BackupRetentionPeriod"), "cluster": d.get("DBClusterIdentifier")}
                for d in safe(E, f"{region} rds", lambda: _pag(rds, "describe_db_instances", "DBInstances"), [])]

    ddb = s.client("dynamodb", region_name=region)
    r["dynamodb"] = safe(E, f"{region} dynamodb", lambda: _pag(ddb, "list_tables", "TableNames"), [])[:CAP]
    sqs = s.client("sqs", region_name=region)
    r["sqs"] = [u.rsplit("/", 1)[-1] for u in safe(E, f"{region} sqs", lambda: sqs.list_queues().get("QueueUrls", []), [])][:CAP]
    sns = s.client("sns", region_name=region)
    r["sns_topics"] = len(safe(E, f"{region} sns", lambda: _pag(sns, "list_topics", "Topics"), []))
    ec = s.client("elasticache", region_name=region)
    r["elasticache"] = [{"id": c["CacheClusterId"], "engine": f"{c.get('Engine')} {c.get('EngineVersion')}",
                         "node": c.get("CacheNodeType")}
                        for c in safe(E, f"{region} elasticache", lambda: _pag(ec, "describe_cache_clusters", "CacheClusters"), [])][:CAP]
    lam = s.client("lambda", region_name=region)
    fns = safe(E, f"{region} lambda", lambda: _pag(lam, "list_functions", "Functions"), [])
    r["lambda"] = {"count": len(fns), "names": [f["FunctionName"] for f in fns][:CAP],
                   "runtimes": dict(Counter(f.get("Runtime", "image") for f in fns)),
                   "deprecated_runtime": [f["FunctionName"] for f in fns
                                          if str(f.get("Runtime", "")).startswith(DEPRECATED_LAMBDA)][:50]}
    ecs = s.client("ecs", region_name=region)
    r["ecs_clusters"] = [a.rsplit("/", 1)[-1] for a in safe(E, f"{region} ecs", lambda: _pag(ecs, "list_clusters", "clusterArns"), [])]
    elb = s.client("elbv2", region_name=region)
    lbs = safe(E, f"{region} elbv2", lambda: _pag(elb, "describe_load_balancers", "LoadBalancers"), [])
    r["load_balancers"] = [{"name": lb["LoadBalancerName"], "type": lb.get("Type"), "scheme": lb.get("Scheme"),
                            "dns": lb.get("DNSName")} for lb in lbs][:CAP]
    apigw = s.client("apigatewayv2", region_name=region)
    r["api_gateways"] = [a.get("Name") for a in safe(E, f"{region} apigw", lambda: apigw.get_apis().get("Items", []), [])]
    return r


def collect_global(s, E: list) -> dict:
    g: dict = {}
    s3 = s.client("s3")
    g["s3_buckets"] = [b["Name"] for b in safe(E, "s3", lambda: s3.list_buckets().get("Buckets", []), [])][:CAP]
    iam = s.client("iam")
    users = safe(E, "iam users", lambda: _pag(iam, "list_users", "Users"), [])
    g["iam_users"] = len(users)
    old, now = [], utc_now()
    for u in users[:CAP]:
        for k in safe(E, f"iam keys {u['UserName']}", lambda n=u["UserName"]: iam.list_access_keys(UserName=n)["AccessKeyMetadata"], []):
            age = (now - k["CreateDate"]).days
            if k.get("Status") == "Active" and age > OLD_KEY_DAYS:
                old.append(f"{u['UserName']}:{age}d")
    g["iam_active_keys_older_than_90d"] = old
    summary = safe(E, "iam summary", lambda: iam.get_account_summary()["SummaryMap"], {})
    g["root_mfa_enabled"] = bool(summary.get("AccountMFAEnabled")) if summary else None
    r53 = s.client("route53")
    zones = safe(E, "route53", lambda: _pag(r53, "list_hosted_zones", "HostedZones"), [])
    g["route53_zones"] = [{"name": z["Name"].rstrip("."), "private": z.get("Config", {}).get("PrivateZone"),
                           "records": z.get("ResourceRecordSetCount")} for z in zones]
    cf = s.client("cloudfront")
    dist = safe(E, "cloudfront", lambda: cf.list_distributions().get("DistributionList", {}).get("Items", []), [])
    g["cloudfront"] = [{"id": d["Id"], "aliases": d.get("Aliases", {}).get("Items", []),
                        "origins": [o["DomainName"] for o in d.get("Origins", {}).get("Items", [])]} for d in dist]
    # Cost Explorer: last 30 days by service (requires ce:GetCostAndUsage; costs $0.01 per call)
    ce = s.client("ce", region_name="us-east-1")
    end = utc_now().date()
    start = end - dt.timedelta(days=30)
    res = safe(E, "cost explorer", lambda: ce.get_cost_and_usage(
        TimePeriod={"Start": start.isoformat(), "End": end.isoformat()}, Granularity="MONTHLY",
        Metrics=["UnblendedCost"], GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}]), {})
    costs: Counter = Counter()
    for period in res.get("ResultsByTime", []):
        for grp in period.get("Groups", []):
            costs[grp["Keys"][0]] += float(grp["Metrics"]["UnblendedCost"]["Amount"])
    g["cost_30d_by_service"] = {k: round(v, 2) for k, v in costs.most_common(12)}
    g["cost_30d_total"] = round(sum(costs.values()), 2) if costs else None
    return g


def security_signals(snap: dict) -> list[str]:
    sig, g = [], snap["global"]
    if g.get("root_mfa_enabled") is False:
        sig.append("root account MFA is NOT enabled")
    if g.get("iam_active_keys_older_than_90d"):
        sig.append(f"{len(g['iam_active_keys_older_than_90d'])} active IAM access keys older than 90d")
    for r in snap["regions"]:
        reg = r["region"]
        for c in r.get("eks", []):
            if c.get("public_endpoint") and "0.0.0.0/0" in (c.get("public_cidrs") or []):
                sig.append(f"{reg} EKS {c['name']}: public API endpoint open to 0.0.0.0/0")
            if not c.get("logging"):
                sig.append(f"{reg} EKS {c['name']}: control plane logging disabled")
        for d in r.get("rds", []):
            if d.get("public"):
                sig.append(f"{reg} RDS {d['id']}: publicly accessible")
            if d.get("encrypted") is False:
                sig.append(f"{reg} RDS {d['id']}: storage not encrypted")
            if d.get("backup_days") == 0:
                sig.append(f"{reg} RDS {d['id']}: automated backups disabled")
        if r.get("sg_open_to_world"):
            sig.append(f"{reg}: {len(r['sg_open_to_world'])} SG rules open to 0.0.0.0/0 (non 80/443)")
        if r.get("ebs", {}).get("unencrypted"):
            sig.append(f"{reg}: {r['ebs']['unencrypted']} unencrypted EBS volumes")
        if r.get("lambda", {}).get("deprecated_runtime"):
            sig.append(f"{reg}: {len(r['lambda']['deprecated_runtime'])} Lambda functions on deprecated runtimes")
    return sig


def hygiene_signals(snap: dict) -> list[str]:
    out = []
    for r in snap["regions"]:
        if r.get("ebs", {}).get("unattached"):
            out.append(f"{r['region']}: {r['ebs']['unattached']} unattached EBS volumes (cost)")
        if r.get("ec2", {}).get("untagged_running"):
            out.append(f"{r['region']}: {r['ec2']['untagged_running']} running EC2 instances without tags")
        for d in r.get("rds", []):
            if d.get("multi_az") is False:
                out.append(f"{r['region']} RDS {d['id']}: single-AZ")
    return out


def summarize(s: dict) -> list[str]:
    lines = [f"aws {s['account_name']} ({s['account']}) regions={','.join(r['region'] for r in s['regions'])}"]
    for r in s["regions"]:
        for c in r.get("eks", []):
            lines.append(f"  EKS {c['name']} v{c['version']} nodegroups={len(c['nodegroups'])}")
        lines.append(f"  {r['region']}: ec2={r['ec2']['by_state']} rds={len(r['rds'])} lambda={r['lambda']['count']} "
                     f"sqs={len(r['sqs'])} lbs={len(r['load_balancers'])}")
    if s["global"].get("cost_30d_total") is not None:
        lines.append(f"  cost 30d: ${s['global']['cost_30d_total']}")
    lines += [f"  ! {x}" for x in s["security_signals"][:8]]
    if s["errors"]:
        lines.append(f"  collector errors: {len(s['errors'])} – {s['errors'][0][:140]}")
    return lines


def run(p: Project, args) -> list[str]:
    try:
        import boto3
    except ImportError:
        return ["aws: boto3 not installed (pip install -r requirements.txt)"]
    out = []
    accounts = p.cfg("aws", "accounts", default=[]) or []
    if args.account:
        accounts = [a for a in accounts if a.get("name") == args.account]
    if not accounts:
        return ["aws: no accounts configured in project.yaml"]
    for acct in accounts:
        E: list[str] = []
        sess = boto3.Session(profile_name=acct["profile"]) if acct.get("profile") else boto3.Session()
        ident = safe(E, "sts", lambda s=sess: s.client("sts").get_caller_identity(), {})
        if not ident:
            out.append(f"aws {acct.get('name')}: cannot authenticate – {'; '.join(E)[:200]}")
            continue
        regions = acct.get("regions") or [sess.region_name or "eu-central-1"]
        snap = {"kind": "aws", "account_name": acct.get("name"), "account": ident.get("Account"),
                "caller": ident.get("Arn"), "regions": [collect_region(sess, r, E) for r in regions],
                "global": collect_global(sess, E), "errors": E}
        snap["security_signals"] = security_signals(snap)
        snap["hygiene_signals"] = hygiene_signals(snap)
        path = write_snapshot(p, "aws", acct.get("name") or ident["Account"], snap)
        out += summarize(snap) + [f"  saved {path.name}"]
    return out
