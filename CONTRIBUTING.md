# Contributing

Use Python 3.12 and uv. Work on a branch, add a focused regression test and
keep public behavior documented. Never commit runtime state, tokens, or local
account configuration. Use a temporary database with MCP_DB_PATH for manual runs.

```bash
cd mcp
uv sync --locked
uv run --locked ruff check . ../plugins ../scripts
uv run --locked ruff format --check . ../plugins ../scripts
uv run --locked pytest -q
cd ..
python3 scripts/check_distribution.py
python3 scripts/validate_plugin.py
claude plugin validate ./plugins/dev-playbook
claude plugin validate .
docker compose config --quiet
docker compose --profile postgres config --quiet
```

Before release, verify both a fresh installation and a backup restored into a
disposable volume. Test stdio, Streamable HTTP and SSE with the candidate.
Exercise an authenticated dashboard login, wizard, token issue and revocation.
Verify both enabled and disabled scaffolding. Run the actual plugin and the
documented client setup in clean profiles. Record any skipped checks alongside
the commit and artifact digests. Follow [SECURITY.md](SECURITY.md) for reporting.

## Container releases

Use the [source build](README.md#build-from-source) while developing. Check
the override and test a fresh installation with disposable storage from the
repository root. The smoke test uses a random loopback port.

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml config --quiet
docker build -t dev-playbook:ci .
bash scripts/smoke_image.sh dev-playbook:ci
python3 scripts/image_tags.py v3.0.0-rc.2
```

1. Match the server version in `mcp/pyproject.toml`, `mcp/uv.lock` and
   `mcp/server.py`. Update the Compose pin and installation examples. Python
   `3.0.0rc2` maps to Git tag `v3.0.0-rc.2` and image tag `3.0.0-rc.2`.
2. Before an approved release, confirm the **CI** workflow is enabled and
   allowed to write packages. A server tag push runs the existing checks first.
   Pull requests, plugin tags and branch pushes cannot publish images.
3. The image job builds Linux AMD64 and ARM64 once, including an SPDX SBOM
   and build provenance for each. It checks startup and replacement on both
   architectures and saves Trivy JSON reports as `trivy-reports`. Scanner
   errors and fixable high or critical findings block publication.
4. The job copies the checked index to GHCR and records its digest in the job
   summary. Only stable releases can advance the major and `latest` aliases.
   Check the exact version and digest before announcing a release.
5. On first publication, review the package's visibility and explicitly make it
   public when authorized. [GitHub's registry guide](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)
   covers package access. Verify pull access with an empty Docker configuration,
   inspect both platforms and attestations, and try the tagged Compose download
   in a fresh directory. Update the README availability notice once verified.

```bash
image=ghcr.io/arockiaraj1994/dev-playbook:3.0.0-rc.2
docker --config "$(mktemp -d)" pull "$image"
docker buildx imagetools inspect "$image"
```
