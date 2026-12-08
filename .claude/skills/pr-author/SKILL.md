---
name: pr-author
description: Prepare and open a pull request for the user's change – branch named after the task, local checks, concise description, PR created after confirmation. Use when the user says "open a PR", "prepare the PR", "commit and push this", or finishes work on a task.
---
# PR author

## Steps
1. **Task link.** Find the task (T-NNN) this change belongs to (`./pb task list`). No task → ask, or
   create one with `./pb task new`. Branch name: `T-042-short-slug` (`git switch -c ...`).
2. **Local checks.** `./pb check <repo> --base origin/main`. Fix failures you caused; report the rest.
   Terraform changes: run `terraform plan -out tfplan && terraform show -json tfplan > /tmp/pb/plan.json`
   and `./pb tfplan /tmp/pb/plan.json --dir <tf-dir>`. Critical items must be called out in the PR.
3. **Commits.** Imperative subject ≤ 72 chars, body = why, `Refs T-042` (see `writing` → `references/pr.md`).
   Show the user the commit list before committing if you wrote the messages.
4. **Description.** ≤ 15 lines using the template from `writing/references/pr.md`. The pipeline will
   regenerate the top summary; your text stays below it as author notes, so keep only what the
   pipeline can't know (manual steps done, why a trade-off was made).
5. **Open the PR – only after the user confirms** title, description and target branch:
   `git push -u origin HEAD` then `gh pr create --title "..." --body-file /tmp/pb/pr-body.md --base main`.
   (Both are guarded and ask for approval.)
6. **After.** `./pb task log T-042 "PR #N opened"`. The pb-pr-review pipeline posts the review; tell the
   user where to look. Don't merge.

## Don'ts
- No PR without a passing `pb check` unless the user accepts the failures explicitly.
- No force-push to shared branches; no direct pushes to main.
- No secrets in commits – if gitleaks fires, stop and tell the user.
