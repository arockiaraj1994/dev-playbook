#!/usr/bin/env bash
set -euo pipefail

# Verification gate for {{project}}.
# Run from the project root: bash gates/scripts/verify-typescript.sh

manager=npm
if [[ -f pnpm-lock.yaml ]]; then
    manager=pnpm
elif [[ -f yarn.lock ]]; then
    manager=yarn
elif [[ -f bun.lock || -f bun.lockb ]]; then
    manager=bun
fi

echo "=== [1/3] Build ==="
"$manager" run build

echo "=== [2/3] Tests ==="
"$manager" run test

echo "=== [3/3] Lint ==="
"$manager" run lint

echo ""
echo "OK - all gates passed"
