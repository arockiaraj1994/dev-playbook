#!/usr/bin/env bash
set -euo pipefail

# Example verification gate for {{project}}. Confirm against CI before use.
# Run in a component containing package.json and tsconfig.json. Pass the
# confirmed TypeScript configuration(s) if CI checks a different project.
[[ -f package.json ]] || { echo "Pending: locate the TypeScript workspace." >&2; exit 2; }
manager=npm
directory=$PWD
checker=()
while :; do
    if [[ -x "$directory/node_modules/.bin/tsc" && ${#checker[@]} -eq 0 ]]; then
        checker=("$directory/node_modules/.bin/tsc")
    fi
    # The nearest lockfile identifies the manager, including a hoisted workspace.
    if [[ -f "$directory/pnpm-lock.yaml" ]]; then
        manager=pnpm
        break
    elif [[ -f "$directory/yarn.lock" ]]; then
        manager=yarn
        break
    elif [[ -f "$directory/bun.lock" || -f "$directory/bun.lockb" ]]; then
        manager=bun
        break
    elif [[ -f "$directory/package-lock.json" || "$directory" == / || -e "$directory/.git" ]]; then
        break
    fi
    directory=$(dirname "$directory")
done
if [[ ${#checker[@]} -eq 0 && "$manager" == yarn && -f "$directory/.pnp.cjs" ]]; then
    checker=(yarn exec tsc)
fi
if [[ ${#checker[@]} -eq 0 ]]; then
    echo "Pending: install the workspace's TypeScript checker." >&2
    exit 2
fi
if [[ $# -eq 0 ]]; then
    set -- tsconfig.json
fi
for config in "$@"; do
    [[ -f "$config" ]] || { echo "Pending: missing TypeScript configuration $config" >&2; exit 2; }
done
# Build mode also traverses solution/project references, unlike bundler transpilation.
"${checker[@]}" --build --force "$@"
"$manager" run build
"$manager" run test
"$manager" run lint
echo "OK - all listed gates passed"
