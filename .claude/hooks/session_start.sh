#!/usr/bin/env bash
# SessionStart hook: whatever this prints is added to Claude's context.
# Budget: keep the total under ~2K tokens (~150 lines). Everything else is loaded on demand.
set -uo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$ROOT" || exit 0

NAME="$(sed -n 's/^name:[[:space:]]*//p' project.yaml 2>/dev/null | head -1)"
echo "=== platform-brain: project ${NAME:-?} (auto-loaded context) ==="
echo

if [[ -f work/NOW.md ]]; then
  echo "--- work/NOW.md ---"
  head -n 40 work/NOW.md
  echo
fi

if [[ -x ./pb ]]; then
  echo "--- open tasks (top 8) ---"
  ./pb task list --status in-progress,blocked,todo --compact 2>/dev/null | head -n 8 || true
  echo
fi

if [[ -f state/SUMMARY.md ]]; then
  echo "--- state/SUMMARY.md (first 60 lines) ---"
  head -n 60 state/SUMMARY.md
  # Warn when facts are stale
  if [[ -n "$(find state/SUMMARY.md -mmin +1440 2>/dev/null)" ]]; then
    echo
    echo "NOTE: state/SUMMARY.md is older than 24h. Suggest './pb snapshot' before relying on it."
  fi
  echo
fi

echo "Index of project knowledge: knowledge/INDEX.md (open only what you need)."
exit 0
