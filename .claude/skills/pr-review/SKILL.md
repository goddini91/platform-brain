---
name: pr-review
description: Review a pull request against its task (T-NNN), security, architecture principles, reliability and tests, and produce a concise PR description, one review comment and a verdict. Use in the CI pipeline (pb-pr-review workflow) or locally when the user asks to review a PR or their branch.
---
# PR review

You produce three outputs. A human reads them and decides – you never approve, merge or push.

## 1. Gather (cheap first)
- **CI mode:** read `/tmp/pb/pr-context.md` (already built). **Local mode:** run
  `./pb pr context <repo-path> --base origin/main` (add `--plan plan.json` if there is a plan), then read it.
- The bundle has: linked task (goal, next items, findings), changed files, risk flags, affected
  catalog services (tier, data class, SLO), principles, `pb check` results, terraform plan risk.
- Read the diff selectively from `/tmp/pb/pr.diff` (or `git diff base...HEAD -- <file>`): start with
  files behind risk flags and the biggest changes. Don't read lockfiles or generated code.
- Open project knowledge only when needed: the task file, the affected service yaml, an ADR the change touches.

## 2. Review in this order
1. **Task fit** – does the change do what the task's Goal/Next says? Anything missing or out of scope?
   No task id → finding ("link a task"), verdict at most 💬.
2. **Security** – see `references/checklist.md` § Security. Secrets, IAM wildcards, public exposure,
   unencrypted data, injection, auth bypass, new dependencies/images from unknown sources.
3. **Architecture** – against principles in the bundle: IaC-only, managed state, least privilege,
   multi-AZ for tier 1, tagging, no new single points of failure, consistency with ADRs.
4. **Reliability & ops** – rollout safety (PDB, probes, resources, migrations backward-compatible),
   rollback path, alerts/SLO impact for affected services, blast radius from the plan.
5. **Correctness & tests** – logic errors, edge cases, tests for new behaviour, failing checks.

Severity: **blocker** (must fix: security hole, data loss, outage risk, failing required check, wrong task),
**should fix** (real problem, not dangerous now), **nit** (style/naming – collapsed).
Only report what you can point to with `file:line` and a concrete fix. Don't repeat linter output
line by line – summarise failed checks in the Checks line.

## 3. Write outputs (follow the `writing` skill; templates in its `references/pr.md`)
- `pr-description.md` – ≤ 15 lines, What/Why/Changes/Risk/Rollout/Verified. Describe the change as it
  is, based on the diff, not on the author's claims. Keep useful facts from the author's description.
- `pr-review.md` – ≤ 25 lines + collapsed nits. Header line with verdict and risk, task-fit line,
  blockers, should-fix, checks line.
- `pr-verdict.json` –
  `{"verdict": "approve|changes|discuss", "risk": "low|medium|high", "task_fit": "full|partial|unclear|none",
    "blockers": N, "should_fix": N, "nits": N}`
  - `approve` (✅ looks good): no blockers, ≤ 2 should-fix, checks green.
  - `changes` (🔧): any blocker, or failing required check.
  - `discuss` (💬): no task, unclear intent, or an architecture decision that needs an ADR/human call.

CI mode: write the files to `/tmp/pb/`. Local mode: write them to `/tmp/pb/`, show the review to the
user; publishing is `./pb pr publish --pr N` (posts to GitHub – only after the user says so).

## Don'ts
- Don't approve, request changes via API, merge, push, or commit.
- Don't pad: no praise paragraphs, no "overall this looks good" summaries, no restating the diff.
- Don't invent context: if the plan or a check didn't run, say "not run".
