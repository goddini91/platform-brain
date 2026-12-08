#!/usr/bin/env bash
# platform-brain entry point. Run from anywhere: /path/to/repo/pb <command>
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PB_ROOT="${PB_ROOT:-$DIR}"
PYTHONPATH="$DIR${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m pblib "$@"
