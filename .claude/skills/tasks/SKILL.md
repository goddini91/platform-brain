---
name: tasks
description: Manage work tasks (T-NNN) – create, start, block, log progress, close, decide what to work on next. Use when the user mentions a task id, asks "what's next / що далі", starts work that needs tracking, or reports progress or a blocker.
---
# Tasks

Task files: `work/tasks/T-NNN-slug.md` (closed → `work/done/`). Change status and log via the CLI;
edit body sections (Goal, Context, Done, Next, Findings) directly.

```bash
./pb task new "EKS 1.33 upgrade prod" --priority high --area eks,karpenter --ticket OPS-123
./pb task list            # open, sorted by status then priority   (--all, --status, --compact)
./pb task next            # top task + open Next items + blocked
./pb task show T-042
./pb task start T-042
./pb task block T-042 "waiting for maintenance window"
./pb task log T-042 "staging upgraded, addons compatible"
./pb task close T-042 --note "prod upgraded, runbook updated"
```

- **New work:** create, fill Goal (what done means) and Context (link knowledge files). ≤ 2 in progress.
- **While working:** findings as you go; keep Next actionable without re-research.
- **Branch / PR:** branch `T-042-slug` so the PR pipeline links the task automatically.
- **Closing:** reusable findings → runbook/ADR (propose to the user), then update `work/NOW.md`.
- **Gap tasks** from `pb map build --create-tasks` have `source: pb map build`; refine them before starting.
- External tracker (`ticket:`) is the source of truth for others; the file holds working context.
  Commenting on the ticket is a message on the user's behalf – show the text first.
