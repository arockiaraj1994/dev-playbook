#!/usr/bin/env bash
set -euo pipefail

# Example verification gate for {{project}}. Confirm against CI before use.
# Run from the Gradle component root. Confirm the module-qualified CI tasks
# and pass them as arguments for a multi-module checkout.
[[ -x ./gradlew ]] || { echo "Pending: locate the Gradle wrapper." >&2; exit 2; }
if [[ $# -eq 0 ]]; then
    set -- build test ktlintCheck detekt
fi
# Explicit invocation prevents a build that omits detekt from claiming success.
if ! output=$(./gradlew --console=plain "$@" 2>&1); then
    printf '%s\n' "$output" >&2
    exit 1
fi
printf '%s\n' "$output"
if ! grep -Eq '^> Task :([^ ]+:)*detekt[^ ]*( |$)' <<< "$output" ||
   grep -Eq '^> Task :([^ ]+:)*detekt[^ ]* (SKIPPED|NO-SOURCE|EXCLUDED)' <<< "$output"; then
    echo "Pending: no executed or cached detekt task was evidenced." >&2
    exit 2
fi
echo "OK - selected Gradle gates passed"
