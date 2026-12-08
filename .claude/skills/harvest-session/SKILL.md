---
name: harvest-session
description: Save work state at the end of a session, before /compact, or when the user says "harvest", "save progress", "wrap up", "закінчуємо". Updates task files, work/NOW.md and the journal, and proposes knowledge updates (runbooks, ADRs, catalog).
---
# Harvest session

Goal: the next session (with zero memory) continues from files alone. Be terse – these files are
loaded into future context. Follow the `writing` skill budgets.

1. **What did this session touch?** Tasks, systems, decisions, important commands. `git status`, `git diff --stat`.
2. **Task files:** tick Done, rewrite Next (first item actionable now), add Findings (non-obvious facts:
   real causes, versions that matter, intentional oddities). Status via `./pb task start|block|close`.
   Untracked work → `./pb task new ...`.
3. **`work/NOW.md`:** rewrite (don't append), ≤ 40 lines: focus, blockers, next step, hot signals, date.
4. **Journal** `work/journal/YYYY-MM.md`: `- YYYY-MM-DD T-NNN: <what>; <finding>. Next: <step>.` (1–2 lines)
5. **Propose knowledge promotion** (ask, don't silently write): runbook for repeatable fixes, ADR for
   decisions with alternatives, catalog updates (owner, dependency, alert, SLO). After writing, add
   a line to `knowledge/INDEX.md` or re-run `./pb map build`.
6. **Suggest a commit** (don't push): `git add work/ knowledge/ && git commit -m "work: T-NNN <summary>"`.

Reply: saved files (1 line), proposed knowledge updates, next step. No secrets, no raw logs in files.
