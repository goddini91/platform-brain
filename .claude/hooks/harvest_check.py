#!/usr/bin/env python3
"""Stop hook: nudge Claude to run harvest-session before the session ends.

Opt-in: set PB_HARVEST_ON_STOP=1 (e.g. in .claude/settings.local.json "env").
Fires only when the repo has uncommitted changes outside work/ and work/NOW.md
was not touched in the last 30 minutes. Never fires twice in a row
(respects stop_hook_active), so it cannot loop.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

FRESH_SECONDS = 30 * 60


def main() -> int:
    if os.environ.get("PB_HARVEST_ON_STOP") != "1":
        return 0
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        payload = {}
    if payload.get("stop_hook_active"):
        return 0

    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    try:
        status = subprocess.run(["git", "status", "--porcelain"], cwd=root,
                                capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    changed = [line[3:] for line in status.splitlines() if line.strip()]
    outside_work = [p for p in changed if not p.startswith(("work/", "state/"))]
    if not outside_work:
        return 0

    now_md = os.path.join(root, "work", "NOW.md")
    try:
        if time.time() - os.path.getmtime(now_md) < FRESH_SECONDS:
            return 0
    except OSError:
        pass

    print(json.dumps({
        "decision": "block",
        "reason": ("Files changed this session but work state was not updated. "
                   "Use the harvest-session skill now (update task file, NOW.md, journal), "
                   "then stop."),
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
