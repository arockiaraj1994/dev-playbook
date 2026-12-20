#!/usr/bin/env bash
# Run only the supplied local image. Use a fresh volume and a random loopback port.
set -euo pipefail

image=${1:?supply an image built or loaded locally}
platform=${2:-$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image")}
version=$(python3 -c '
import tomllib
from pathlib import Path
print(tomllib.loads(Path("mcp/pyproject.toml").read_text())["project"]["version"])')
volume=$(docker volume create)
container=
cleanup() {
    if [[ -n "$container" ]]; then docker rm -f "$container" >/dev/null; fi
    docker volume rm "$volume" >/dev/null
}
trap cleanup EXIT

start() {
    container=$(docker run -d --pull never --platform "$platform" -p 127.0.0.1::3000 \
        -e MCP_LOCAL_CONTAINER=true -v "$volume:/data" "$image")
    local address headers
    address=$(docker port "$container" 3000/tcp)
    for _ in {1..90}; do
        if headers=$(curl -fsI --max-time 2 "http://$address/healthz"); then
            if grep -Fxiq "x-dev-playbook-version: $version" <<< "${headers//$'\r'/}"; then
                return
            fi
            echo "Expected server $version, received $headers" >&2
            break
        fi
        sleep 1
    done
    docker logs "$container" >&2
    return 1
}

admin_id() {
    docker exec "$container" python -c '
import sqlite3
with sqlite3.connect("file:/data/metrics.db?mode=ro", uri=True) as db:
    print(db.execute("SELECT id FROM users WHERE role=?", ("admin",)).fetchone()[0])'
}

start
original=$(admin_id)
docker rm -f "$container" >/dev/null
container=
start
[[ -n "$original" && "$(admin_id)" == "$original" ]]
echo "$platform server $version retained the admin account after container replacement."
