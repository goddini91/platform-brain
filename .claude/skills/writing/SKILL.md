---
name: writing
description: House style for anything a human will read – PR descriptions, review comments, commit messages, docs, runbooks, ADRs, Slack/email messages, status updates. Use whenever writing text for people, so it sounds like a competent engineer wrote it and stays short enough to actually be read.
---
# Writing

Write like a senior engineer messaging a colleague: plain, specific, short.
If a reader would skim it, cut it until they wouldn't.

## Core rules
1. **Lead with the point.** First line = the conclusion, decision or ask. Context after.
2. **Specific beats general.** Names, numbers, paths, versions, links. "p99 went 180→420 ms after #482" not "performance degraded".
3. **One idea per sentence, short sentences.** Active voice. Cut adverbs and hedges.
4. **Say it once.** No intro restating the question, no closing summary of what was just said.
5. **Structure only when it helps scanning:** a list for 3+ parallel items, a table for comparisons, code blocks for commands. Otherwise prose.
6. **Match the medium's budget** (table below). Over budget → cut, don't shrink the font.
7. **Uncertainty is stated once, precisely:** "not verified on prod" – not sprinkled "might/possibly/perhaps".
8. **No emojis** except status markers the format defines (✅ 🔧 💬 in reviews).

## Length budgets
| Artifact | Budget |
|---|---|
| Commit subject | ≤ 72 chars, imperative ("Add", "Fix"), no period |
| Commit body | optional, ≤ 5 lines: why, not what |
| PR description | ≤ 15 lines (template in `references/pr.md`) |
| Review comment (whole review) | ≤ 25 lines + collapsed nits |
| Single inline comment | ≤ 3 sentences: problem, why it matters, fix |
| Slack / chat message | ≤ 5 lines; longer → link a doc |
| Status update | 3 bullets: done, next, blocked/risk |
| Runbook step | one command + one line "what to look for" |
| ADR | ≤ 1 page; RFC ≤ 2 pages |
| README section | ≤ 20 lines; link deeper docs |

## Never write (AI tells)
- Openers: "Great question", "Certainly!", "I hope this helps", "Let's dive in", "In today's fast-paced…"
- Filler: "It's important to note that", "It's worth mentioning", "In order to", "Additionally," at every sentence start
- Inflated words: leverage, utilize, robust, seamless, comprehensive, cutting-edge, delve, streamline, holistic, synergy, empower, crucial, pivotal, game-changer, elevate, navigate (the landscape)
- Empty closers: "Let me know if you have any questions", "Hope this clarifies", "Happy to help further"
- Triplets for rhythm ("fast, reliable, and scalable") when only one is meant
- "Not just X, but Y" constructions, rhetorical questions, bold on every other phrase
- Summaries that repeat the bullets above them

## Self-check before sending
- Can the first line stand alone? If the reader stops there, do they get the point?
- Delete each sentence in turn – if nothing is lost, keep it deleted.
- Any word from the "never" list? Replace with the plain word or remove.
- Within budget?

References: `references/pr.md` (PR description, review, commits), `references/docs.md`
(runbooks, ADRs, READMEs), `references/messages.md` (Slack, email, updates – sounding human).
