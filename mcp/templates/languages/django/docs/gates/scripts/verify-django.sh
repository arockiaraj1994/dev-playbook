#!/usr/bin/env bash
set -euo pipefail

# Example verification gate for {{project}}. Confirm against CI before use.
# Run from the folder with manage.py, after verify-python.sh. Needs the test database.
# Set DJANGO_PRODUCTION_SETTINGS to the settings module that production uses.
[[ -f manage.py ]] || { echo "Pending: locate the folder with manage.py." >&2; exit 2; }
: "${DJANGO_PRODUCTION_SETTINGS:?Pending: set it to the production settings module}"

runner=(uv run)
if [[ -f uv.lock ]]; then
    runner+=(--locked)
fi
"${runner[@]}" lint-imports
"${runner[@]}" python manage.py makemigrations --check --dry-run
"${runner[@]}" python manage.py lintmigrations
DJANGO_SETTINGS_MODULE="$DJANGO_PRODUCTION_SETTINGS" \
    "${runner[@]}" python manage.py check --deploy --fail-level WARNING
"${runner[@]}" pytest
echo "OK - all listed gates passed"
