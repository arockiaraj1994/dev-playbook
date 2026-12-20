# Reporting security concerns

Use GitHub private vulnerability reporting when enabled, or contact the maintainer
privately using the address in the plugin manifest. Include the affected version,
deployment mode and a minimal synthetic example. Do not include secrets, real
databases or private project names in public reports.

Use the newest reviewed build. Keep local mode on loopback. Operate shared
servers behind HTTPS with authentication enabled, a non-default admin account
password and only the required write capabilities. Use one trust domain per
instance. Protect SQLite files and backups as sensitive data. If credentials
are exposed, revoke them, replace them in client settings and review activity.
See [privacy](PRIVACY.md) for data handling.

## Built-in OAuth operations

Use a dedicated HTTPS origin and protect the backend and forwarded headers as
described in the [deployment guide](README.md#oauth-for-shared-mcp-clients).
Set proxy body limits, apply an independent rate limit and omit query strings,
cookies, form bodies and authorization headers from logs. The application limits
login attempts and client registrations to ten per peer per endpoint per minute
in each process. Restarting a worker resets its counters. Shared networks and
misconfigured proxies may group multiple users under one address.

Review the requested callback and scope before consent. Client registration is
public and names are unverified. Use exact, trusted HTTPS callbacks only.
Disconnect exposed grants immediately from Tokens and review recent activity.
A recorded callback or client ID alone grants no access. Audit history lives in
the same database and can be modified by database administrators.

Dashboard sessions use a one-hour sliding cookie and a one-day absolute server
expiry. Protect the database and backups. Restoring an older backup can restore
previously revoked credentials. Recheck grants before allowing traffic.
