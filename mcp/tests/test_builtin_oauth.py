"""Security contracts for the embedded authorization server, using isolated SQLite."""

import asyncio
import base64
import hashlib
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import OAuthClientMetadata, OAuthMetadata
from starlette.testclient import TestClient

from auth import AuthStore
from oauth_resource import CREATE, READ
from oauth_server import AS_METADATA, BuiltinOAuth, configure_oauth
from tests.test_project_lookup import _build

BASE = "https://play.example"
RESOURCE = BASE + "/mcp"
CALLBACK = "http://127.0.0.1:4188/callback"
VERIFIER = "a" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)


@pytest.fixture
async def instance(tmp_path, monkeypatch):
    for key in ("CLIENT_SECRET", "INTROSPECTION_URL", "ISSUER", "CLIENT_ID", "REDIRECT_URIS"):
        monkeypatch.delenv("MCP_OAUTH_" + key, raising=False)
    monkeypatch.delenv("MCP_AUTH_MODE", raising=False)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE", RESOURCE)
    db = AuthStore(tmp_path / "metrics.db")
    await db.init()
    built = configure_oauth(db, shared=True, auth=True, scaffold=True)
    assert isinstance(built, BuiltinOAuth)
    built.grants.init()
    app, store = await _build(tmp_path, auth_enabled=True, oauth=built)
    return app, store, built


@pytest.fixture
def web(instance):
    with TestClient(instance[0], base_url=BASE, follow_redirects=False) as browser:
        yield browser


def register(web, method="none"):
    r = web.post(
        "/register",
        json={
            "client_name": "Test <app>",
            "redirect_uris": [CALLBACK],
            "token_endpoint_auth_method": method,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def login(web, name="admin", password="adminpw", target="/dashboard/"):
    assert web.get("/login").headers["referrer-policy"] == "strict-origin"
    r = web.post(
        "/login",
        data=dict(username=name, password=password, _csrf=web.cookies["csrf_token"], next=target),
    )
    assert r.status_code == 303
    return r


def params(cid, scope=READ):
    return dict(
        client_id=cid,
        response_type="code",
        code_challenge=CHALLENGE,
        code_challenge_method="S256",
        redirect_uri=CALLBACK,
        resource=RESOURCE,
        state="test+state",
        scope=scope,
    )


def decision(web, page, answer="approve"):
    assert page.status_code == 200, page.text
    assert page.headers["referrer-policy"] == "strict-origin"
    assert "form-action 'self' http://127.0.0.1:4188" in page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    return {
        "ticket": re.search(r'name="ticket" value="([^"]+)"', page.text)[1],
        "_csrf": web.cookies["csrf_token"],
        "decision": answer,
    }


def approve(web, cid, scope=READ):
    if not web.cookies.get("session"):
        login(web)
    page = web.get("/authorize", params=params(cid, scope))
    assert "Test &lt;app&gt;" in page.text
    response = web.post("/consent", data=decision(web, page))
    assert response.status_code == 303, response.text
    url = response.headers["location"]
    assert url.startswith(CALLBACK + "?")
    result = parse_qs(urlsplit(url).query)
    assert result["state"] == ["test+state"] and result["iss"] == [BASE]
    return dict(
        grant_type="authorization_code",
        code=result["code"][0],
        client_id=cid,
        redirect_uri=CALLBACK,
        resource=RESOURCE,
        code_verifier=VERIFIER,
    )


def pair(web):
    cid = register(web)["client_id"]
    form = approve(web, cid)
    r = web.post("/token", data=form)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    payload = r.json()
    assert payload["expires_in"] == 900
    return form, payload


def access(web, value):
    return web.get(
        "/api/projects/my-trip", headers={"Authorization": "Bearer " + value}
    ).status_code


def refresh(cid, tokens):
    return {
        "client_id": cid,
        "grant_type": "refresh_token",
        "refresh_token": tokens["refresh_token"],
        "resource": RESOURCE,
    }


def test_metadata_and_origin(web):
    doc = OAuthMetadata.model_validate(web.get(AS_METADATA).json())
    assert doc.code_challenge_methods_supported == ["S256"]
    assert str(doc.registration_endpoint) == BASE + "/register"
    assert web.get("/mcp").status_code == 401
    assert web.get("http://play.example/mcp").status_code == 403
    assert web.get("/login", headers={"Host": "different.invalid"}).status_code == 403
    assert web.post("/auth/login").status_code == 404
    assert web.post("/auth/token").status_code == 404
    assert web.post("/consent", headers={"Origin": "https://other.invalid"}).status_code == 403


def test_configuration(instance, monkeypatch):
    import server

    db = instance[1]
    monkeypatch.delenv("MCP_AUTH", raising=False)
    monkeypatch.delenv("MCP_SCAFFOLD", raising=False)
    cfg = server.load_mcp_config(shared=True)
    assert cfg.auth_enabled and not cfg.scaffold_enabled
    for val in (
        "",
        "http://example/mcp",
        "https://user@example/mcp",
        "https://play.example/mcp?x=1",
        "https://example/other",
    ):
        monkeypatch.setenv("MCP_OAUTH_RESOURCE", val)
        with pytest.raises(SystemExit):
            configure_oauth(db, shared=True, auth=True, scaffold=False)
    monkeypatch.delenv("MCP_OAUTH_RESOURCE")
    monkeypatch.setenv("MCP_AUTH_MODE", "manual")
    assert configure_oauth(db, shared=True, auth=True, scaffold=False) is None
    with pytest.raises(SystemExit):
        configure_oauth(db, shared=False, auth=False, scaffold=False)
    monkeypatch.setenv("MCP_AUTH_MODE", "external")
    with pytest.raises(SystemExit):
        configure_oauth(db, shared=True, auth=True, scaffold=False)


def test_registration_and_redirect_checks(web):
    for url in (
        "https://unregistered.invalid/cb",
        "http://localhost/cb",
        "http://127.0.0.1:88/cb#fragment",
        "http://other.invalid:456/callback",
    ):
        assert web.post("/register", json={"redirect_uris": [url]}).status_code == 400
    cid = register(web)["client_id"]
    for change in (
        {"client_id": "bad"},
        {"redirect_uri": CALLBACK + "/wrong"},
        {"resource": BASE},
        {"scope": "other"},
        {"code_challenge_method": "plain"},
        {"code_challenge": "x"},
    ):
        result = web.get("/authorize", params={**params(cid), **change})
        assert result.status_code == 400 and "location" not in result.headers
    assert (
        web.post(
            "/token",
            content="client_id=A&client_id=B",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        ).status_code
        == 400
    )


def test_denial_session_binding_and_csrf(web):
    cid = register(web)["client_id"]
    login(web)
    form = decision(web, web.get("/authorize", params=params(cid)), "deny")
    assert web.post("/consent", data={**form, "_csrf": "wrong"}).status_code == 403
    denied = web.post("/consent", data=form)
    assert (
        "error=access_denied" in denied.headers["location"]
        and "code=" not in denied.headers["location"]
    )
    assert web.post("/consent", data=form).status_code == 403
    form = decision(web, web.get("/authorize", params=params(cid)))
    web.post("/logout", data={"_csrf": form["_csrf"]})
    login(web)
    assert web.post("/consent", data=form).status_code == 403


async def test_reader_cannot_consent_to_creation(web, instance):
    await instance[1].create_user("reader", "testpw", "user")
    cid = register(web)["client_id"]
    login(web, "reader", "testpw")
    assert web.get("/authorize", params=params(cid, CREATE)).status_code == 403
    assert web.get("/authorize", params=params(cid)).status_code == 200


@pytest.mark.parametrize("method", ["none", "client_secret_post", "client_secret_basic"])
def test_client_and_pkce_binding(web, method):
    client = register(web, method)
    grant = approve(web, client["client_id"])
    headers = {}
    if method != "none":
        assert web.post("/token", data=grant).status_code == 401
        if method == "client_secret_post":
            grant["client_secret"] = client["client_secret"]
        else:
            value = grant.pop("client_id") + ":" + client["client_secret"]
            headers["Authorization"] = "Basic " + base64.b64encode(value.encode()).decode()
    for change in (
        {"code_verifier": "b" * 64},
        {"resource": BASE},
        {"redirect_uri": CALLBACK + "2"},
        {"client_id": "other"},
    ):
        assert web.post("/token", data={**grant, **change}, headers=headers).status_code in {
            400,
            401,
        }
    good = web.post("/token", data=grant, headers=headers)
    assert good.status_code == 200, good.text
    assert access(web, good.json()["access_token"]) == 200
    assert web.post("/token", data=grant, headers=headers).status_code == 400
    assert access(web, good.json()["access_token"]) == 401


def test_rotation_replay_and_scope(web):
    grant, first = pair(web)
    form = refresh(grant["client_id"], first)
    assert access(web, first["refresh_token"]) == 401
    assert access(web, grant["code"]) == 401
    assert access(web, web.cookies["session"]) == 401
    assert web.post("/token", data={**form, "scope": CREATE}).status_code == 400
    assert web.post("/token", data={**form, "resource": BASE}).status_code == 400
    second = web.post("/token", data=form).json()
    assert first["refresh_token"] != second["refresh_token"]
    assert access(web, first["access_token"]) == 401
    assert access(web, second["access_token"]) == 200
    assert web.post("/token", data=form).status_code == 400
    assert access(web, second["access_token"]) == 401
    assert web.post("/token", data=refresh(grant["client_id"], second)).status_code == 400


async def test_concurrent_refresh_one_winner(web, instance):
    grant, first = pair(web)
    store = instance[2].grants
    client = store.client(grant["client_id"])
    form = refresh(grant["client_id"], first)
    results = await asyncio.gather(
        *(asyncio.to_thread(store.exchange, client, form) for _ in range(2))
    )
    assert results.count("invalid_grant") == 1
    winner = next(r for r in results if not isinstance(r, str))
    assert access(web, winner.access_token) == 401


def test_persistence_expiry_and_revocation(web, instance):
    grant, tokens = pair(web)
    db = instance[1]
    with sqlite3.connect(db.path) as conn:
        dump = "".join(conn.iterdump())
        for secret in (
            tokens["access_token"],
            tokens["refresh_token"],
            grant["code"],
            web.cookies["session"],
        ):
            assert secret not in dump
        conn.execute("UPDATE oauth_credentials SET expires=0 WHERE kind='access'")
    assert access(web, tokens["access_token"]) == 401
    instance[2].grants.init()
    fresh = web.post("/token", data=refresh(grant["client_id"], tokens)).json()
    assert access(web, fresh["access_token"]) == 200
    form = {"token": fresh["refresh_token"], "client_id": register(web)["client_id"]}
    assert web.post("/revoke", data=form).status_code == 200
    assert access(web, fresh["access_token"]) == 200
    form["client_id"] = grant["client_id"]
    assert web.post("/revoke", data=form).status_code == 200
    assert access(web, fresh["access_token"]) == 401


def test_dashboard_disconnect_and_audit(web):
    grant, tokens = pair(web)
    page = web.get("/dashboard/tokens")
    assert "Connected apps" in page.text and tokens["access_token"] not in page.text
    family = re.search(r'name="token_id" value="([^"]+)"', page.text)[1]
    assert web.post("/dashboard/tokens/revoke", data={"token_id": family}).status_code == 403
    web.post(
        "/dashboard/tokens/revoke", data={"token_id": family, "_csrf": web.cookies["csrf_token"]}
    )
    assert access(web, tokens["access_token"]) == 401
    assert "disconnected" in web.get("/dashboard/tokens").text


def test_login_throttle_and_expired_session(web, instance, monkeypatch):
    from types import SimpleNamespace

    import server

    monkeypatch.setattr(server, "time", SimpleNamespace(monotonic=lambda: 123.0))
    login(web)
    with sqlite3.connect(instance[1].path) as db:
        db.execute("UPDATE tokens SET expires_at='2000-01-01' WHERE token_type='session'")
    assert web.get("/dashboard/").status_code == 302
    for _ in range(9):
        assert web.post("/login").status_code == 403
    assert web.post("/login").status_code == 429


class Storage:
    tokens = None
    client = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, value):
        self.tokens = value

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, value):
        self.client = value


async def test_real_sdk_browser_flow(instance):
    web = TestClient(instance[0], base_url=BASE, follow_redirects=False)
    storage = Storage()
    callback = {}

    async def browser(url):
        page = web.get(url)
        if page.status_code == 303:
            target = parse_qs(urlsplit(page.headers["location"]).query)["next"][0]
            page = web.get(login(web, target=target).headers["location"])
        form = decision(web, page)
        location = web.post("/consent", data=form).headers["location"]
        callback.update(parse_qs(urlsplit(location).query))

    async def receive():
        return callback["code"][0], callback["state"][0]

    auth = OAuthClientProvider(
        RESOURCE,
        OAuthClientMetadata(redirect_uris=[CALLBACK], token_endpoint_auth_method="none"),
        storage,
        browser,
        receive,
    )
    async with (
        asyncio.timeout(12),
        instance[0].router.lifespan_context(instance[0]),
        httpx.AsyncClient(
            base_url=BASE, auth=auth, transport=httpx.ASGITransport(app=instance[0])
        ) as client,
    ):
        result = await client.get("/api/projects/my-trip")
        assert result.json()["exists"] and storage.tokens.refresh_token
        auth.context.token_expiry_time = 1
        before = storage.tokens.refresh_token
        assert (await client.get("/api/projects/my-trip")).status_code == 200
        assert before != storage.tokens.refresh_token

        assert CREATE not in storage.tokens.scope
        response = await client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "playbook_scaffold_standards",
                    "arguments": {"project": "scratch", "languages": ["typescript"]},
                },
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["result"]["structuredContent"]["preview_id"]
        assert CREATE in storage.tokens.scope


def test_expired_consent_and_code(web, instance):
    cid = register(web)["client_id"]
    login(web)
    form = decision(web, web.get("/authorize", params=params(cid)))
    with sqlite3.connect(instance[1].path) as db:
        db.execute("UPDATE oauth_requests SET expires=0")
    assert web.post("/consent", data=form).status_code == 403
    grant = approve(web, cid)
    with sqlite3.connect(instance[1].path) as db:
        db.execute("UPDATE oauth_credentials SET expires=0")
    assert web.post("/token", data=grant).status_code == 400


def test_role_downgrade_invalidates_write_grants(web, instance):
    cid = register(web)["client_id"]
    grant = approve(web, cid, READ + " " + CREATE)
    tokens = web.post("/token", data=grant).json()
    with sqlite3.connect(instance[1].path) as db:
        db.execute("UPDATE users SET role='user'")
    assert access(web, tokens["access_token"]) == 401
    assert web.post("/token", data=refresh(cid, tokens)).status_code == 400


def test_no_refresh_when_not_registered(web):
    client = web.post(
        "/register",
        json={
            "client_name": "Test <app>",
            "redirect_uris": [CALLBACK],
            "grant_types": ["authorization_code"],
        },
    ).json()
    grant = approve(web, client["client_id"])
    tokens = web.post("/token", data=grant).json()
    assert "access_token" in tokens and "refresh_token" not in tokens


def test_explicit_web_redirect_allowlist(instance, monkeypatch):
    uri = "https://client.example/oauth/callback"
    monkeypatch.setenv("MCP_OAUTH_REDIRECT_URIS", uri)
    oauth = configure_oauth(instance[1], shared=True, auth=True, scaffold=False)
    from oauth_server import _callback

    assert _callback(uri, oauth.trusted)
    assert not _callback(uri + "/other", oauth.trusted)
