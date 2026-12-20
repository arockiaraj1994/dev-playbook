#!/usr/bin/env bash
set -euo pipefail

# Example verification gate for {{project}}. Confirm against CI before use.
# Run from the Python component root. Pass the actual mypy source/test paths
# as arguments if the repository does not use src/ and tests/.
[[ -f pyproject.toml ]] || { echo "Pending: locate the Python project manifest." >&2; exit 2; }
if [[ $# -eq 0 ]]; then
    set -- src tests
fi
for path in "$@"; do
    [[ -e "$path" ]] || { echo "Pending: type-check path missing: $path" >&2; exit 2; }
done

runner=(uv run)
if [[ -f uv.lock ]]; then
    runner+=(--locked)
fi
"${runner[@]}" ruff format --check .
"${runner[@]}" ruff check .
"${runner[@]}" mypy --strict "$@"
"${runner[@]}" pytest
echo "OK - all listed gates passed"
