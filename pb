#!/usr/bin/env bash
# platform-brain entry point. Run from anywhere: /path/to/repo/pb <command>
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PB_ROOT="${PB_ROOT:-$DIR}"
PY=python3
[ -x "$DIR/.venv/bin/python" ] && PY="$DIR/.venv/bin/python"
PYTHONPATH="$DIR${PYTHONPATH:+:$PYTHONPATH}" exec "$PY" -m pblib "$@"
