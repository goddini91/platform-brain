#!/usr/bin/env python3
"""PreToolUse guard for Bash commands.

Reads the hook payload from stdin and decides:
  deny  - catastrophic or irreversible (destroy, delete namespace, rm -rf /, ...)
  ask   - mutates live infra (apply, delete, scale, helm upgrade, mutating aws calls)
  allow - everything else (no output, normal permission flow continues)

Deterministic on purpose: CLAUDE.md is advice, this hook is enforcement.
Disable for a session with PB_GUARD=off (not recommended).
Extend by editing the rule tables below; run `python3 tests/test_guard.py` after.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys

DENY, ASK, ALLOW = "deny", "ask", "allow"
RANK = {ALLOW: 0, ASK: 1, DENY: 2}

# Flags that consume the next token as their value (so it is not mistaken for a verb).
KUBECTL_VALUE_FLAGS = {"-n", "--namespace", "--context", "--kubeconfig", "--cluster",
                       "--user", "-l", "--selector", "-o", "--output", "-f", "--filename",
                       "-c", "--container", "--as", "--token", "-s", "--server"}
HELM_VALUE_FLAGS = {"-n", "--namespace", "--kube-context", "--kubeconfig", "-f",
                    "--values", "--set", "--version", "-o", "--output"}
AWS_VALUE_FLAGS = {"--profile", "--region", "--output", "--endpoint-url", "--query",
                   "--color", "--cli-read-timeout", "--cli-connect-timeout", "--ca-bundle"}
TF_VALUE_FLAGS: set[str] = set()  # terraform global flags use -flag=value form

KUBECTL_ASK = {"apply", "create", "delete", "patch", "edit", "replace", "scale",
               "drain", "cordon", "uncordon", "taint", "label", "annotate", "set",
               "exec", "cp", "autoscale", "expose", "run", "debug", "certificate"}
KUBECTL_ROLLOUT_ASK = {"restart", "undo", "pause", "resume"}
HELM_ASK = {"install", "upgrade", "uninstall", "delete", "rollback", "push", "registry"}
TF_ASK = {"apply", "import", "taint", "untaint", "force-unlock", "refresh"}
TF_STATE_ASK = {"rm", "mv", "push", "replace-provider"}
AWS_MUTATING_PREFIXES = ("create-", "delete-", "put-", "update-", "terminate-", "stop-",
                         "start-", "modify-", "attach-", "detach-", "run-", "reboot-",
                         "revoke-", "authorize-", "associate-", "disassociate-", "tag-",
                         "untag-", "set-", "remove-", "add-", "register-", "deregister-",
                         "enable-", "disable-", "replace-", "reset-", "restore-",
                         "cancel-", "invoke", "send-", "publish", "import-", "release-",
                         "allocate-", "accept-", "reject-", "rotate-", "copy-")
AWS_S3_ASK = {"cp", "mv", "rm", "sync", "mb", "website", "presign"}

TOOLS = {"kubectl", "helm", "terraform", "tofu", "terragrunt", "aws", "argocd",
         "flux", "git", "rm", "eksctl", "gh", "pb", "bash", "sh", "zsh", "eval",
         "python", "perl", "ruby", "node"}
INTERPRETER_FLAGS = {"python": {"-c"}, "perl": {"-e", "-E"}, "ruby": {"-e"},
                     "node": {"-e", "--eval", "-p", "--print"}}
SHELL_OUT_RE = re.compile(r"subprocess|os\.system|os\.popen|\bexec|spawn|child_process|system\s*\(")
INFRA_TOOL_RE = re.compile(r"\b(kubectl|helm|terraform|tofu|terragrunt|aws|eksctl|argocd|flux|gh)\b")
STRING_LITERAL_RE = re.compile(r"""'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)\"""", re.S)
WRAPPERS = {"sudo", "env", "xargs", "time", "nohup", "nice", "timeout", "watch", "exec",
            "command", "doas", "aws-vault", "granted", "assume"}


def positionals(tokens: list[str], value_flags: set[str]) -> list[str]:
    """Return non-flag tokens, skipping values of flags that take one."""
    out, skip = [], False
    for tok in tokens:
        if skip:
            skip = False
            continue
        if tok.startswith("-"):
            if "=" not in tok and tok in value_flags:
                skip = True
            continue
        out.append(tok)
    return out


def check_kubectl(args):
    pos = positionals(args, KUBECTL_VALUE_FLAGS)
    if not pos:
        return ALLOW, ""
    verb = pos[0]
    if verb == "delete":
        if len(pos) > 1 and pos[1] in {"namespace", "namespaces", "ns", "node", "nodes",
                                       "crd", "crds", "customresourcedefinition", "pv",
                                       "persistentvolume", "persistentvolumes"}:
            return DENY, f"kubectl delete {pos[1]} is irreversible – run it yourself if intended"
        if "--all" in args or "--all-namespaces" in args or "-A" in args:
            return DENY, "kubectl delete with --all/-A is too broad – run it yourself if intended"
    if verb == "rollout" and len(pos) > 1 and pos[1] in KUBECTL_ROLLOUT_ASK:
        return ASK, f"kubectl rollout {pos[1]} changes running workloads"
    if verb in KUBECTL_ASK:
        return ASK, f"kubectl {verb} mutates the cluster"
    return ALLOW, ""


def check_helm(args):
    pos = positionals(args, HELM_VALUE_FLAGS)
    if pos and pos[0] in HELM_ASK:
        return ASK, f"helm {pos[0]} changes a release"
    return ALLOW, ""


def check_terraform(tool, args):
    pos = positionals(args, TF_VALUE_FLAGS)
    if tool == "terragrunt" and pos and pos[0] in {"run-all", "run"}:
        pos = pos[1:]
    if not pos:
        return ALLOW, ""
    verb = pos[0]
    if verb == "destroy" or (verb == "apply" and "-destroy" in args):
        return DENY, f"{tool} destroy is irreversible – run it yourself if intended"
    if verb == "apply" and any(a in {"-auto-approve", "--auto-approve"} for a in args):
        return DENY, f"{tool} apply -auto-approve skips review – run a plan, then apply yourself"
    if verb == "state" and len(pos) > 1 and pos[1] in TF_STATE_ASK:
        return ASK, f"{tool} state {pos[1]} rewrites state"
    if verb in TF_ASK:
        return ASK, f"{tool} {verb} changes infrastructure or state"
    if verb == "workspace" and len(pos) > 1 and pos[1] == "delete":
        return ASK, f"{tool} workspace delete"
    return ALLOW, ""


def check_aws(args):
    pos = positionals(args, AWS_VALUE_FLAGS)
    if len(pos) < 2:
        return ALLOW, ""
    service, op = pos[0], pos[1]
    if service == "s3":
        if op == "rb":
            return DENY, "aws s3 rb removes a bucket – run it yourself if intended"
        if op == "rm" and "--recursive" in args:
            return DENY, "aws s3 rm --recursive – run it yourself if intended"
        if op in AWS_S3_ASK:
            return ASK, f"aws s3 {op} writes or deletes objects"
        return ALLOW, ""
    if op.startswith(("delete-", "terminate-")) and service in {"rds", "eks", "dynamodb",
                                                                "kms", "organizations",
                                                                "route53", "iam"}:
        return ASK, f"aws {service} {op} is destructive – double-check the target"
    if op.startswith(AWS_MUTATING_PREFIXES):
        return ASK, f"aws {service} {op} mutates AWS resources"
    return ALLOW, ""


def check_git(args):
    pos = positionals(args, set())
    if pos and pos[0] == "push":
        rest = pos[1:]
        force_long = ("--force", "--force-with-lease", "--force-if-includes")
        for a in args:
            short = re.fullmatch(r"-[A-Za-z]+", a)
            if a.startswith(force_long) or a.startswith("+") or (short and "f" in a):
                return ASK, "git force-push rewrites remote history"
        if any(a == "--delete" or (re.fullmatch(r"-[A-Za-z]+", a) and "d" in a) for a in args) or \
                any(r.startswith(":") for r in rest):
            return ASK, "git push deletes a remote branch"
    if pos and pos[0] == "reset" and "--hard" in args:
        return ASK, "git reset --hard discards local changes"
    return ALLOW, ""


def check_inline_code(tool, args):
    """Inline interpreter code (python -c, perl -e, ...): scan string literals and shell-outs."""
    flags = INTERPRETER_FLAGS.get(tool, set())
    code = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in flags), None)
    if code is None:
        return ALLOW, ""
    decision, reasons = ALLOW, []
    for m in STRING_LITERAL_RE.finditer(code):
        d, why = evaluate(m.group(1) if m.group(1) is not None else m.group(2), 1)
        if RANK[d] > RANK[decision]:
            decision = d
        if why:
            reasons.append(why)
    if RANK[decision] < RANK[ASK] and SHELL_OUT_RE.search(code) and INFRA_TOOL_RE.search(code):
        return ASK, "inline script shells out to infra tools"
    return decision, "; ".join(reasons)


def check_rm(args):
    flags = "".join(a for a in args if a.startswith("-") and not a.startswith("--"))
    recursive = "r" in flags.lower() or "--recursive" in args
    targets = [a for a in args if not a.startswith("-")]
    dangerous = {"/", "/*", "~", "~/", "$HOME", "${HOME}", ".", "..", "*"}
    if recursive and any(t in dangerous or t.rstrip("/") in {"", "~", "$HOME"} for t in targets):
        return DENY, "rm -r on a root/home/current directory"
    return ALLOW, ""


def check_simple(tool, args):
    pos = positionals(args, {"--context", "-n", "--namespace", "--server"})
    if tool == "argocd" and len(pos) > 1 and pos[0] == "app" and pos[1] in {
            "sync", "delete", "rollback", "set", "patch", "terminate-op"}:
        return ASK, f"argocd app {pos[1]} changes a deployed app"
    if tool == "flux" and pos and pos[0] in {"suspend", "resume", "delete", "uninstall"}:
        return ASK, f"flux {pos[0]} changes reconciliation"
    if tool == "eksctl" and pos and pos[0] in {"create", "delete", "upgrade", "scale",
                                               "drain", "set", "unset", "update"}:
        return ASK, f"eksctl {pos[0]} changes the cluster"
    return ALLOW, ""


def check_gh(args):
    pos = positionals(args, {"-R", "--repo", "-b", "--body", "-t", "--title", "-m", "--message", "-X", "--method"})
    if not pos:
        return ALLOW, ""
    if pos[0] == "repo" and len(pos) > 1 and pos[1] in {"delete", "archive", "rename"}:
        return DENY, f"gh repo {pos[1]} – run it yourself if intended"
    if pos[0] == "pr" and len(pos) > 1 and pos[1] in {"merge", "close", "create", "comment", "review", "edit", "ready"}:
        return ASK, f"gh pr {pos[1]} acts on GitHub on the user's behalf"
    if pos[0] == "issue" and len(pos) > 1 and pos[1] in {"create", "comment", "close", "edit", "delete"}:
        return ASK, f"gh issue {pos[1]} acts on GitHub on the user's behalf"
    if pos[0] in {"release", "workflow", "run", "secret", "variable"} and len(pos) > 1 and \
            pos[1] in {"create", "delete", "edit", "run", "cancel", "rerun", "set", "upload", "enable", "disable"}:
        return ASK, f"gh {pos[0]} {pos[1]} changes GitHub state"
    if pos[0] == "api":
        method = next((args[i + 1] for i, x in enumerate(args[:-1]) if x in {"-X", "--method"}), "GET").upper()
        if method != "GET" or any(x in {"-f", "-F", "--field", "--raw-field", "--input"} for x in args):
            return ASK, "gh api write call"
    return ALLOW, ""


def split_segments(command: str) -> list[str]:
    """Split on shell control operators outside quotes (also at $( and ` everywhere).

    Not a full shell parser; good enough for a guard.
    """
    segs, cur, quote, i = [], [], "", 0
    while i < len(command):
        c = command[i]
        if c == "\\" and quote != "'" and i + 1 < len(command):
            cur.append(command[i:i + 2])
            i += 2
            continue
        if quote:
            if c == quote:
                quote = ""
            elif quote == '"' and (c == "`" or command.startswith("$(", i)):
                segs.append("".join(cur))
                cur = []
                i += 2 if c == "$" else 1
                continue
            cur.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
        elif c in ";|&\n" and (c != "&" or command.startswith("&&", i)):
            segs.append("".join(cur))
            cur = []
            i += 2 if command[i:i + 2] in ("||", "&&") else 1
            continue
        elif c == "`" or command.startswith("$(", i):
            segs.append("".join(cur))
            cur = []
            i += 2 if c == "$" else 1
            continue
        cur.append(c)
        i += 1
    segs.append("".join(cur))
    return [s for s in segs if s.strip()]


def evaluate_segment(segment: str, depth: int = 0):
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        tokens = segment.split()
    # Find the command word: skip VAR=value assignments and wrapper commands
    # (sudo, env, xargs, timeout 30, ...). Words elsewhere (echo terraform destroy) are data.
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        base = os.path.basename(tok)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok) or tok.startswith("-"):
            i += 1
            continue
        if base in {"aws-vault", "granted", "assume"} and "--" in tokens[i:]:
            i = tokens.index("--", i) + 1  # aws-vault exec prod -- <cmd>
            continue
        if base in WRAPPERS:
            i += 1
            if base in {"timeout", "nice", "watch"} and i < len(tokens) and re.match(r"^[\d.]+[smhd]?$", tokens[i]):
                i += 1
            continue
        break
    for i, tok in list(enumerate(tokens))[i:i + 1]:
        tool = os.path.basename(tok)
        if re.fullmatch(r"python[\d.]*", tool):
            tool = "python"
        if tool not in TOOLS:
            continue
        args = tokens[i + 1:]
        if tool in {"bash", "sh", "zsh"}:
            if "-c" in args and depth < 3:
                idx = args.index("-c")
                if idx + 1 < len(args):
                    return evaluate(args[idx + 1], depth + 1)
            continue
        if tool == "eval":
            if depth < 3 and args:
                return evaluate(" ".join(args), depth + 1)
            continue
        if tool in INTERPRETER_FLAGS or tool == "python":
            return check_inline_code(tool, args)
        if tool == "kubectl":
            return check_kubectl(args)
        if tool == "helm":
            return check_helm(args)
        if tool in {"terraform", "tofu", "terragrunt"}:
            return check_terraform(tool, args)
        if tool == "aws":
            return check_aws(args)
        if tool == "git":
            return check_git(args)
        if tool == "rm":
            return check_rm(args)
        if tool == "gh":
            return check_gh(args)
        if tool == "pb":
            pos = positionals(args, set())
            if pos[:2] == ["pr", "publish"] and "--dry-run" not in args:
                return ASK, "pb pr publish posts to GitHub (PR body, label, review comment)"
            return ALLOW, ""
        return check_simple(tool, args)
    return ALLOW, ""


def evaluate(command: str, depth: int = 0):
    decision, reasons = ALLOW, []
    for seg in split_segments(command):
        d, why = evaluate_segment(seg, depth)
        if RANK[d] > RANK[decision]:
            decision = d
        if why:
            reasons.append(why)
    return decision, "; ".join(reasons)


def main() -> int:
    if os.environ.get("PB_GUARD", "").lower() == "off":
        return 0
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    command = (payload.get("tool_input") or {}).get("command", "")
    decision, reason = evaluate(command)
    if decision == ALLOW:
        return 0
    prefix = "[platform-brain guard] "
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": prefix + reason + (
                ". Explain the change and blast radius, then let the human decide."
                if decision == ASK else
                ". Propose the exact command to the human instead of running it."),
        }
    }
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
