#!/bin/bash
# PostToolUse: format the Python file Claude just edited, so layout never
# reaches a diff by hand. See notes/code-style.md.
set -uo pipefail
file=$(python3 -c 'import json, sys; print(json.load(sys.stdin).get("tool_input", {}).get("file_path", ""))')
case "$file" in
  *.py) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0
cd "$CLAUDE_PROJECT_DIR"
uv run --quiet --group dev ruff format --quiet "$file"
