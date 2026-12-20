"""Authorization code + S256 PKCE for the one Dev Playbook MCP resource."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit

from mcp.shared.auth import OAuthClientMetadata
from pydantic import ValidationError
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.templating import Jinja2Templates

from auth import AuthStore, _token_key
from oauth_resource import CREATE, READ, OAuthResource, ProtectedResource
from oauth_store import Grants
from session import DashboardSession

AS_METADATA = "/.well-known/oauth-authorization-server"
NO_CACHE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
SIGN_IN = {
    **NO_CACHE,
    "Referrer-Policy": "strict-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
}
METHODS = ["none", "client_secret_basic", "client_secret_post"]
GRANTS = ["authorization_code", "refresh_token"]
templates = Jinja2Templates(directory=str(Path(__file__).parent / "dashboard" / "templates"))


def error(code="invalid_request", status=400):
    headers = dict(NO_CACHE)
    if status == 401:
        headers["WWW-Authenticate"] = 'Basic realm="dev-playbook"'
    return JSONResponse({"error": code}, status_code=status, headers=headers)


def _url(value):
    if not re.fullmatch(r"[!-~]+", value) or any(ch in value for ch in '\\?#"<>'):
        return None
    try:
        url = urlsplit(value)
        if not url.hostname or url.username is not None or url.port == 0 or "%" in url.netloc:
            return None
    except ValueError:
        return None
    if not re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[::1\])(?::[0-9]{1,5})?", url.netloc):
        return None
    return url


def _callback(uri, trusted):
    url = _url(uri)
    if not url or not url.path.startswith("/") or len(uri) > 1024:
        return False
    if url.scheme == "https":
        return uri in trusted
    return (
        url.scheme == "http"
        and url.hostname in {"127.0.0.1", "localhost", "::1"}
        and bool(url.port)
    )


def _params(raw):
    try:
        pairs = parse_qsl(
            raw.decode("ascii"),
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=32,
            errors="strict",
        )
    except ValueError:
        return None
    if len(dict(pairs)) != len(pairs):
        return None
    return dict(pairs)


async def _body(request, mime):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != mime:
        return None
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 16384:
            return None
        body.extend(chunk)
    return bytes(body)


async def _form(request):
    body = await _body(request, "application/x-www-form-urlencoded")
    return _params(body) if body else None


@dataclass(frozen=True)
class BuiltinOAuth(ProtectedResource):
    grants: Grants
    trusted: tuple[str, ...] = ()

    async def introspect(self, token: str) -> dict:
        return await asyncio.to_thread(self.grants.lookup, token)

    @property
    def scopes(self):
        return [READ, CREATE, "offline_access"] if self.scaffold else [READ, "offline_access"]

    def routes(self):
        return [
            *super().routes(),
            Route(AS_METADATA, self.metadata),
            Route("/register", self.register, methods=["POST"]),
            Route("/authorize", self.authorize_browser),
            Route("/consent", self.consent, methods=["POST"]),
            Route("/token", self.token, methods=["POST"]),
            Route("/revoke", self.revoke, methods=["POST"]),
        ]

    async def metadata(self, request):
        return JSONResponse(
            {
                "issuer": self.issuer,
                "authorization_endpoint": self.issuer + "/authorize",
                "token_endpoint": self.issuer + "/token",
                "registration_endpoint": self.issuer + "/register",
                "revocation_endpoint": self.issuer + "/revoke",
                "response_types_supported": ["code"],
                "grant_types_supported": GRANTS,
                "token_endpoint_auth_methods_supported": METHODS,
                "revocation_endpoint_auth_methods_supported": METHODS,
                "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": True,
                "scopes_supported": self.scopes,
            },
            headers={"Access-Control-Allow-Origin": "*"},
        )

    async def register(self, request):
        body = await _body(request, "application/json")
        try:
            data = json.loads(body or b"")
            meta = OAuthClientMetadata.model_validate(data)
        except (ValueError, ValidationError, RecursionError):
            return error("invalid_client_metadata")
        redirects = data.get("redirect_uris")
        if (
            not isinstance(redirects, list)
            or not 1 <= len(redirects) <= 8
            or not all(isinstance(url, str) and _callback(url, self.trusted) for url in redirects)
        ):
            return error("invalid_redirect_uri")
        method = meta.token_endpoint_auth_method or "none"
        name = meta.client_name or "Unnamed client"
        if (
            method not in METHODS
            or meta.response_types != ["code"]
            or "authorization_code" not in meta.grant_types
            or not set(meta.grant_types) <= set(GRANTS)
            or len(name) > 100
            or not name.isprintable()
            or (meta.scope and not set(meta.scope.split()) <= set(self.scopes))
        ):
            return error("invalid_client_metadata")
        # Registration advertises requestable scopes, never a grant. A client initially
        # asking for read can later prompt an admin for a separate write consent.
        scopes = " ".join(
            s for s in self.scopes if s != "offline_access" or "refresh_token" in meta.grant_types
        )
        result = await asyncio.to_thread(
            self.grants.register,
            name,
            redirects,
            method,
            scopes,
            "refresh_token" in meta.grant_types,
        )
        if not result:
            return error("temporarily_unavailable", 503)
        client, secret = result
        payload = {
            "client_id": client,
            "client_name": name,
            "redirect_uris": redirects,
            "token_endpoint_auth_method": method,
            "grant_types": meta.grant_types,
            "response_types": ["code"],
            "scope": scopes,
        }
        if secret:
            payload.update(client_secret=secret, client_secret_expires_at=0)
        return JSONResponse(payload, status_code=201, headers=NO_CACHE)

    async def authorize_browser(self, request):
        raw = request.scope["query_string"]
        args = _params(raw) if len(raw) <= 8192 else None
        if not args or not args.get("client_id"):
            return error()
        client = await asyncio.to_thread(self.grants.client, args["client_id"])
        uri = args.get("redirect_uri", "")
        if (
            not client
            or uri not in json.loads(client["redirects"])
            or not _callback(uri, self.trusted)
        ):
            return error()
        if args.get("response_type") != "code":
            return error("unsupported_response_type")
        if args.get("code_challenge_method") != "S256" or not re.fullmatch(
            r"[A-Za-z0-9_-]{43}", args.get("code_challenge", "")
        ):
            return error()
        if args.get("resource") != self.resource:
            return error("invalid_target")
        scopes = args.get("scope", READ).split()
        if not set(scopes) <= set(client["scopes"].split()) & set(self.scopes) or not set(
            scopes
        ) & {READ, CREATE}:
            return error("invalid_scope")
        if "offline_access" in scopes and not client["refresh"]:
            return error("invalid_scope")
        session = request.cookies.get("session", "")
        user = (
            await self.grants.store.resolve_token(session, token_type="session")
            if session
            else None
        )
        if not user:
            target = "/authorize?" + urlencode(args)
            return RedirectResponse("/login?" + urlencode({"next": target}), 303, headers=NO_CACHE)
        if CREATE in scopes and user.role != "admin":
            return error("access_denied", 403)
        ticket = await asyncio.to_thread(
            self.grants.request, args, user.user_id, session, " ".join(scopes)
        )
        csrf = request.cookies.get("csrf_token") or DashboardSession.generate_csrf_token()
        # Chromium checks the post-consent redirect against form-action too.
        # Only add the already registered, syntactically restricted callback origin.
        callback = urlsplit(uri)
        headers = dict(SIGN_IN)
        headers["Content-Security-Policy"] += f" {callback.scheme}://{callback.netloc}"
        response = templates.TemplateResponse(
            request,
            "oauth_consent.html",
            {
                "client": client,
                "redirect": uri,
                "ticket": ticket,
                "csrf": csrf,
                "account": user.user_name,
                "create": CREATE in scopes,
                "scopes": scopes,
                "resource": self.resource,
            },
            headers=headers,
        )
        if not request.cookies.get("csrf_token"):
            response.raw_headers.append(DashboardSession.csrf_cookie_header(csrf, secure=True))
        return response

    async def consent(self, request):
        form = await _form(request)
        session = request.cookies.get("session", "")
        if (
            not form
            or form.get("decision") not in {"approve", "deny"}
            or not session
            or not DashboardSession.validate_csrf(
                request.cookies.get("csrf_token"), form.get("_csrf")
            )
        ):
            return error("access_denied", 403)
        user = await self.grants.store.resolve_token(session, token_type="session")
        if not user:
            return error("access_denied", 403)
        result = await asyncio.to_thread(
            self.grants.consent,
            form.get("ticket", ""),
            session,
            user.user_id,
            form["decision"] == "approve",
        )
        if not result:
            return error("access_denied", 403)
        callback, state, code = result
        if not _callback(callback, self.trusted):
            return error()
        reply = {"iss": self.issuer}
        if state is not None:
            reply["state"] = state
        if code:
            reply["code"] = code
        else:
            reply["error"] = "access_denied"
        return RedirectResponse(
            callback + "?" + urlencode(reply),
            303,
            headers={**NO_CACHE, "Referrer-Policy": "strict-origin"},
        )

    async def _client(self, request, form):
        cid = form.get("client_id", "")
        secret = form.get("client_secret")
        method = "client_secret_post" if secret is not None else "none"
        headers = request.headers.getlist("authorization")
        if headers:
            if (
                len(headers) != 1
                or secret is not None
                or not headers[0].lower().startswith("basic ")
            ):
                return None
            try:
                raw = base64.b64decode(headers[0][6:], validate=True).decode()
                key, value = raw.split(":", 1)
            except ValueError:
                return None
            if cid and cid != unquote_plus(key):
                return None
            cid, secret, method = unquote_plus(key), unquote_plus(value), "client_secret_basic"
        client = await asyncio.to_thread(self.grants.client, cid)
        if not client or method != client["method"]:
            return None
        if method != "none" and not secrets.compare_digest(_token_key(secret), client["secret"]):
            return None
        return client

    async def token(self, request):
        params = await _form(request)
        if not params:
            return error()
        client = await self._client(request, params)
        if not client:
            return error("invalid_client", 401)
        if params.get("resource") != self.resource:
            return error("invalid_target")
        grant = params.get("grant_type")
        if grant not in GRANTS or (grant == "refresh_token" and not client["refresh"]):
            return error("unsupported_grant_type")
        if grant == "authorization_code" and (
            not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", params.get("code_verifier", ""))
            or not _callback(params.get("redirect_uri", ""), self.trusted)
        ):
            return error("invalid_grant")
        result = await asyncio.to_thread(self.grants.exchange, client, params)
        if isinstance(result, str):
            return error(result)
        return JSONResponse(result.model_dump(exclude_none=True), headers=NO_CACHE)

    async def revoke(self, request):
        form = await _form(request)
        if not form or not form.get("token"):
            return error()
        client = await self._client(request, form)
        if not client:
            return error("invalid_client", 401)
        await asyncio.to_thread(self.grants.revoke, client["id"], form["token"])
        return Response(status_code=200, headers=NO_CACHE)


def configure_oauth(store: AuthStore, *, shared: bool, auth: bool, scaffold: bool):
    resource = os.getenv("MCP_OAUTH_RESOURCE", "").strip()
    external = any(
        os.getenv("MCP_OAUTH_" + key)
        for key in ("ISSUER", "CLIENT_ID", "CLIENT_SECRET", "INTROSPECTION_URL")
    )
    mode = os.getenv("MCP_AUTH_MODE", "").strip() or (
        "external" if external else "builtin" if shared or resource else "manual"
    )
    if mode == "external":
        provider = OAuthResource.from_env(auth=auth, scaffold=scaffold)
        if not provider:
            raise SystemExit("External OAuth requires all MCP_OAUTH_* provider settings")
        return provider
    if external or mode not in {"manual", "builtin"}:
        raise SystemExit("Inconsistent MCP_AUTH_MODE or external provider settings")
    if mode == "manual":
        if os.getenv("MCP_AUTH_MODE") and not auth:
            raise SystemExit("MCP_AUTH_MODE=manual requires authentication")
        if resource:
            raise SystemExit("Remove MCP_OAUTH_RESOURCE to use manual bearer authentication")
        return None
    url = _url(resource)
    if (
        not auth
        or not url
        or url.scheme != "https"
        or url.path != "/mcp"
        or resource != "https://" + url.netloc.lower() + "/mcp"
    ):
        raise SystemExit(
            "Built-in OAuth requires MCP_AUTH=true and MCP_OAUTH_RESOURCE=https://host/mcp"
        )
    trusted = tuple(
        x.strip() for x in os.getenv("MCP_OAUTH_REDIRECT_URIS", "").split(",") if x.strip()
    )
    if not all(uri.startswith("https://") and _callback(uri, trusted) for uri in trusted):
        raise SystemExit("Expected exact HTTPS callback URLs in MCP_OAUTH_REDIRECT_URIS")
    return BuiltinOAuth(
        resource,
        resource.removesuffix("/mcp"),
        scaffold,
        Grants(store, resource, scaffold),
        trusted,
    )
