"""Exercise MCP protected resource discovery and step-up against a synthetic issuer."""

import time

import httpx
import pytest
from mcp.server.auth.middleware.bearer_auth import authorization_context
from mcp.shared.auth import ProtectedResourceMetadata
from starlette.testclient import TestClient

from identity import Principal, bind_transport_user
from oauth_resource import CREATE, METADATA, READ, OAuthResource
from tests.test_project_lookup import _build

RESOURCE = "https://play.example/mcp"
ISSUER = "https://id.example/realm"
ENDPOINT = ISSUER + "/introspect"
AUTH = {"Authorization": "Bearer test-access", "Accept": "application/json, text/event-stream"}
RPC = {"id": 1, "jsonrpc": "2.0", "method": "tools/list", "params": {}}


@pytest.fixture
def oauth(monkeypatch):
    for key, val in {
        "RESOURCE": RESOURCE,
        "ISSUER": ISSUER,
        "INTROSPECTION_URL": ENDPOINT,
        "CLIENT_ID": "resource-server",
        "CLIENT_SECRET": "test-only",
    }.items():
        monkeypatch.setenv("MCP_OAUTH_" + key, val)
    return OAuthResource.from_env(auth=True, scaffold=True)


@pytest.fixture
def claims(monkeypatch):
    result = {
        "active": True,
        "iss": ISSUER,
        "aud": [RESOURCE],
        "client_id": "client",
        "sub": "example",
        "exp": int(time.time()) + 300,
        "token_type": "Bearer",
        "scope": READ,
    }

    async def introspect(client, url, *, data, auth, headers):
        assert url == ENDPOINT and auth == ("resource-server", "test-only")
        assert data == {"token": "test-access", "token_type_hint": "access_token"}
        assert not client.follow_redirects
        return httpx.Response(200, json=result, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", introspect)
    return result


def test_configuration_fails_closed(oauth, monkeypatch):
    assert "test-only" not in repr(oauth)
    with pytest.raises(SystemExit):
        OAuthResource.from_env(auth=False, scaffold=True)
    for url in ("http://id.example/token", "https://another.example/token", ""):
        monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", url)
        with pytest.raises(SystemExit):
            OAuthResource.from_env(auth=True, scaffold=True)


async def test_discovery_and_protection(tmp_path, oauth, claims):
    app, _ = await _build(tmp_path, auth_enabled=True, oauth=oauth, local_only=True)
    with TestClient(app, base_url="https://play.example") as client:
        for path in (METADATA, METADATA + "/mcp"):
            r = client.get(path, headers={"Origin": "https://client.example"})
            doc = ProtectedResourceMetadata.model_validate(r.json())
            assert str(doc.resource) == RESOURCE
            assert [str(url) for url in doc.authorization_servers] == [ISSUER]
            assert doc.scopes_supported == [READ, CREATE]
            assert "test-only" not in r.text
        for path in ("/mcp", "/sse", "/messages/", "/api/projects/my-trip"):
            r = client.get(path)
            assert r.status_code == 401
            assert oauth.metadata_url in r.headers["www-authenticate"]
            assert CREATE not in r.headers["www-authenticate"]
        assert client.post("/auth/login").status_code == 404
        assert client.post("/auth/token").status_code == 404
        assert client.get("/mcp?access_token=unused").status_code == 400
        assert client.get("/api/projects/my-trip", headers=AUTH).json()["exists"]
        assert client.post("/mcp", headers=AUTH, json=RPC).json()["result"]["tools"]
        claims["active"] = False
        assert client.get("/api/projects/my-trip", headers=AUTH).status_code == 401
        client.get("/login")
        csrf = client.cookies["csrf_token"]
        client.post("/login", data={"username": "admin", "password": "adminpw", "_csrf": csrf})
        for path in ("/dashboard/setup", "/dashboard/tokens"):
            assert RESOURCE in client.get(path).text
        assert client.post("/dashboard/tokens/generate", data={"_csrf": csrf}).status_code == 403


@pytest.mark.parametrize(
    "bad",
    [
        {"active": False},
        {"exp": 1},
        {"nbf": 9999999999},
        {"iss": "https://wrong.example"},
        {"aud": "https://other.example/mcp"},
        {"token_type": "refresh_token"},
        {"sub": ""},
        {"client_id": None},
        {"exp": None},
        {"scope": ["playbook:scaffold"]},
    ],
)
def test_invalid_claims(oauth, claims, bad):
    assert not oauth.valid({**claims, **bad})


async def test_scopes_and_step_up(tmp_path, oauth, claims):
    app, _ = await _build(tmp_path, auth_enabled=True, oauth=oauth)
    with TestClient(app) as client:
        claims["scope"] = "unrelated"
        r = client.post("/mcp", headers=AUTH, json=RPC)
        assert r.status_code == 403 and 'scope="playbook:read"' in r.headers["www-authenticate"]
        claims["scope"] = READ
        args = {"project": "demo", "languages": ["typescript"]}
        call = {
            **RPC,
            "method": "tools/call",
            "params": {"name": "playbook_scaffold_standards", "arguments": args},
        }
        r = client.post("/mcp", headers=AUTH, json=call)
        assert (
            r.status_code == 403 and 'error="insufficient_scope"' in r.headers["www-authenticate"]
        )
        assert f'scope="{READ} {CREATE}"' in r.headers["www-authenticate"]
        claims["scope"] = CREATE
        preview = client.post("/mcp", headers=AUTH, json=call).json()["result"]
        args.update(dry_run=False, preview_id=preview["structuredContent"]["preview_id"])
        claims["scope"] = READ
        assert client.post("/mcp", headers=AUTH, json=call).status_code == 403
        assert not client.get("/api/projects/demo", headers=AUTH).json()["exists"]
        claims["scope"] = READ + " " + CREATE
        assert not client.post("/mcp", headers=AUTH, json=call).json()["result"]["isError"]
        assert client.get("/api/projects/demo", headers=AUTH).json()["exists"]


async def test_introspection_outage(tmp_path, oauth, monkeypatch):
    async def offline(*a, **kw):
        raise httpx.ConnectTimeout("offline")

    monkeypatch.setattr(httpx.AsyncClient, "post", offline)
    app, _ = await _build(tmp_path, auth_enabled=True, oauth=oauth)
    with TestClient(app) as client:
        assert client.post("/mcp", headers=AUTH, json=RPC).status_code == 503


def test_session_owners_include_role_client_and_subject():
    def owner(subject="sample", role="user", client="editor"):
        scope = {}
        bind_transport_user(scope, Principal(subject, subject, role), ISSUER, client)
        return authorization_context(scope["user"])

    assert owner() != owner(role="admin")
    assert owner() != owner(subject="other")
    assert owner() != owner(client="other")


async def test_read_only_metadata_and_disabled_write(tmp_path, oauth, claims):
    from dataclasses import replace

    app, _ = await _build(tmp_path, auth_enabled=True, oauth=replace(oauth, scaffold=False))
    with TestClient(app) as client:
        assert client.get(METADATA).json()["scopes_supported"] == [READ]
        tools = client.post("/mcp", headers=AUTH, json=RPC).json()["result"]["tools"]
        assert len(tools) == 8
        claims["scope"] = READ + " " + CREATE
        args = {"project": "demo", "languages": ["typescript"]}
        call = {
            **RPC,
            "method": "tools/call",
            "params": {"name": "playbook_scaffold_standards", "arguments": args},
        }
        assert client.post("/mcp", headers=AUTH, json=call).json()["result"]["isError"]
        assert not client.get("/api/projects/demo", headers=AUTH).json()["exists"]


async def test_manual_tokens_do_not_advertise_oauth(tmp_path):
    app, _ = await _build(tmp_path, auth_enabled=True)
    with TestClient(app) as client:
        assert client.get(METADATA).status_code == 404
        r = client.post("/mcp", json=RPC)
        assert r.status_code == 401
        assert r.headers["www-authenticate"] == 'Bearer realm="dev-playbook"'
