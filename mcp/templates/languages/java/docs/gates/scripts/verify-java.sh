#!/usr/bin/env bash
set -euo pipefail

# Example verification gate for {{project}}. Confirm against CI before use.
# Run once per Java component. For mixed builds choose the tool explicitly:
# verify-java.sh gradle :module:build :module:test :module:checkstyleMain
# verify-java.sh maven verify <confirmed additional goals>
tool=${1:-}
if [[ "$tool" == gradle || "$tool" == maven ]]; then
    shift
elif [[ -n "$tool" ]]; then
    echo "Specify gradle or maven, followed by the confirmed CI tasks/goals." >&2
    exit 2
elif [[ -f pom.xml && -x ./gradlew ]]; then
    echo "Pending: mixed build; select the component build tool and CI tasks." >&2
    exit 2
elif [[ -f pom.xml ]]; then
    tool=maven
elif [[ -x ./gradlew ]]; then
    tool=gradle
else
    echo "Pending: no supported Java build manifest/wrapper." >&2
    exit 2
fi

if [[ "$tool" == maven ]]; then
    runner=mvn
    [[ ! -x ./mvnw ]] || runner=./mvnw
    if [[ $# -eq 0 ]]; then
        "$runner" verify
        echo "Maven verify passed; confirm that configured tests and lint ran in this module." >&2
        exit 2
    fi
    "$runner" "$@"
else
    [[ -x ./gradlew ]] || { echo "Pending: Gradle wrapper unavailable." >&2; exit 2; }
    if [[ $# -eq 0 ]]; then
        tasks=$(./gradlew tasks --all)
        lint=()
        for task in spotlessCheck checkstyleMain checkstyleTest pmdMain pmdTest; do
            if grep -Eq "^$task([[:space:]]|$)" <<< "$tasks"; then
                lint+=("$task")
            fi
        done
        ./gradlew build test "${lint[@]}"
        if [[ ${#lint[@]} -eq 0 ]]; then
            echo "Pending: no known lint task found; confirm the component's CI checks." >&2
            exit 2
        fi
    else
        ./gradlew "$@"
    fi
fi
echo "OK - selected Java gates passed; compare with required CI checks"
