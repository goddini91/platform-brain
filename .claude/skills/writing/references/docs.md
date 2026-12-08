# Docs that get read

## Principles
- **Answer the reader's question in the first 3 lines.** Who is this for, what does it let them do.
- **Show, don't explain:** a command with its expected output beats a paragraph.
- **Link instead of copying.** One source of truth per fact.
- **Delete stale text.** Wrong docs are worse than none; date things that rot ("Last verified: …").
- **Headings are labels, not sentences:** "Rollback", not "How to perform a rollback of the service".

## Runbook
- Title = the symptom or alert name people search for.
- Quick checks: numbered, one command each, "look for: …" in one line.
- Causes ordered by likelihood, each: confirm → fix → verify.
- Destructive steps marked and include rollback.
- History: one line per past incident with the task id.

## ADR (≤ 1 page)
Context (facts, 3–6 lines) · Decision (2–3 lines, plain) · Alternatives (one line each with why not) ·
Consequences (bullets: easier / harder / watch). No background essays.

## RFC (≤ 2 pages)
Problem with evidence → requirements → options table → recommendation → migration & rollback → open questions.
If the options table is fuller than the recommendation, the recommendation is too thin.

## README
What it is (1 line) · quick start (≤ 5 commands) · where things live (short table) · links. Everything else goes in docs/.

## Before/after example
Before (70 words):
> In order to ensure the robust operation of our services, it is important to note that the deployment process
> should be carefully followed. Additionally, it's worth mentioning that rollbacks can be performed if necessary…

After (14 words):
> Deploy: `argocd app sync payments`. Roll back: `argocd app rollback payments <rev>`. Check: error rate panel.
