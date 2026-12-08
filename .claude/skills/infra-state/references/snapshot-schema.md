# Snapshot schema (state/snapshots/<kind>-<series>-<UTC>.json)

| kind | key fields |
|---|---|
| `aws` | `account_name, account, regions[].{eks[], ec2, network{vpcs,peerings,transit_gateways,nat_gateways}, sg_open_to_world[], ebs, rds[], dynamodb[], sqs[], elasticache[], lambda{count,names,runtimes,deprecated_runtime}, ecs_clusters, load_balancers[], api_gateways}`, `global.{s3_buckets[], iam_users, iam_active_keys_older_than_90d[], root_mfa_enabled, route53_zones[], cloudfront[], cost_30d_by_service{}, cost_30d_total}`, `security_signals[]`, `hygiene_signals[]`, `errors[]` |
| `k8s` | `cluster, context, server_version, nodes[]{name,ready,pressure,kubelet,instance_type,zone,nodegroup,capacity_type}, namespaces{}, pods_total, unhealthy_pods[]{ns,pod,phase,reasons,restarts,node}, top_restarts[], workloads[]{kind,ns,name,ready,images,labels,no_limits,no_probes}, degraded_workloads[], ingresses[]{ns,name,hosts,backends,class}, lb_services[], pending_pvcs[], warning_events{by_reason,recent[]}, helm_releases[], errors[]` |
| `cloudtrail` | `account_name, regions[].{days, events_scanned, truncated, by_kind{console,ci/iac,cli/sdk,root}, by_service{}, writers[]{principal,kind,events,top}, clickops[], sensitive[], access_denied{}, most_touched_resources{}}` |
| `repos` | `workspace, repos[].{name, role, git{branch,remote,last_commit,dirty,authors_90d}, scan{terraform[]{dir,root,backend,resources,resource_types,modules}, helm_charts[], argocd_apps[], ci[], alert_rules[], tests{}, codeowners, has_readme}, prs{open,stale_7d,failing,items[]}}`, `missing[]` |
| `monitoring` | `prometheus{alert_rules[], alert_rules_total, broken_rules[], firing_alerts[]{name,since,labels,summary}, targets_total, targets_down[], targets_down_by_job}`, `alertmanager{active_silences, silences[]}`, `cloudwatch[]{account,region,total,in_alarm[],no_actions}`, `firing_alerts[]` |
| `security` | `aws[]{account,region,securityhub{total,by_severity,by_control,top[]},guardduty{enabled,high,medium}}`, `repos[]{name,scanners{trivy,checkov,gitleaks}}`, `totals{critical,high,medium,low}` |
| `slo` | `slos[]{service,name,objective,window,sla,attainment,budget_remaining_pct,burn_rates{},status}` |
| `business` | `metrics[]{name,unit,value,previous,change_pct,compare,status,problems[],services[]}` |

## Minimal permissions
AWS: managed `ReadOnlyAccess` + `SecurityAudit` cover all collectors (plus `ce:GetCostAndUsage` for cost,
`cloudtrail:LookupEvents`). Kubernetes: ClusterRole `get,list` on nodes, pods, events, pvc, services,
ingresses, deployments, statefulsets, daemonsets, replicasets; `secrets` only for helm release listing
(prefer a dedicated read-only SA).
