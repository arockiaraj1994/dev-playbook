# Dev Playbook privacy

The plugin sends repository basenames to the configured server for hook lookups.
MCP requests may include project names, task descriptions, queries, placeholders
and language choices. Standards and returned examples enter the connected
assistant's context. Use a trusted server and follow the client provider's data
policy. Keep secrets, customer records and source text out of requests.

The server stores standards, accounts, token verifiers and activity in SQLite.
Activity includes user or network identity, editor, time, outcome, duration,
document paths and selected arguments. Free-form query and intent storage is
off by default. Enabling MCP_LOG_QUERIES=1 records them. Old activity remains
until the operator deletes it. Access logs and backups have separate retention.

Built-in OAuth stores client names, callback addresses, requested scopes,
account IDs and token verifiers locally. The browser displays the registered
return address. Authorization audit records contain event times, decisions,
client and account identifiers. Cleanup runs on startup, registration and
visits to the connected apps page. It removes audit entries older than 90 days,
expired grants and registrations over 90 days old without active requests or
grants. User activity, proxy logs and backups have independent lifetimes.

In external OAuth mode the server sends each presented access token to the configured
issuer's HTTPS introspection endpoint. The provider receives the token and a
server credential. Activity records use the provider's subject identifier.
Review the provider's consent, retention and revocation settings before use.

An instance is a single trust domain. Readers can access projects and activity
across the instance. Use separate deployments for separate audiences. Local mode
allows anonymous tools and dashboard reads on the published loopback port.
For shared deployments require authentication and TLS. Limit database and
backup access to the operator. Contact your operator to request export, deletion,
retention changes, or credential revocation. The software sends no usage reports
to the project author.
