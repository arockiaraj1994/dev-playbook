#!/usr/bin/env bash
# Check the exact OCI images that will be copied to GHCR, without rebuilding.
set -euo pipefail

layout=${1:?supply a Buildx OCI layout directory}
trivy=aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
work=$(mktemp -d)
cache=$(docker volume create)
cleanup() {
    docker volume rm "$cache" >/dev/null
    rm -f "$work/image.tar"
    rmdir "$work"
}
trap cleanup EXIT
failed=0
for arch in amd64 arm64; do
    image="dev-playbook:check-$arch"
    skopeo --tmpdir "$work" --override-arch "$arch" copy "oci:$layout" "docker-archive:$work/image.tar:$image"
    docker load -i "$work/image.tar"
    bash scripts/smoke_image.sh "$image" "linux/$arch"
    docker run --rm -v "$work/image.tar:/image.tar:ro" -v "$cache:/root/.cache/trivy" "$trivy" image \
        --input /image.tar --scanners vuln --no-progress --format json \
        --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 > "trivy-$arch.json" || failed=1
    rm "$work/image.tar"
done
exit "$failed"
