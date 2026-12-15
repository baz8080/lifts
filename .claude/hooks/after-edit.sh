#!/bin/bash
# PostToolUse: format the Python file Claude just edited, so layout never
# reaches a diff by hand. See .house/style/general.md and docs/code-style.md.
set -uo pipefail
file=$(python3 -c 'import json, sys; print(json.load(sys.stdin).get("tool_input", {}).get("file_path", ""))')
case "$file" in
  "$CLAUDE_PROJECT_DIR"/*.py) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0
cd "$CLAUDE_PROJECT_DIR"
if command -v uv >/dev/null; then
  uv run --quiet --group dev ruff format --quiet "$file"
elif command -v ruff >/dev/null; then
  ruff format --quiet "$file"
fi

# Exit 2 hands the findings back to Claude; 0 and "could not look" stay quiet.
if ! findings=$(python3 scripts/style_check.py "$file" 2>/dev/null); then
  [ -n "$findings" ] && { echo "$findings" >&2; echo "see .house/style/general.md and docs/code-style.md" >&2; exit 2; }
fi
exit 0
