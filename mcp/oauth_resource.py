"""Optional MCP OAuth resource server. Token issuance belongs to the configured issuer."""

from __future__ import annotations

import json
import os
import ssl
import time
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlsplit

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import Receive, Scope

from identity import Principal, _bearer_token, bind_transport_user

READ = "playbook:read"
CREATE = "playbook:scaffold"
METADATA = "/.well-known/oauth-protected-resource"
MAX_RPC_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ProtectedResource:
    resource: str
    issuer: str
    scaffold: bool

    @property
    def metadata_url(self) -> str:
        return self.resource.removesuffix("/mcp") + METADATA + "/mcp"

    def routes(self) -> list[Route]:
        async def metadata(request: Request) -> Response:
            return JSONResponse(
                {
                    "resource": self.resource,
                    "resource_name": "Dev Playbook",
                    "authorization_servers": [self.issuer],
                    "scopes_supported": [READ, CREATE] if self.scaffold else [READ],
                    "bearer_methods_supported": ["header"],
                },
                headers={"Access-Control-Allow-Origin": "*"},
            )

        return [Route(path, metadata) for path in (METADATA + "/mcp", METADATA)]

    def challenge(self, error: str | None = None, *, write: bool = False) -> Response:
        insufficient = error == "insufficient_scope"
        required = READ + " " + CREATE if write else READ
        header = f'Bearer resource_metadata="{self.metadata_url}", scope="{required}"'
        if error:
            header += f', error="{error}"'
        return JSONResponse(
            {"error": error or "authentication_required"},
            status_code=403 if insufficient else 401,
            headers={"WWW-Authenticate": header, "Cache-Control": "no-store"},
        )

    async def introspect(self, token: str) -> dict:
        raise NotImplementedError

    def valid(self, claims: dict) -> bool:
        if not isinstance(claims, dict) or claims.get("active") is not True:
            return False
        aud = claims.get("aud")
        if isinstance(aud, str):
            aud = [aud]
        now = time.time()
        return (
            isinstance(aud, list)
            and self.resource in aud
            and claims.get("iss") == self.issuer
            and type(claims.get("exp")) is int
            and claims["exp"] > now
            and type(claims.get("nbf", 0)) is int
            and claims.get("nbf", 0) <= now
            and str(claims.get("token_type", "")).lower() == "bearer"
            and all(
                isinstance(claims.get(k), str) and claims[k].strip() for k in ("sub", "client_id")
            )
            and isinstance(claims.get("scope", ""), str)
        )

    async def authorize(
        self, scope: Scope, receive: Receive
    ) -> Response | tuple[Principal, Receive]:
        token = _bearer_token(scope)
        if not token:
            return self.challenge()
        try:
            claims = await self.introspect(token)
        except (httpx.HTTPError, ValueError):
            return JSONResponse({"error": "temporarily_unavailable"}, status_code=503)
        if not self.valid(claims):
            return self.challenge("invalid_token")
        scopes = set(claims.get("scope", "").split())
        write = self.scaffold and CREATE in scopes
        if READ not in scopes and not write:
            return self.challenge("insufficient_scope", write=False)
        if self.scaffold and not write and scope["method"] == "POST":
            # Challenge before dispatch. The tool also checks the principal independently.
            request = Request(scope, receive)
            body = bytearray()
            async for part in request.stream():
                if len(body) + len(part) > MAX_RPC_BYTES:
                    return Response(status_code=413)
                body.extend(part)
            try:
                rpc = json.loads(body)
            except (ValueError, RecursionError):
                return JSONResponse({"error": "invalid_request"}, status_code=400)
            if (
                isinstance(rpc, dict)
                and rpc.get("method") == "tools/call"
                and isinstance(rpc.get("params"), dict)
                and rpc["params"].get("name") == "playbook_scaffold_standards"
            ):
                return self.challenge("insufficient_scope", write=True)
            receive = replay(bytes(body), receive)
        role = "admin" if write else "user"
        subject = claims["sub"]
        principal = Principal("oauth:" + subject, subject, role)
        bind_transport_user(scope, principal, self.issuer, claims["client_id"])
        return principal, receive


@dataclass(frozen=True)
class OAuthResource(ProtectedResource):
    introspection_url: str
    client_id: str
    client_secret: str = field(repr=False)

    @classmethod
    def from_env(cls, *, auth: bool, scaffold: bool) -> OAuthResource | None:
        keys = ("RESOURCE", "ISSUER", "INTROSPECTION_URL", "CLIENT_ID", "CLIENT_SECRET")
        values = [os.getenv("MCP_OAUTH_" + key, "").strip() for key in keys]
        if not any(values):
            return None
        if not auth or not all(values):
            raise SystemExit("OAuth requires MCP_AUTH=true and all five MCP_OAUTH_* settings")
        resource, issuer, endpoint, client_id, secret = values
        for url in (resource, issuer, endpoint):
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or "?" in url
                or "#" in url
                or "\\" in url
                or '"' in url
                or not url.isascii()
                or any(ord(c) <= 32 or ord(c) == 127 for c in url)
            ):
                raise SystemExit(
                    "Expected an absolute HTTPS URL without credentials, query or fragment"
                )
        if urlsplit(resource).path != "/mcp":
            raise SystemExit("MCP_OAUTH_RESOURCE must be the public https://host/mcp URL")
        if urlsplit(issuer).netloc != urlsplit(endpoint).netloc:
            raise SystemExit("Introspection must use the configured issuer's origin")
        return cls(resource, issuer, scaffold, endpoint, client_id, secret)

    async def introspect(self, token: str) -> dict:
        # Never follow redirects or derive the endpoint from token claims or Host.
        async with httpx.AsyncClient(
            timeout=5, follow_redirects=False, trust_env=False, verify=ssl.create_default_context()
        ) as client:
            result = await client.post(
                self.introspection_url,
                data={"token": token, "token_type_hint": "access_token"},
                auth=(quote_plus(self.client_id), quote_plus(self.client_secret)),
                headers={"Accept": "application/json"},
            )
            result.raise_for_status()
            return result.json()


def replay(body: bytes, receive: Receive) -> Receive:
    pending = True

    async def read():
        nonlocal pending
        if pending:
            pending = False
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return read
