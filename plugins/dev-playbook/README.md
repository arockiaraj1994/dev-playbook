# Dev Playbook for Claude Code

The plugin connects to a separately running v3 Dev Playbook server over SSE.
It includes two skills, a setup command and two Python 3 hooks. The default
connection uses http://localhost:8420/sse. Follow the [server quick start](../../README.md#quick-start)
for Docker, Compose or a matching source build.

## Install

For a published version, use these Claude Code commands.

```text
/plugin marketplace add arockiaraj1994/dev-playbook
/plugin install dev-playbook@dev-playbook
```

For an unpublished checkout use `claude --plugin-dir ./plugins/dev-playbook`
from the checkout. Reload Claude Code and run
`/dev-playbook:dev-playbook-init` in the repository you want to configure.
The plugin checks the service before changing settings. It uses its bundled MCP
registration. The setup helper never replaces a user-scope entry.

| Option | Default | Use |
|---|---|---|
| server_url | http://localhost:8420/sse | Full SSE endpoint, including /sse. Use HTTPS remotely. |
| token | Empty | Sensitive bearer token for authenticated servers. |
| enforce_standards | true | Deny Write and Edit in unconfigured repositories. |
| server_path | Empty | Optional path for the contributor launcher. |

For a server using [built-in or external OAuth](../../README.md#oauth-for-shared-mcp-clients),
the SSE connection and hooks need a current access token scoped to the public
MCP resource. The plugin cannot refresh it. For interactive sign-in use an
OAuth-capable Streamable HTTP client.

The session hook supplies guardrails. The edit hook resolves the target from the
file's Git root, consults the project API and supplies its definition of done.
During connection outages hooks can use the local database or a configuration
marker. They report HTTP refusals and stop enforcing-mode edits until access
is restored. Use HTTPS for remote endpoints and configure the final URL directly.
Use PLAYBOOK_SERVER_URL=off to skip network lookups. Enforcement covers matching
editor operations. It cannot guarantee all code follows a standard.

The using-standards skill describes the nine tools. The scaffold-standards skill
previews a missing project and requests permission before creating it. The
optional global step adds a managed block to ~/.claude/CLAUDE.md and an
enforcement marker in the plugin data folder. To undo that step, remove only
the block between the dev-playbook markers and the enforce file at the reported
path. Set enforce_standards to false for advisory behavior. Remove a configured
marker only for a repository being disconnected.

If an older setup also added a user-scope entry, verify it belongs to this plugin
before using `claude mcp remove --scope user dev-playbook`. Uninstall with
`claude plugin uninstall dev-playbook@dev-playbook`. Server data persists
independently. See [Privacy](../../PRIVACY.md) and [server setup](../../README.md).
