#!/bin/sh
# Runs every test file the way AGENTS.md describes, and fails if one fails.
# Run it where the tools are installed: inside the distrobox, or in a CI container.
here="$(cd "$(dirname "$0")/.." && pwd)"
cd "$here"
failed=0
for file in tests/test_*.py; do
  printf '%s: ' "$file"
  if output=$(python3 -I "$file" 2>&1); then
    echo OK
  else
    echo FAILED
    echo "$output"
    failed=1
  fi
done
exit "$failed"
