"""Persistent OAuth grants. Credential values leave the server only at issuance."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
import time

from mcp.shared.auth import OAuthToken

from auth import AuthStore, _token_key
from oauth_resource import CREATE

ACCESS_TTL = 900
GRANT_TTL = 30 * 86400
CODE_TTL = 90
CONSENT_TTL = 300

_SCHEMA = """
CREATE TABLE IF NOT EXISTS oauth_clients(
    id TEXT PRIMARY KEY, resource TEXT NOT NULL, name TEXT NOT NULL,
    redirects TEXT NOT NULL, method TEXT NOT NULL, secret TEXT, scopes TEXT NOT NULL,
    refresh INTEGER NOT NULL, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_requests(
    digest TEXT PRIMARY KEY, client TEXT REFERENCES oauth_clients ON DELETE CASCADE,
    owner TEXT REFERENCES users ON DELETE CASCADE, session TEXT NOT NULL,
    redirect TEXT NOT NULL, challenge TEXT NOT NULL, state TEXT, scopes TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_grants(
    id TEXT PRIMARY KEY, client TEXT REFERENCES oauth_clients ON DELETE CASCADE,
    owner TEXT REFERENCES users ON DELETE CASCADE, scopes TEXT NOT NULL,
    redirect TEXT NOT NULL, challenge TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_credentials(
    digest TEXT PRIMARY KEY, family TEXT REFERENCES oauth_grants ON DELETE CASCADE,
    kind TEXT NOT NULL, expires INTEGER NOT NULL, spent INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS oauth_family ON oauth_credentials(family);
CREATE TABLE IF NOT EXISTS oauth_audit(
    at INTEGER NOT NULL, event TEXT NOT NULL, owner TEXT, client TEXT
);
CREATE INDEX IF NOT EXISTS oauth_audit_time ON oauth_audit(at);
"""


def _audit(db, event, owner, client):
    db.execute("INSERT INTO oauth_audit VALUES (unixepoch(),?,?,?)", (event, owner, client))


def _issue(db, family, kind, expiry):
    value = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO oauth_credentials VALUES (?,?,?,?,0)",
        (_token_key(value), family, kind, expiry),
    )
    return value


class Grants:
    """Call synchronous operations in a worker thread, one transaction per decision."""

    def __init__(self, store: AuthStore, resource: str, scaffold: bool):
        self.store = store
        self.resource = resource
        self.scaffold = scaffold

    def init(self):
        with self.store._connect() as db:
            db.executescript(_SCHEMA)
            self._clean(db)

    @staticmethod
    def _clean(db):
        db.execute("DELETE FROM oauth_requests WHERE expires <= unixepoch()")
        db.execute("DELETE FROM oauth_grants WHERE expires <= unixepoch()")
        db.execute("DELETE FROM oauth_audit WHERE at < unixepoch()-7776000")
        db.execute("""DELETE FROM oauth_clients WHERE created < unixepoch()-7776000
                      AND id NOT IN (SELECT client FROM oauth_grants)
                      AND id NOT IN (SELECT client FROM oauth_requests)""")

    def register(self, name, redirects, method, scopes, refresh):
        client = secrets.token_urlsafe(24)
        secret = secrets.token_urlsafe(32) if method != "none" else None
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._clean(db)
            if db.execute("SELECT count(*) FROM oauth_clients").fetchone()[0] >= 5000:
                return None
            db.execute(
                "INSERT INTO oauth_clients VALUES (?,?,?,?,?,?,?,?,unixepoch())",
                (
                    client,
                    self.resource,
                    name,
                    json.dumps(redirects),
                    method,
                    _token_key(secret) if secret else None,
                    scopes,
                    refresh,
                ),
            )
            _audit(db, "registered", None, client)
        return client, secret

    def client(self, client_id: str):
        with self.store._connect() as db:
            return db.execute(
                "SELECT * FROM oauth_clients WHERE id=? AND resource=?", (client_id, self.resource)
            ).fetchone()

    def request(self, params, user, session, scopes):
        ticket = secrets.token_urlsafe(32)
        with self.store._connect() as db:
            db.execute("DELETE FROM oauth_requests WHERE expires<=unixepoch()")
            db.execute(
                "INSERT INTO oauth_requests VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    _token_key(ticket),
                    params["client_id"],
                    user,
                    _token_key(session),
                    params["redirect_uri"],
                    params["code_challenge"],
                    params.get("state"),
                    scopes,
                    int(time.time()) + CONSENT_TTL,
                ),
            )
        return ticket

    def consent(self, ticket, session, user, approve):
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """DELETE FROM oauth_requests
                WHERE digest=? AND session=? AND owner=? AND expires>unixepoch()
                AND client IN (SELECT id FROM oauth_clients WHERE resource=?)
                AND session IN (SELECT token FROM tokens WHERE token_type='session'
                  AND user_id=? AND julianday(expires_at)>julianday('now'))
                RETURNING *""",
                (_token_key(ticket), _token_key(session), user, self.resource, user),
            ).fetchone()
            if row is None:
                return None
            client = row["client"]
            code = None
            role = db.execute("SELECT role FROM users WHERE id=?", (user,)).fetchone()[0]
            if CREATE in row["scopes"].split() and (role != "admin" or not self.scaffold):
                approve = False
            if approve:
                family = secrets.token_urlsafe(24)
                expires = int(time.time()) + CODE_TTL
                db.execute(
                    "INSERT INTO oauth_grants VALUES(?,?,?,?,?,?,?)",
                    (
                        family,
                        client,
                        user,
                        row["scopes"],
                        row["redirect"],
                        row["challenge"],
                        expires,
                    ),
                )
                code = _issue(db, family, "code", expires)
            _audit(db, "approved" if approve else "denied", user, client)
            return row["redirect"], row["state"], code

    def exchange(self, client: sqlite3.Row, params: dict) -> OAuthToken | str:
        is_code = params["grant_type"] == "authorization_code"
        kind = "code" if is_code else "refresh"
        token = params.get("code" if is_code else "refresh_token", "")
        digest = _token_key(token)
        with self.store._connect() as db:
            # Check and spend in one transaction, including across server processes.
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            row = db.execute(
                """SELECT g.*, u.role, c.spent, c.expires AS deadline
                FROM oauth_credentials c JOIN oauth_grants g ON g.id=c.family
                JOIN users u ON g.owner=u.id
                WHERE c.digest=? AND c.kind=? AND g.client=?""",
                (digest, kind, client["id"]),
            ).fetchone()
            if not row or row["expires"] <= now or row["deadline"] <= now:
                return "invalid_grant"
            family = row["id"]
            if is_code:
                verifier = params["code_verifier"]
                challenge = (
                    base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                    .decode()
                    .rstrip("=")
                )
                if params.get("redirect_uri") != row["redirect"] or not secrets.compare_digest(
                    challenge, row["challenge"]
                ):
                    return "invalid_grant"
            if row["spent"]:
                db.execute("DELETE FROM oauth_grants WHERE id=?", (family,))
                _audit(db, kind + "_reuse", row["owner"], row["client"])
                return "invalid_grant"
            scopes = row["scopes"]
            if not is_code and "scope" in params:
                requested = params["scope"].split()
                if not set(requested) <= set(scopes.split()) or not set(requested) - {
                    "offline_access"
                }:
                    return "invalid_scope"
                scopes = " ".join(requested)
            if CREATE in scopes.split() and (not self.scaffold or row["role"] != "admin"):
                return "invalid_scope"
            db.execute("UPDATE oauth_credentials SET spent=1 WHERE digest=?", (digest,))
            db.execute("DELETE FROM oauth_credentials WHERE family=? AND kind='access'", (family,))
            expiry = (
                now + (GRANT_TTL if client["refresh"] else ACCESS_TTL)
                if is_code
                else row["expires"]
            )
            db.execute(
                "UPDATE oauth_grants SET expires=?, scopes=? WHERE id=?", (expiry, scopes, family)
            )
            ttl = min(expiry - now, ACCESS_TTL)
            access = _issue(db, family, "access", now + ttl)
            refresh = _issue(db, family, "refresh", expiry) if client["refresh"] else None
            _audit(db, "issued" if is_code else "refreshed", row["owner"], row["client"])
            return OAuthToken(
                access_token=access, refresh_token=refresh, expires_in=ttl, scope=scopes
            )

    def lookup(self, token):
        with self.store._connect() as db:
            row = db.execute(
                """SELECT g.owner,g.client,g.scopes,c.expires,u.role
                FROM oauth_credentials c JOIN oauth_grants g ON g.id=c.family
                JOIN users u ON u.id=g.owner JOIN oauth_clients a ON a.id=g.client
                WHERE c.digest=? AND c.kind='access' AND c.spent=0 AND a.resource=?
                AND c.expires>unixepoch() AND g.expires>unixepoch()""",
                (_token_key(token), self.resource),
            ).fetchone()
            if not row or (
                CREATE in row["scopes"].split() and (not self.scaffold or row["role"] != "admin")
            ):
                return {"active": False}
            return {
                "active": True,
                "sub": row["owner"],
                "client_id": row["client"],
                "exp": row["expires"],
                "scope": row["scopes"],
                "token_type": "Bearer",
                "aud": self.resource,
                "iss": self.resource.removesuffix("/mcp"),
            }

    def revoke(self, client, token):
        with self.store._connect() as db:
            row = db.execute(
                """DELETE FROM oauth_grants WHERE client=? AND id IN (
                SELECT family FROM oauth_credentials WHERE digest=? AND kind IN ('refresh','access'))
                RETURNING owner""",
                (client, _token_key(token)),
            ).fetchone()
            if row:
                _audit(db, "revoked", row["owner"], client)

    def dashboard(self, user):
        with self.store._connect() as db:
            self._clean(db)
            grants = db.execute(
                """SELECT g.id,a.name,g.scopes,g.redirect,datetime(g.expires,'unixepoch') AS expiry
                FROM oauth_grants g JOIN oauth_clients a ON a.id=g.client
                WHERE g.owner=? AND a.resource=? AND EXISTS (
                SELECT 1 FROM oauth_credentials WHERE family=g.id AND kind='access')""",
                (user, self.resource),
            ).fetchall()
            events = db.execute(
                """SELECT datetime(at,'unixepoch') AS occurred,event,client
                FROM oauth_audit WHERE owner=? ORDER BY at DESC,rowid DESC LIMIT 20""",
                (user,),
            ).fetchall()
            return grants, events

    def disconnect(self, user, family):
        with self.store._connect() as db:
            row = db.execute(
                """DELETE FROM oauth_grants WHERE owner=? AND id=? AND client IN
                (SELECT id FROM oauth_clients WHERE resource=?) RETURNING client""",
                (user, family, self.resource),
            ).fetchone()
            if row:
                _audit(db, "disconnected", user, row["client"])
