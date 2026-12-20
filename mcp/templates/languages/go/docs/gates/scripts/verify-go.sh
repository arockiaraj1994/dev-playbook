#!/usr/bin/env bash
set -euo pipefail

# Example verification gate for {{project}}. Confirm against CI before use.
# Run in the component containing go.mod.
[[ -f go.mod ]] || { echo "Pending: run from the Go module root." >&2; exit 2; }

echo "=== Format ==="
if ! unformatted=$(gofmt -l .); then
    printf 'gofmt failed; formatting remains unverified.\n%s\n' "$unformatted" >&2
    exit 1
fi
if [[ -n "$unformatted" ]]; then
    printf 'Unformatted files:\n%s\n' "$unformatted" >&2
    exit 1
fi

go vet ./...
staticcheck ./...
if ! go test -race -count=1 ./...; then
    echo "Race check failed or is unsupported; race verification remains pending." >&2
    exit 1
fi
govulncheck ./...
echo "OK - all listed gates passed"
