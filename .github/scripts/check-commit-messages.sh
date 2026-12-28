#!/usr/bin/env bash
# Refuses a commit whose message links to a session or carries the footer of a tool, which
# CONTRIBUTING.md rules out under "Commits". Coding agents add both by default.
#
# It knows the forms of the common agents. Any other is left to review, as is the text of a pull
# request, which is in no commit.
set -euo pipefail

unwanted='^[[:space:]]*claude-session:|claude\.ai/(code|chat|share)|chatgpt\.com/codex|^[^a-z0-9]*generated (with|by) (\[|claude|codex|copilot)'

if [ "$(git rev-parse --is-shallow-repository)" = true ]; then
  echo "This is a shallow clone, so most messages are missing: run 'git fetch --unshallow'." >&2
  exit 1
fi
found=$(git log --extended-regexp --regexp-ignore-case --grep="$unwanted" --format='%h %s')
if [ -n "$found" ]; then
  echo "These commit messages hold a link to a session or the footer of a tool:" >&2
  echo "$found" >&2
  exit 1
fi
