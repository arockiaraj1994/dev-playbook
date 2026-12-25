# Dev Playbook

Dev Playbook keeps coding standards, workflows and verification guidance in
one SQLite store. Maintainers edit the documents in a dashboard. Coding
assistants retrieve the relevant standards over MCP.

This branch contains **server 3.0.0rc2** and **plugin 0.5.0-rc.1**. The new
write contract is incompatible with clients that create projects in one call.
Shared installations include [built-in OAuth](#oauth-for-shared-mcp-clients).
Read [Upgrading](#upgrading) before reusing an existing database.

## Quick start

The v3 candidate is **unpublished**. To run this checkout now, use the
[source build](#build-from-source). Once the candidate is public, choose
**one** of the following methods on a trusted machine. They serve the dashboard
and MCP on loopback port 8420. Existing users should [upgrade](#upgrading)
with the same installation method and volume.

### Docker

Use Docker alone on Linux AMD64 or ARM64, including Docker Desktop on Apple
Silicon. To choose your own initial password, add `--env-file .env` with a
private file containing `MCP_ADMIN_PASSWORD`.

```bash
docker run -d --name dev-playbook \
  -p 127.0.0.1:8420:3000 -e MCP_LOCAL_CONTAINER=true \
  -v playbook-data:/data --restart unless-stopped \
  ghcr.io/arockiaraj1994/dev-playbook:3.0.0-rc.2
```

### Docker Compose

Download just the Compose file into a dedicated directory. Review it and set
any [optional settings](.env.example) in a private `.env` before startup.

```bash
mkdir -p dev-playbook && cd dev-playbook
curl -fsSLO https://raw.githubusercontent.com/arockiaraj1994/dev-playbook/v3.0.0-rc.2/docker-compose.yml
docker compose up -d --wait
```

Compose pins the matching image. Set `PLAYBOOK_IMAGE` in `.env` to override
it with another published version or a full `ghcr.io/arockiaraj1994/dev-playbook@sha256:…`
reference. Release candidates use exact tags. Stable releases also publish
the major version and `latest` for the newest stable line.

### Build from source

From the repository root, use the contributor override to build the local
checkout as `dev-playbook:local` without pulling the application image.

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build --wait
```

### Connect

Run `curl -i http://127.0.0.1:8420/healthz` once the server starts. Check
the `X-Dev-Playbook-Version` response header before configuring an editor.

1. Open the [dashboard](http://127.0.0.1:8420/dashboard/) and select **Sign in**.
   A new local store defaults to `admin` / `admin`. Set `MCP_ADMIN_PASSWORD`
   before first startup to choose a different password.
   The seed setting does not reset an existing password.
2. Under **Standards**, select **New project**, use the target repository's
   basename and select its languages. Review the generated rules and scripts
   against its actual CI before creating the project. Alternatively use the
   MCP preview and approval flow below.
3. Connect your editor and confirm that it discovers nine tools, or eight if
   creation is disabled. Read the guardrails, then request a workflow. Compare
   the returned project name and paths with your target.
4. Before an edit, read the relevant language and pattern. Before reporting
   completion, run applicable checks locally and record their results.

These commands publish on IPv4 loopback only. By default local tools
allow anonymous reads and creation. Dashboard authoring requires a signed-in
admin even in this mode. Keep local mode on a trusted machine. A password
alone does not enable MCP authentication.

## Client connections

| Client | Connection | Setup |
|---|---|---|
| Codex and Streamable HTTP clients | `http://127.0.0.1:8420/mcp` | Register a Streamable HTTP server. The endpoint is stateless. |
| Claude Code plugin | `http://localhost:8420/sse` | Start the server first, then follow [plugin setup](plugins/dev-playbook/README.md). |
| Legacy HTTP+SSE clients | `http://127.0.0.1:8420/sse` | Use an SSE connection. The server supplies the message endpoint. |
| Local process clients | stdio | Use the command below with an absolute path to the checkout. No dashboard is started. |

An example Codex configuration for the local HTTP server follows.

```toml
[mcp_servers.dev-playbook]
url = "http://127.0.0.1:8420/mcp"
```

For a local stdio client with Python 3.12 and uv installed, use this command.

```bash
uv run --locked --directory /absolute/path/to/dev-playbook/mcp server.py --stdio
```

A stdio process trusts its operator. Its database is separate from Docker's
named volume. To use the same documents as Docker, connect over HTTP.
To serve the dashboard and MCP directly from source, omit `--stdio`.

## MCP tools

| Tool | Purpose |
|---|---|
| `playbook_get_guardrails(project, document?)` | Read mandatory rules and Git practice, or one named document. |
| `playbook_get_workflow(project, intent? or name?)` | Match a task, select by name or list the workflows. Ambiguity requires clarification. |
| `playbook_get_agents(project, document?)` | Read context, architecture and glossary. Select INDEX.md or README.md explicitly. |
| `playbook_get_standards(project, language)` | Read language rules, testing and anti-patterns. |
| `playbook_get_patterns(project, name?, language?)` | List or select an implementation pattern. Supply language when names overlap. |
| `playbook_get_gates(project, language?)` | Inspect the completion checklist and verification script examples. |
| `playbook_find_standards(project, query?, type?, top_k?, offset?)` | Search or browse. Pass the returned next_offset as offset for a subsequent page. |
| `playbook_list_templates(language?)` | Discover language packs and required values. |
| `playbook_scaffold_standards(project, languages, …)` | Preview or create a new standards project. This is the only writer. |

Responses include human-readable text and structured status fields. Check
`isError` before acting. Empty search results are successful lookups. An
unknown project, ambiguous pattern or missing verification script requires
attention. Tool annotations and returned instructions grant no authorization
to edit, publish, communicate externally or run an unreviewed script.

### Creating a project with approval

For a Python project called billing, begin with a preview.

```text
playbook_list_templates(language="python")
playbook_scaffold_standards(project="billing", languages=["python"],
    placeholders={"python_package":"billing"}, dry_run=true)
```

Show the proposed documents, commands, versions and values to the project
owner. Only after approval, repeat the same inputs with the returned
`structuredContent.preview_id` and an explicit write flag.

```text
playbook_scaffold_standards(project="billing", languages=["python"],
    placeholders={"python_package":"billing"}, dry_run=false,
    preview_id="<approved preview ID>")
playbook_get_guardrails(project="billing")
playbook_get_workflow(project="billing", intent="add pagination to /orders")
```

Omitting `dry_run` previews. A changed manifest needs a new preview and
approval. The digest detects changes. Human consent is the client's
responsibility. Creation is additive and refuses existing projects. After a
lost response, check for the project before retrying.

Documents, including AGENTS.md and scripts, are stored in SQLite. No files
are installed in the target checkout. Use repository-native commands, review
examples before use, and record missing prerequisites. Document health
describes the standards corpus. It does not measure code quality or test results.

## Deployment and privacy

- `MCP_AUTH=true` requires bearer credentials for HTTP tools and a session for
  dashboard pages. `MCP_SCAFFOLD=false` hides and disables the MCP writer.
  Environment values override the corresponding `[enable]` switches in
  `mcp/config.toml`. Set `MCP_CONFIG` to use a different configuration file.
- For shared use, start with a new store or verify existing accounts, enable
  authentication, disable anonymous access, use a strong unique admin password,
  and terminate HTTPS at a trusted proxy. Validate the public Host at the proxy
  and preserve Host, scheme and Origin. Local listeners accept only localhost,
  127.0.0.1 and [::1] as hosts. Shared listeners default to eight MCP readers.
  Set `MCP_SCAFFOLD=true` only to allow admin tokens to create projects.
  Keep the backend private. Set `MCP_LOCAL_CONTAINER=true` only for a container
  published exclusively on loopback. The supplied Compose file is for local use.
- Use a separate instance for each trust domain. Signed-in readers can read
  across projects. In manual mode create users in the dashboard, generate tokens under
  **Tokens**, and send them via `Authorization: Bearer <token>`. New tokens
  are shown once. JSON login accepts a username and password at
  `POST /auth/login`. `POST /auth/token` requires a bearer token. New API
  tokens default to 30 days and accept 1–365 days. This is manual bearer
  authentication. See the OAuth setup below for automatic discovery.
- `MCP_HOST` defaults to 127.0.0.1 and `MCP_PORT` to 8420 from source.
  Compose maps the host port to container port 3000. Its SQLite file is
  `/data/metrics.db` in the playbook-data volume. The optional PostgreSQL
  profile starts a database only. The application still uses SQLite.
- Set `MCP_DB_PATH` for a specific database. New source installations default
  to `$XDG_DATA_HOME/dev-playbook/metrics.db` or
  `~/.local/share/dev-playbook/metrics.db`. Existing source checkouts with
  `mcp/data/metrics.db` continue using that file. New stores begin empty.
  Set `MCP_STANDARDS_SEED` to an explicit JSON file for optional initial data.
- Trusted custom templates under `MCP_TEMPLATE_CACHE` override bundled packs.
  The default is `~/.cache/dev-playbook-templates`. Search text and task
  intents are omitted from new activity records unless `MCP_LOG_QUERIES=1`.
  See [privacy](PRIVACY.md) and [security](SECURITY.md).

### OAuth for shared MCP clients

**Dev Playbook includes its own authorization server.** Shared listeners use it
by default. The dashboard, consent screen, client registry and MCP endpoint use
one process and one SQLite database. External identity infrastructure is optional.

| Deployment | Configuration | Sign-in |
|---|---|---|
| Trusted local machine | Default Compose settings | Local MCP access, separate dashboard login |
| Shared server | Set `MCP_OAUTH_RESOURCE` and a private admin password | Built-in browser login with consent |
| Existing organization SSO | Set `MCP_AUTH_MODE=external` and provider settings below | External provider |
| Legacy bearer clients | Set `MCP_AUTH_MODE=manual` and `MCP_AUTH=true`, omit OAuth settings | Operator-supplied bearer token |

Use an OAuth-capable Streamable HTTP client for automatic sign-in. The
bundled SSE plugin and hooks currently require a supplied access token and
cannot refresh it. Stdio runs as a trusted local process.

#### Set up built-in sign-in

1. Choose a dedicated HTTPS origin. Set a strong, unique
   `MCP_ADMIN_PASSWORD` privately before first boot. Existing stores keep their
   passwords. Check the accounts on a backup before connecting a shared instance.
   Do not expose an instance with the local default credentials.
2. Start from the following configuration, substituting your public hostname.
   These settings also work with the loopback Compose mapping behind a trusted
   reverse proxy. The server requires the exact public resource for discovery
   and audience validation. It cannot infer that value from an incoming request.

```dotenv
MCP_AUTH_MODE=builtin
MCP_AUTH=true
MCP_OAUTH_RESOURCE=https://play.example.com/mcp
MCP_SCAFFOLD=false
```

3. Route the entire origin to the private backend. Validate and preserve Host,
   replace incoming forwarded headers at the proxy and set
   `X-Forwarded-Proto: https`. Set `FORWARDED_ALLOW_IPS` to the trusted proxy
   peer address as seen by Uvicorn. Never trust arbitrary peers. Keep the
   backend inaccessible from outside. The health check can still use HTTP.
4. Register `https://play.example.com/mcp` in the client. Sign in with a
   Dev Playbook account. Verify the account, client ID, return address and
   permissions before granting access. The displayed client name is supplied
   by the client. Use **Tokens → Connected apps** to disconnect a grant.
   Signing out of the dashboard closes that browser session only.
5. Test the following responses from the public side of the proxy.

```bash
curl -i https://play.example.com/mcp
curl -i https://play.example.com/.well-known/oauth-protected-resource/mcp
curl -i https://play.example.com/.well-known/oauth-authorization-server
```

Expect a 401 Bearer challenge, a resource document naming the same origin as
issuer and authorization server metadata advertising S256. A 403 scope
challenge requires fresh consent. To allow admins to create projects set
`MCP_SCAFFOLD=true` explicitly. The owner-approved preview ID remains required.

#### Client and token behavior

- The supported flow is authorization code with PKCE S256. The client sends
  the exact `resource` on authorization, exchange and refresh. Public clients
  use `none`. Confidential clients use `client_secret_basic` or
  `client_secret_post`. There is no password grant.
- For desktop compatibility, `POST /register` supports dynamic registration
  with explicit loopback HTTP ports and callback paths. For a web client, list
  trusted, exact HTTPS callback URLs in `MCP_OAUTH_REDIRECT_URIS`, separated
  by commas. Queries, fragments and wildcards are unsupported. Register the
  callback URL including its port exactly as used. An operator can register a
  client once and provision the returned ID in clients that accept static IDs.
  The built-in issuer does not retrieve client metadata from arbitrary URLs.
- The read permission covers all projects. The creation permission includes
  reads and requires a current admin role. Each authorization receives a
  separate consent screen. Refresh cannot expand the grant.
- Consent requests last five minutes, codes 90 seconds and access tokens
  15 minutes. Clients registered for refresh receive a rotating refresh token
  for up to 30 days from the original exchange. Serialize refreshes and replace
  saved credentials atomically. A repeated refresh invalidates the whole grant.
  Use `POST /revoke` with the registered client and a token to disconnect.
- On older deployments previously using `MCP_AUTH=true` with local bearer
  tokens, explicitly select manual mode when retaining that flow on a shared
  listener. OAuth disables local token issuance. Review old tokens before
  switching back. Legacy sessions without a server expiry require a new login.

#### Optional external OAuth

Dev Playbook can act as a protected resource for an external OAuth 2.1
authorization server. Use Streamable HTTP at the public `/mcp` URL. The
[authorization model](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
is independent of protocol negotiation. This build uses MCP Python SDK 1.30.0
and negotiates up to protocol 2025-11-25.

1. Configure the provider's authorization server metadata or OpenID Connect
   discovery. Enable authorization code with PKCE S256. Pre-register your
   clients or use Client ID Metadata Documents where supported. The provider
   owns sign-in, consent, registration, refresh and revocation.
2. Register the exact HTTPS resource and restrict the creation scope to trusted
   maintainers. Clients should send this URL as the `resource` parameter on
   authorization and token requests. Configure a separate confidential client
   with permission to introspect access tokens for this resource.
3. Set the following variables on the server. Supply `MCP_ADMIN_PASSWORD` and
   `MCP_OAUTH_CLIENT_SECRET` separately through deployment secrets. Use a
   non-default local dashboard admin password. Keep the backend private.

```dotenv
MCP_AUTH_MODE=external
MCP_AUTH=true
MCP_SCAFFOLD=false
MCP_OAUTH_RESOURCE=https://play.example.com/mcp
MCP_OAUTH_ISSUER=https://login.example.com/realms/engineering
MCP_OAUTH_INTROSPECTION_URL=https://login.example.com/realms/engineering/protocol/openid-connect/token/introspect
MCP_OAUTH_CLIENT_ID=playbook-resource
```

The resource must use the path `/mcp`. The HTTPS introspection endpoint must
share the issuer's origin and support `client_secret_basic`. Require the
provider to accept only access tokens for introspection by this client.
The server checks each request using [RFC 7662](https://www.rfc-editor.org/rfc/rfc7662.html).
The response must include `active=true`, the exact `iss`, an `aud` containing
the resource, future integer `exp`, `token_type=Bearer`, `sub`, `client_id`
and a space-separated `scope`. A supplied `nbf` must have passed. The service
rejects incomplete configuration. Provider errors return 503.

4. Forward the public metadata routes and the MCP endpoint through the HTTPS
   proxy. Preserve the Authorization and WWW-Authenticate headers. To test
   discovery without credentials, run these commands.

```bash
curl -i https://play.example.com/mcp
curl -i https://play.example.com/.well-known/oauth-protected-resource/mcp
```

Expect a 401 Bearer challenge pointing to the second URL and a JSON document
with the exact resource, issuer and scopes. Root discovery is also available
at `/.well-known/oauth-protected-resource`. An expired or invalid token returns
401. A 403 challenge names the scopes to request before retrying.

- `playbook:read` grants access to readers across this instance. Creation
  defaults off in OAuth mode. When enabled, requests from readers are limited
  to 1 MiB for scope checks.
- Set `MCP_SCAFFOLD=true` to enable `playbook:scaffold`. This scope includes
  read access and allows previews and approved creation. The manifest and
  preview ID checks still apply. Reconnect legacy SSE after changing scope.
- OAuth mode replaces manual bearer validation on MCP and hook endpoints.
  Local JSON token issuance and dashboard token generation are disabled.
  Browser dashboard login remains separate. Existing manual tokens are
  preserved and may become usable again if the operator switches back.
- Use an OAuth-capable client for interactive sign-in. The bundled SSE plugin
  and its hooks require an operator-supplied access token and do not refresh it.
  Stdio remains a trusted local process.

## Upgrading

1. Choose the authentication mode before upgrading. Record the previous image digest, checkout revision, config and volume.
   Stop writers. Make a consistent SQLite backup with the SQLite backup API or
   copy the entire stopped volume including sidecars. Protect the backup.
2. Restore into a separate test volume. Startup moves pre-v2 core documents
   and replaces plaintext token storage with verifiers. Existing tokens still
   authenticate. Save any tokens you need before upgrading or replace them.
   Check projects containing both old and new document paths manually.
3. Update old clients to pass the approved preview ID. Remove stale duplicate
   registrations only after confirming their ownership. Verify reads, login,
   creation, a second startup and rollback against the copy.
4. Check the active mount with
   `docker inspect dev-playbook --format '{{range .Mounts}}{{.Name}} {{.Destination}}{{println}}{{end}}'`.
   Compose normally prefixes `playbook-data` with its project name. A plain
   `docker run` uses the literal name. Keep the original volume and project
   name, including when switching from a Compose source build to GHCR.
   Never use `docker compose down -v` during an upgrade.
5. Replace the application container using your original method.
   - **Compose** — Review the new release's Compose file in the same directory,
     update any `PLAYBOOK_IMAGE` override, then run `docker compose pull dev-playbook`
     and `docker compose up -d --wait`. Omit the build override to switch to GHCR.
   - **Docker** — Pull the new image first, then run `docker stop dev-playbook`
     and `docker rm dev-playbook`. Repeat the run command with the new image,
     original environment and exact volume name.
   - **Source** — Repeat the [build command](#build-from-source) at the desired revision.
6. Verify the version header, document counts and tool list. For rollback
   stop writers, restore the original backup and use the prior image and
   configuration. Never downgrade a migrated volume in place.

See [contributing and release checks](CONTRIBUTING.md), [changes](CHANGELOG.md)
and the [Apache 2.0 license](LICENSE).
