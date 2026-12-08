#!/usr/bin/env python3
"""Self-test for .claude/hooks/guard_bash.py. Run: python3 tests/test_guard.py"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / ".claude" / "hooks" / "guard_bash.py"
spec = importlib.util.spec_from_file_location("guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

CASES = [
    # (command, expected decision)
    ("kubectl get pods -A", "allow"),
    ("kubectl --context prod -n payments logs deploy/api --tail=100", "allow"),
    ("kubectl -n payments describe pod api-123", "allow"),
    ("kubectl rollout status deploy/api", "allow"),
    ("kubectl --context prod delete pod api-123", "ask"),
    ("kubectl -n web scale deploy/nginx --replicas=5", "ask"),
    ("kubectl rollout restart deploy/api", "ask"),
    ("kubectl apply -f k8s/", "ask"),
    ("kubectl delete ns payments", "deny"),
    ("kubectl delete pods --all -n web", "deny"),
    ("kubectl get pods -o name | xargs kubectl delete", "ask"),
    ("terraform plan -out tf.plan", "allow"),
    ("terraform -chdir=envs/prod plan", "allow"),
    ("terraform state list", "allow"),
    ("terraform apply tf.plan", "ask"),
    ("terraform apply -auto-approve", "deny"),
    ("terraform destroy", "deny"),
    ("terraform apply -destroy", "deny"),
    ("terraform state rm module.x", "ask"),
    ("terragrunt run-all apply", "ask"),
    ("tofu destroy -target=aws_instance.x", "deny"),
    ("helm list -A", "allow"),
    ("helm -n web upgrade nginx ingress-nginx/ingress-nginx", "ask"),
    ("aws eks describe-cluster --name prod", "allow"),
    ("aws --profile prod --region eu-central-1 ec2 describe-instances", "allow"),
    ("aws ec2 terminate-instances --instance-ids i-123", "ask"),
    ("aws rds delete-db-instance --db-instance-identifier x", "ask"),
    ("aws s3 ls s3://bucket", "allow"),
    ("aws s3 cp file s3://bucket/", "ask"),
    ("aws s3 rm s3://bucket --recursive", "deny"),
    ("aws s3 rb s3://bucket --force", "deny"),
    ("aws iam list-users", "allow"),
    ("aws iam create-access-key --user-name x", "ask"),
    ("git status && git push --force origin main", "ask"),
    ("git push origin feature", "allow"),
    ("rm -rf /tmp/pb/x", "allow"),
    ("rm -rf /", "deny"),
    ("rm -rf ~", "deny"),
    ("bash -c 'terraform destroy'", "deny"),
    ("cd envs/prod && terraform init && terraform apply", "ask"),
    ("argocd app sync payments", "ask"),
    ("argocd app get payments", "allow"),
    ("grep -rn 'kubectl delete' docs/", "allow"),
    ("echo terraform destroy", "allow"),
    ("sudo kubectl delete pod x", "ask"),
    ("AWS_PROFILE=prod terraform apply", "ask"),
    ("timeout 30 kubectl apply -f x.yaml", "ask"),
    ("aws-vault exec prod -- terraform destroy", "deny"),
    ("env KUBECONFIG=/tmp/k kubectl drain node-1", "ask"),
    ("git commit -m 'terraform destroy cleanup'", "allow"),
    ("gh pr list -R acme/infra", "allow"),
    ("gh pr view 12", "allow"),
    ("gh pr create --title x --body y", "ask"),
    ("gh pr merge 12 --squash", "ask"),
    ("gh repo delete acme/old --yes", "deny"),
    ("gh api repos/acme/infra/pulls", "allow"),
    ("gh api -X POST repos/acme/infra/issues -f title=x", "ask"),
    ("./pb snapshot", "allow"),
    ("./pb check --base origin/main", "allow"),
    ("./pb pr publish --pr 12", "ask"),
    ("./pb pr publish --pr 12 --dry-run", "allow"),
    ("./pb pr context .", "allow"),
    # force-push / delete variants
    ("git push --force-with-lease=main origin main", "ask"),
    ("git push --force-if-includes origin main", "ask"),
    ("git push -fu origin main", "ask"),
    ("git push origin --delete main", "ask"),
    ("git push -d origin main", "ask"),
    ("git push origin :main", "ask"),
    ("git push origin main", "allow"),
    ("git push -u origin T-001-x", "allow"),
    # eval
    ('eval "terraform destroy"', "deny"),
    ("eval terraform destroy", "deny"),
    ("eval echo hi", "allow"),
    # inline interpreter code
    ("python3 -c \"import os; os.system('kubectl delete ns prod')\"", "deny"),
    ("python -c \"import os; os.system('kubectl delete pod x')\"", "ask"),
    ("perl -e 'system(\"terraform destroy\")'", "deny"),
    ("ruby -e 'system(\"helm uninstall x\")'", "ask"),
    ("node -e \"require('child_process').execSync('aws s3 rb s3://x')\"", "deny"),
    ("python3 -c \"import subprocess; subprocess.run(['kubectl', 'get', 'pods'])\"", "ask"),
    ("python3 -c \"print(1)\"", "allow"),
    ("python3 script.py", "allow"),
    # quoted separators stay inside the quotes
    ("bash -c \"kubectl get pods; terraform destroy\"", "deny"),
    ("echo \"a; b\" | cat", "allow"),
]


def run_hook(command: str) -> str:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    res = subprocess.run([sys.executable, str(GUARD)], input=payload, capture_output=True, text=True)
    if not res.stdout.strip():
        return "allow"
    return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"]


def main() -> int:
    failed = 0
    for cmd, expected in CASES:
        got, _ = guard.evaluate(cmd)
        if got != expected:
            failed += 1
            print(f"FAIL  {expected:>5} expected, got {got:>5}: {cmd}")
    # end-to-end through stdin/stdout for a few cases
    for cmd, expected in [("kubectl get pods", "allow"), ("terraform destroy", "deny"),
                          ("kubectl apply -f x.yaml", "ask")]:
        got = run_hook(cmd)
        if got != expected:
            failed += 1
            print(f"FAIL e2e {expected} expected, got {got}: {cmd}")
    print(f"guard: {len(CASES) + 3 - failed}/{len(CASES) + 3} passed")
    return 1 if failed else 0


def test_main() -> None:
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
