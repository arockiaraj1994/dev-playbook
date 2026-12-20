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
