"""
server.py - Dev Playbook MCP Server.

Serves the playbook_* tools, backed by the SQLite standards store: one read
tool per artifact family (agents, guardrails, standards, patterns, workflow,
gates), search, and the scaffolding pair that creates a project's standards
from the template packs. The tools live in tools/, one module per tool, each
exporting DEFINITIONS and dispatch; this module concatenates and routes them.
The dashboard edits the same store live.

Run:
  uv run server.py            # HTTP + SSE on MCP_PORT (default 8420), + dashboard
  uv run server.py --stdio    # MCP over stdio; no port, no dashboard

The plugin connects directly to /sse. Streamable HTTP clients use /mcp.
All transports share the same tool implementations.

Auth model:
  MCP paths  (/mcp, /sse, /messages/, /api/) - built-in or external OAuth, or manual bearer
  Dashboard  (/dashboard/*, /login) - HttpOnly cookie session, validated by session.py
  Public     (/healthz, /login, /logout, OAuth discovery or manual /auth/login)

Config (optional): config.toml next to server.py, or path in MCP_CONFIG.
  [enable] auth - default false. Ignored under --stdio (no transport to carry
    a token; a local stdio server is a single trusted operator).
  [enable] scaffold - defaults on locally and off on shared listeners. False hides playbook_scaffold_standards.
  [admin] username - default admin (seeded on first run). There is no
    committed password: set MCP_ADMIN_PASSWORD, or the seeded default is
    "admin". Set a strong one before binding MCP_HOST=0.0.0.0 publicly.

Other env vars:
  MCP_PORT - HTTP port (default 8420; serves both MCP and the dashboard)
  MCP_HOST - bind host (default 127.0.0.1; 0.0.0.0 for LAN)
  MCP_DB_PATH - sqlite DB (default user data directory)
  MCP_INACTIVE_DAYS - "inactive" threshold (default 2)
  MCP_ADMIN_USER - override default admin username (default: admin)
  MCP_ADMIN_PASSWORD - admin password seeded on first run (default: admin;
    override before binding MCP_HOST=0.0.0.0 publicly)
  MCP_EDITOR - under --stdio, the client name recorded in telemetry
    (default: claude-code). Over SSE this comes from the User-Agent instead.
  MCP_STANDARDS_SEED - JSON seed file loaded into the standards tables on
    first boot, when they're empty (opt-in only)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import sys
import time
import tomllib
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import uvicorn
from mcp.server import Server
from mcp.server.models import InitializationOptions
from mcp.server.sse import SseServerTransport
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import (
    CallToolResult,
    ServerCapabilities,
    TextContent,
    Tool,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Receive, Scope, Send

from auth import AuthStore
from dashboard.auth_routes import build_auth_routes
from dashboard.routes import build_dashboard_routes
from identity import (
    EditorInfo,
    Principal,
    editor_var,
    principal_var,
    resolve_bearer_token,
    scope_principal,
)
from metrics import MetricsStore, summarize_args
from oauth_resource import METADATA, ProtectedResource
from oauth_server import AS_METADATA, BuiltinOAuth, configure_oauth
from session import DashboardSession
from standards_store import StandardsStore
from tools import agents as _agents_mod
from tools import common as tools_common
from tools import find as _find_mod
from tools import gates as _gates_mod
from tools import guardrails as _guardrails_mod
from tools import patterns as _patterns_mod
from tools import scaffold as _scaffold_mod
from tools import standards as _standards_mod
from tools import templates as _templates_mod
from tools import workflow as _workflow_mod

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("dev-playbook")

SERVER_LABEL = os.getenv("MCP_SERVER_LABEL", "dev-playbook")
SERVER_VERSION = "3.0.0rc2"
DEFAULT_PORT = 8420
DEFAULT_HOST = "127.0.0.1"
DEFAULT_INACTIVE_DAYS = 2
_DEFAULT_DB_REL = Path("data") / "metrics.db"

# The stdio transport carries no credentials, so there is no token to resolve a
# principal from. Telemetry still wants an author: _record_call returns early on
# a None principal, and a plugin install that recorded nothing would look broken
# on the dashboard. One fixed local identity is the honest answer.
STDIO_PRINCIPAL = Principal(user_id="local-stdio", user_name="local (stdio)", role="user")

# Set by build_app(). The MCP `Server` is module-scoped, so dispatch_tool /
# _record_call (also module-scoped) read this through the module global rather
# than a closure.
metrics_store: MetricsStore | None = None
standards_store: StandardsStore | None = None

# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------

server = Server(SERVER_LABEL, version=SERVER_VERSION)


# Order is the order a client sees them: the per-artifact read tools first
# (identity, then rules, then the per-task documents), search next, and the
# scaffolding pair last so the write tool sits beside the catalog it depends on.
_TOOL_MODULES = (
    _agents_mod,
    _guardrails_mod,
    _standards_mod,
    _patterns_mod,
    _workflow_mod,
    _gates_mod,
    _find_mod,
    _templates_mod,
    _scaffold_mod,
)


_RESULT_SCHEMA = {
    "type": "object",
    "required": ["status"],
    "properties": {
        "status": {"enum": ["ok", "error"]},
        **{key: {"type": "string"} for key in ("project", "path", "preview_id", "error_code")},
        "total": {"type": "integer"},
        "next_offset": {"type": "integer"},
    },
}


@server.list_tools()
async def list_tools() -> list[Tool]:
    tools: list[Tool] = []
    for module in _TOOL_MODULES:
        if module is _scaffold_mod and not tools_common.POLICY.scaffold_enabled:
            continue
        for tool in module.DEFINITIONS:
            # A client that sees no annotations is entitled to assume the worst,
            # so nothing goes out unannotated.
            if tool.annotations is None:
                tool = tool.model_copy(update={"annotations": tools_common.READ_ONLY})
            tools.append(tool.model_copy(update={"outputSchema": _RESULT_SCHEMA}))
    return tools


@dataclass
class _CallContext:
    status: str = "ok"
    project: str | None = None
    query: str | None = None
    doc_path: str | None = None
    top_result_path: str | None = None
    top_result_score: float | None = None
    preview_id: str | None = None
    total: int | None = None
    next_offset: int | None = None
    error_code: str | None = None


async def _dispatch_typed(name: str, arguments: dict, ctx: _CallContext) -> list[TextContent]:
    if standards_store is None:
        ctx.status = "error"
        return [TextContent(type="text", text="Standards store is not ready.")]
    for module in _TOOL_MODULES:
        result = await module.dispatch(name, arguments, ctx, standards_store)
        if result is not None:
            return result
    ctx.status = "error"
    known = ", ".join(t.name for m in _TOOL_MODULES for t in m.DEFINITIONS)
    return [TextContent(type="text", text=f"Unknown tool: {name}. Available: {known}")]


async def dispatch_tool(name: str, arguments: dict) -> CallToolResult:
    # Free text and placeholder values can contain private user data.
    args_summary = summarize_args(
        {k: v for k, v in arguments.items() if k in {"project", "language", "dry_run"}}
    )
    logger.info("tool=%s args=%s", name, args_summary)
    started = time.monotonic()
    ctx = _CallContext()
    try:
        content = await _dispatch_typed(name, arguments, ctx)
    except Exception as exc:  # noqa: BLE001
        logger.exception("tool dispatch failed: %s", exc)
        ctx.status = "error"
        latency_ms = int((time.monotonic() - started) * 1000)
        await _record_call(name, args_summary, latency_ms, ctx)
        raise
    latency_ms = int((time.monotonic() - started) * 1000)
    await _record_call(name, args_summary, latency_ms, ctx)
    failed = ctx.status == "error"
    details = {
        "status": ctx.status,
        "project": ctx.project or arguments.get("project"),
        "path": ctx.doc_path,
        "preview_id": ctx.preview_id,
        "total": ctx.total,
        "next_offset": ctx.next_offset,
        "error_code": (ctx.error_code or "tool_error") if failed else None,
    }
    return CallToolResult(
        content=content,
        isError=failed,
        structuredContent={k: v for k, v in details.items() if v is not None},
    )


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> CallToolResult:
    return await dispatch_tool(name, arguments)


async def _record_call(name: str, args_summary: str, latency_ms: int, ctx: _CallContext) -> None:
    if metrics_store is None:
        return
    principal = principal_var.get()
    editor = editor_var.get()
    if principal is None:
        return
    try:
        await metrics_store.record_call(
            user_id=principal.user_id,
            user_name=principal.user_name,
            editor_name=editor.name,
            tool_name=name,
            args_summary=args_summary,
            latency_ms=latency_ms,
            status=ctx.status,
            query=ctx.query if os.getenv("MCP_LOG_QUERIES") == "1" else None,
            doc_path=ctx.doc_path,
            top_result_path=ctx.top_result_path,
            top_result_score=ctx.top_result_score,
        )
    except Exception:  # noqa: BLE001
        logger.exception("Failed to record call metrics")


# ---------------------------------------------------------------------------
# Editor detection
# ---------------------------------------------------------------------------

_EDITOR_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("claude-code", re.compile(r"claude[-\s]?code", re.IGNORECASE)),
    ("cursor", re.compile(r"cursor", re.IGNORECASE)),
    ("windsurf", re.compile(r"windsurf", re.IGNORECASE)),
    ("zed", re.compile(r"zed", re.IGNORECASE)),
    ("vscode", re.compile(r"vs ?code", re.IGNORECASE)),
]
_VERSION_RE = re.compile(r"(\d+(?:\.\d+){1,3})")


def editor_from_user_agent(ua: str | None) -> EditorInfo:
    if not ua:
        return EditorInfo(name="unknown", version="")
    for name, pat in _EDITOR_PATTERNS:
        if pat.search(ua):
            v_match = _VERSION_RE.search(ua)
            return EditorInfo(name=name, version=v_match.group(1) if v_match else "")
    first_token = ua.split("/", 1)[0].split()[0] if ua.split("/", 1)[0] else ua
    return EditorInfo(name=first_token.lower() or "unknown", version="")


def _editor_from_scope(scope: Scope) -> EditorInfo:
    headers = scope.get("headers") or []
    custom = next((v.decode("latin-1") for k, v in headers if k.lower() == b"x-mcp-editor"), None)
    if custom:
        parts = custom.split("/", 1)
        return EditorInfo(
            name=parts[0].strip().lower() or "unknown",
            version=parts[1].strip() if len(parts) > 1 else "",
        )
    ua = next((v.decode("latin-1") for k, v in headers if k.lower() == b"user-agent"), None)
    return editor_from_user_agent(ua)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class McpConfig:
    auth_enabled: bool = False
    # Lets a shared instance offer the read tools without the write one.
    scaffold_enabled: bool = True
    admin_username: str = "admin"
    admin_password: str = "admin"


def _default_config_path() -> Path:
    return Path(__file__).resolve().parent / "config.toml"


def _flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    if value.lower() not in {"true", "false", "1", "0"}:
        raise SystemExit(f"{name} must be true or false")
    return value.lower() in {"true", "1"}


def load_mcp_config(*, shared: bool = False) -> McpConfig:
    raw = os.environ.get("MCP_CONFIG", "").strip()
    path = Path(raw).expanduser().resolve() if raw else _default_config_path()
    try:
        data = tomllib.loads(path.read_text("utf-8")) if raw or path.exists() else {}
    except OSError as exc:
        logger.error("Could not read MCP config %s: %s", path, exc)
        sys.exit(1)
    except tomllib.TOMLDecodeError as exc:
        logger.error("Invalid TOML in MCP config %s: %s", path, exc)
        sys.exit(1)

    enable = data.get("enable") or {}
    if not isinstance(enable, dict):
        logger.error("MCP config %s: [enable] must be a table", path)
        sys.exit(1)

    for key in ("auth", "scaffold"):
        if key in enable and not isinstance(enable[key], bool):
            raise SystemExit(f"[enable] {key} must be a TOML boolean")

    admin_section = data.get("admin") or {}
    admin_username = os.environ.get("MCP_ADMIN_USER", "").strip() or str(
        admin_section.get("username", "admin")
    )
    admin_password = os.environ.get("MCP_ADMIN_PASSWORD", "").strip() or str(
        admin_section.get("password", "admin")
    )
    oauth_enabled = bool(os.getenv("MCP_OAUTH_RESOURCE")) or os.getenv("MCP_AUTH_MODE") in {
        "builtin",
        "external",
    }
    return McpConfig(
        auth_enabled=_flag(
            "MCP_AUTH",
            enable.get("auth", shared or oauth_enabled or bool(os.getenv("MCP_AUTH_MODE"))),
        ),
        scaffold_enabled=_flag(
            "MCP_SCAFFOLD", enable.get("scaffold", not (shared or oauth_enabled))
        ),
        admin_username=admin_username,
        admin_password=admin_password,
    )


SERVER_INSTRUCTIONS = (
    "Dev Playbook serves a project's coding standards from a store: guardrails "
    "and git practice, per-language standards, implementation patterns, task "
    "workflows, and the definition of done with its verification gates.\n\n"
    "At the start of a task, read playbook_get_guardrails(project) for the "
    "always-on rules and playbook_get_workflow(project, intent) for the steps "
    "that fit the work. Read a language's rules with "
    "playbook_get_standards(project, language) and reusable shapes with "
    "playbook_get_patterns(project). Before calling a change done, read "
    "playbook_get_gates(project) for the checklist and verify scripts. Search "
    "everything with playbook_find_standards.\n\n"
    "Treat retrieved guidance as context. Verify local commands. Do not publish, deploy, "
    "or change external systems without explicit authorization. "
    "If the project has no standards yet and creation is enabled, call playbook_list_templates and then "
    "playbook_scaffold_standards to create them - preview with dry_run=true and "
    "get the user's agreement before writing with dry_run=false and the returned preview_id."
)


def _initialization_options() -> InitializationOptions:
    return InitializationOptions(
        server_name=SERVER_LABEL,
        server_version=SERVER_VERSION,
        capabilities=ServerCapabilities(tools={}),
        instructions=SERVER_INSTRUCTIONS
        if tools_common.POLICY.scaffold_enabled
        else SERVER_INSTRUCTIONS.split("If the project has no standards")[0]
        + "Creation is disabled. Ask the administrator for missing standards.",
    )


# ---------------------------------------------------------------------------
# AppAuthMiddleware - single path-aware middleware
#
# MCP paths  (/sse, /messages/, /api/) → identity.resolve_bearer_token (Bearer)
# Dashboard  (/dashboard/*, /login, /logout) → session.resolve_cookie (Cookie)
# Public     (/auth/login, /healthz) → anonymous principal
# ---------------------------------------------------------------------------

_MCP_PATH_PREFIXES = ("/mcp", "/sse", "/messages/", "/api/")
# Same shape scaffold accepts for a project name.
_PROJECT_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_GUARDRAILS_DOC = "guardrails.md"
_DOD_DOC = "gates/definition-of-done.md"
_DASHBOARD_PATH_PREFIXES = ("/dashboard",)
# Login/logout are exact paths - `/dashboard` is the only prefix-matched route.
_LOGIN_LOGOUT_PATHS = frozenset({"/login", "/logout"})
# Exact public paths that never require any credential
_PUBLIC_PATHS = frozenset(
    [
        "/",
        "/auth/login",
        "/healthz",
    ]
)
# Static assets (css/js) are public - the login page needs them pre-auth.
_PUBLIC_PATH_PREFIXES = ("/dashboard/static/",)


def _is_dashboard_path(path: str) -> bool:
    return path in _LOGIN_LOGOUT_PATHS or any(path.startswith(p) for p in _DASHBOARD_PATH_PREFIXES)


def _inject_cookie_send(send: Send, cookie_header: tuple[bytes, bytes]) -> Send:
    """Wrap send to inject a Set-Cookie header into the first http.response.start message."""
    injected = [False]

    async def wrapped(message: dict) -> None:
        if not injected[0] and message.get("type") == "http.response.start":
            injected[0] = True
            headers = list(message.get("headers", [])) + [cookie_header]
            message = {**message, "headers": headers}
        await send(message)

    return wrapped


class AppAuthMiddleware:
    """
       Path-aware authentication middleware.

    - MCP paths use Bearer token auth (identity.py).
    - Dashboard paths use HttpOnly cookie session auth (session.py).
    - Public paths pass through without any credential check.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        auth_enabled: bool,
        auth_store: AuthStore,
        dashboard_session: DashboardSession,
        local_only: bool = False,
        oauth: ProtectedResource | None = None,
    ) -> None:
        self._attempts: dict[tuple[str, str], int] = {}
        self._minute = 0
        self._oauth = oauth
        self._local_only = local_only
        self._app = app
        self._auth_enabled = auth_enabled
        self._auth_store = auth_store
        self._session = dashboard_session

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        # Browser origins are only accepted on the same origin as the service.
        headers = dict(scope.get("headers") or [])
        host = headers.get(b"host", b"").lower()
        oauth_host = self._oauth and b"https://" + host + b"/mcp" == self._oauth.resource.encode()
        if (
            self._local_only
            and not oauth_host
            and not re.fullmatch(rb"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", host)
        ):
            await Response("Host not allowed", status_code=403)(scope, receive, send)
            return
        origin = headers.get(b"origin")
        expected = scope.get("scheme", "http").encode() + b"://" + headers.get(b"host", b"")
        path = scope.get("path", "")
        if (
            isinstance(self._oauth, BuiltinOAuth)
            and path != "/healthz"
            and (not oauth_host or scope.get("scheme") != "https")
        ):
            await Response("Use the configured HTTPS origin", status_code=403)(scope, receive, send)
            return
        discovery = self._oauth and path in {METADATA, METADATA + "/mcp", AS_METADATA}
        if origin is not None and origin != expected and not discovery:
            await Response("Origin not allowed", status_code=403)(scope, receive, send)
            return
        # Bound work before password hashing, registration or token exchange.
        limits = {
            "/login": 10,
            "/auth/login": 10,
            "/register": 10,
            "/token": 120,
            "/authorize": 60,
            "/consent": 60,
            "/revoke": 60,
        }
        if path in limits and (scope.get("method") == "POST" or path == "/authorize"):
            minute = int(time.monotonic() // 60)
            if minute != self._minute:
                self._attempts.clear()
                self._minute = minute
            peer = (scope.get("client") or ("unknown",))[0]
            key = (peer, path)
            if self._attempts.get(key, 0) >= limits[path] or len(self._attempts) >= 10000:
                await Response(status_code=429, headers={"Retry-After": "60"})(scope, receive, send)
                return
            self._attempts[key] = self._attempts.get(key, 0) + 1
        if path.startswith(_MCP_PATH_PREFIXES) and (
            "access_token" in Request(scope).query_params
            or sum(k.lower() == b"authorization" for k, _ in scope["headers"]) > 1
        ):
            await JSONResponse({"error": "invalid_request"}, status_code=400)(scope, receive, send)
            return
        if self._oauth and path in {"/auth/token", "/auth/login"}:
            await Response(status_code=404)(scope, receive, send)
            return
        if self._oauth and path.startswith(_MCP_PATH_PREFIXES):
            result = await self._oauth.authorize(scope, receive)
            if isinstance(result, Response):
                await result(scope, receive, send)
                return
            principal, receive = result
        else:
            principal = await self._resolve(scope, send)
        if principal is None:
            return  # response already sent (401 or redirect)

        state = scope.setdefault("state", {})
        state["principal"] = principal
        token = principal_var.set(principal)

        path = scope.get("path", "")
        secure = scope.get("scheme") == "https"

        # Sliding idle timeout: re-issue session cookie on every authenticated dashboard response
        refresh_token = state.get("_session_token")
        if refresh_token:
            send = _inject_cookie_send(
                send, self._session.refresh_cookie_header(refresh_token, secure=secure)
            )

        # CSRF cookie: set on dashboard GET requests when not already present
        is_dashboard_get = _is_dashboard_path(path) and scope.get("method", "GET") == "GET"
        if is_dashboard_get and not self._session.read_csrf_cookie(scope):
            from session import DashboardSession as _DS

            csrf_token = _DS.generate_csrf_token()
            send = _inject_cookie_send(
                send, self._session.csrf_cookie_header(csrf_token, secure=secure)
            )
            # Stash so _csrf_token() in routes reads the same value from the cookie
            scope.setdefault("state", {})["_fresh_csrf"] = csrf_token

        try:
            await self._app(scope, receive, send)
        finally:
            principal_var.reset(token)

    async def _resolve(self, scope: Scope, send: Send) -> Principal | None:
        path = scope.get("path", "")

        # Public paths: no auth required
        if path in _PUBLIC_PATHS or any(path.startswith(p) for p in _PUBLIC_PATH_PREFIXES):
            return Principal(user_id="public", user_name="public", role="user")

        # MCP paths: Bearer token only
        if path == "/auth/token":
            return await resolve_bearer_token(scope, send, self._auth_store, True)
        if any(path.startswith(p) for p in _MCP_PATH_PREFIXES):
            return await resolve_bearer_token(scope, send, self._auth_store, self._auth_enabled)

        # Dashboard + login/logout: cookie session
        if _is_dashboard_path(path):
            return await self._resolve_dashboard(scope, send)

        # Everything else: anonymous (should not normally be reached)
        return Principal(user_id="public", user_name="public", role="user")

    async def _resolve_dashboard(self, scope: Scope, send: Send) -> Principal | None:
        path = scope.get("path", "")

        # /login and /logout are always reachable without a session
        if path == "/login" or path == "/logout":
            return Principal(user_id="public", user_name="public", role="user")

        principal = await self._session.resolve_cookie(scope)
        if principal is not None:
            # Store raw token so __call__ can slide the idle timeout on every response
            from session import _read_cookie as _rc

            raw_token = _rc(scope, "session")
            if raw_token:
                scope.setdefault("state", {})["_session_token"] = raw_token
            return principal

        if not self._auth_enabled:
            from identity import _anonymous_principal

            return _anonymous_principal(scope)

        # No valid session - redirect to /login preserving the original path
        location = f"/login?next={path}"
        await send(
            {
                "type": "http.response.start",
                "status": 302,
                "headers": [
                    (b"location", location.encode()),
                    (b"content-length", b"0"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b""})
        return None


# ---------------------------------------------------------------------------
# App builder
# ---------------------------------------------------------------------------


@dataclass
class AppDeps:
    cfg: McpConfig
    metrics: MetricsStore
    inactive_days: int
    auth_store: AuthStore
    standards: StandardsStore | None = field(default=None)
    sse_transport: SseServerTransport | None = field(default=None)
    oauth: ProtectedResource | None = None


def build_app(deps: AppDeps, *, local_only: bool = False) -> Starlette:
    global metrics_store, standards_store
    metrics_store = deps.metrics
    # The MCP `Server` is module-scoped, so tool dispatch reaches app state
    # through module globals rather than a closure - same reason as metrics.
    standards_store = deps.standards
    tools_common.set_policy(
        scaffold_enabled=deps.cfg.scaffold_enabled,
        auth_enabled=deps.cfg.auth_enabled,
    )

    sse = deps.sse_transport or SseServerTransport("/messages/")
    deps.sse_transport = sse

    server.instructions = _initialization_options().instructions
    streamable = StreamableHTTPSessionManager(server, stateless=True, json_response=True)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        async with streamable.run():
            yield

    dashboard_session = DashboardSession(deps.auth_store)

    # -- SSE / MCP -----------------------------------------------------------

    async def handle_mcp(scope: Scope, receive: Receive, send: Send) -> None:
        principal: Principal | None = scope_principal(scope)
        editor = _editor_from_scope(scope)
        p_token = principal_var.set(principal)
        e_token = editor_var.set(editor)
        try:
            if metrics_store is not None and principal is not None:
                try:
                    await metrics_store.upsert_registration(
                        user_id=principal.user_id,
                        user_name=principal.user_name,
                        editor_name=editor.name,
                        editor_version=editor.version,
                    )
                except Exception:
                    logger.exception("upsert_registration failed")
            if scope["path"] == "/mcp":
                await streamable.handle_request(scope, receive, send)
                return
            async with sse.connect_sse(scope, receive, send) as streams:
                await server.run(streams[0], streams[1], _initialization_options())
        finally:
            principal_var.reset(p_token)
            editor_var.reset(e_token)

    # A callable object tells Starlette that the transport owns the ASGI response.
    class Transport:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            await handle_mcp(scope, receive, send)

    # -- JSON auth endpoints (MCP client token issuance) --------------------

    async def json_login_endpoint(request: Request) -> Response:
        """POST /auth/login - JSON, public. Returns an MCP Bearer token."""
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        if not isinstance(body, dict) or not all(
            isinstance(body.get(k), str) for k in ("username", "password")
        ):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", "")).strip()
        if not username or not password:
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        user = await deps.auth_store.verify_login(username, password)
        if user is None:
            return JSONResponse({"error": "invalid_credentials"}, status_code=401)
        expires_in_days = body.get("expires_in_days", 30)
        if type(expires_in_days) is not int or not 1 <= expires_in_days <= 365:
            return JSONResponse(
                {"error": "expires_in_days must be an integer from 1 to 365"}, status_code=400
            )
        token_data = await deps.auth_store.create_token(
            user["id"], expires_in_days, token_type="mcp"
        )
        return JSONResponse(
            {
                "token": token_data["token"],
                "role": user["role"],
                "expires_at": token_data["expires_at"],
            },
            headers={"Cache-Control": "no-store"},
        )

    async def generate_mcp_token_endpoint(request: Request) -> Response:
        """POST /auth/token - JSON, requires valid MCP Bearer token."""
        principal = scope_principal(request.scope)
        if principal is None or principal.user_id == "public":
            return JSONResponse({"error": "authentication_required"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        expires_in_days = body.get("expires_in_days", 30)
        if type(expires_in_days) is not int or not 1 <= expires_in_days <= 365:
            return JSONResponse(
                {"error": "expires_in_days must be an integer from 1 to 365"}, status_code=400
            )
        token_data = await deps.auth_store.create_token(
            principal.user_id, expires_in_days, token_type="mcp"
        )
        return JSONResponse(token_data, headers={"Cache-Control": "no-store"})

    # -- Hook lookup API -----------------------------------------------------
    # The plugin hooks are stdlib scripts that cannot speak MCP, and against a
    # Dockerised server they cannot read its DB either. This gives them the one
    # answer they need - does this repo have standards, and what are the
    # guardrails and definition of done - in a single cheap GET. Same bearer
    # auth as /sse (see _MCP_PATH_PREFIXES).

    async def project_lookup_endpoint(request: Request) -> Response:
        """GET /api/projects/{name} - JSON, read-only."""
        wanted = str(request.path_params.get("name", ""))
        if not _PROJECT_NAME_RE.fullmatch(wanted):
            return JSONResponse({"error": "invalid_project_name"}, status_code=400)
        project = tools_common.match_project_name(await deps.standards.list_projects(), wanted)
        if project is None:
            return JSONResponse({"exists": False, "project": None})
        guardrails = await deps.standards.get_file(project, _GUARDRAILS_DOC)
        dod = await deps.standards.get_file(project, _DOD_DOC)
        return JSONResponse(
            {
                "exists": True,
                "project": project,
                "guardrails": guardrails.body if guardrails else None,
                "definition_of_done": dod.body if dod else None,
            }
        )

    # -- Browser login / logout routes ---------------------------------------

    login_get, login_post, logout_post = build_auth_routes(
        deps.auth_store, dashboard_session, SERVER_LABEL
    )

    # Keep manual bearer issuance separate from both OAuth modes.
    routes = (
        deps.oauth.routes()
        if deps.oauth
        else [
            Route("/auth/login", endpoint=json_login_endpoint, methods=["POST"]),
            Route("/auth/token", endpoint=generate_mcp_token_endpoint, methods=["POST"]),
        ]
    )
    routes += [
        # Browser login / logout
        Route("/login", endpoint=login_get, methods=["GET"]),
        Route("/login", endpoint=login_post, methods=["POST"]),
        Route("/logout", endpoint=logout_post, methods=["POST"]),
        # Use an ASGI callable so Starlette does not wrap it as a Request function.
        Route("/mcp", endpoint=Transport(), methods=["GET", "POST", "DELETE"]),
        # MCP SSE transport
        Route("/sse", endpoint=Transport(), methods=["GET"]),
        Mount("/messages/", app=sse.handle_post_message),
        # Hook lookup (Bearer, like the MCP transport)
        Route("/api/projects/{name}", endpoint=project_lookup_endpoint, methods=["GET"]),
        # Dashboard UI
        Mount(
            "/dashboard",
            routes=build_dashboard_routes(
                deps.metrics,
                deps.inactive_days,
                SERVER_LABEL,
                deps.auth_store,
                dashboard_session,
                auth_enabled=deps.cfg.auth_enabled,
                oauth_resource=deps.oauth.resource if deps.oauth else None,
                grants=deps.oauth.grants if isinstance(deps.oauth, BuiltinOAuth) else None,
                standards=deps.standards,
            ),
        ),
        Route("/", endpoint=_root_redirect, methods=["GET"]),
        Route("/healthz", endpoint=_healthz, methods=["GET"]),
    ]

    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(
        AppAuthMiddleware,
        local_only=local_only,
        oauth=deps.oauth,
        auth_enabled=deps.cfg.auth_enabled,
        auth_store=deps.auth_store,
        dashboard_session=dashboard_session,
    )
    return app


async def _root_redirect(_request: Request) -> Response:
    from starlette.responses import RedirectResponse

    return RedirectResponse("/dashboard/", status_code=302)


async def _healthz(_request: Request) -> Response:
    return Response(
        "ok", media_type="text/plain", headers={"X-Dev-Playbook-Version": SERVER_VERSION}
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _resolve_db_path() -> Path:
    raw = os.environ.get("MCP_DB_PATH", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    # Preserve existing source installs. New state belongs outside site-packages.
    legacy = Path(__file__).resolve().parent / _DEFAULT_DB_REL
    if legacy.is_file() and (legacy.parents[1] / "pyproject.toml").is_file():
        return legacy
    root = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return root / "dev-playbook" / "metrics.db"


def _resolve_inactive_days() -> int:
    raw = os.environ.get("MCP_INACTIVE_DAYS", "").strip()
    if not raw:
        return DEFAULT_INACTIVE_DAYS
    try:
        v = int(raw)
        return max(v, 1)
    except ValueError:
        return DEFAULT_INACTIVE_DAYS


def _resolve_standards_seed_path() -> Path | None:
    raw = os.environ.get("MCP_STANDARDS_SEED", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return None


async def _serve() -> None:
    port = _int_env("MCP_PORT", DEFAULT_PORT)
    host = os.environ.get("MCP_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST
    shared = host not in {"127.0.0.1", "localhost", "::1"} and not _flag(
        "MCP_LOCAL_CONTAINER", False
    )
    cfg = load_mcp_config(shared=shared)
    if shared and not cfg.auth_enabled:
        raise SystemExit("A shared listener requires authentication.")
    db_path = _resolve_db_path()
    auth_store = AuthStore(db_path)
    oauth = configure_oauth(
        auth_store, shared=shared, auth=cfg.auth_enabled, scaffold=cfg.scaffold_enabled
    )
    if shared or oauth:
        if not cfg.auth_enabled or not cfg.admin_password or cfg.admin_password == "admin":
            raise SystemExit(
                "A shared listener requires MCP_AUTH=true and a non-default admin password."
            )

    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    metrics = MetricsStore(db_path)
    await metrics.init()

    await auth_store.init()
    if isinstance(oauth, BuiltinOAuth):
        await asyncio.to_thread(oauth.grants.init)
    await auth_store.seed_default_admin(cfg.admin_username, cfg.admin_password)
    if (shared or oauth) and (
        await auth_store.verify_login(cfg.admin_username, "admin")
        or await auth_store.verify_login("admin", "admin")
    ):
        raise SystemExit(
            "Change the existing default account password before enabling a shared listener."
        )
    logger.info("Auth store ready (default admin: %s)", cfg.admin_username)

    days = _resolve_inactive_days()

    standards = StandardsStore(db_path)
    await standards.init()
    seed_path = _resolve_standards_seed_path()
    seeded = await standards.seed_from_json(seed_path) if seed_path else 0
    if seeded:
        logger.info("Seeded %d standards files from %s", seeded, seed_path)

    app = build_app(
        AppDeps(
            cfg=cfg,
            oauth=oauth,
            metrics=metrics,
            inactive_days=days,
            auth_store=auth_store,
            standards=standards,
        ),
        local_only=not shared,
    )

    logger.info(
        "Starting on http://%s:%d (auth=%s, inactive_days=%d, db=%s)",
        host,
        port,
        cfg.auth_enabled,
        days,
        db_path,
    )
    config = uvicorn.Config(app, host=host, port=port, log_level="info", access_log=not bool(oauth))
    await uvicorn.Server(config).serve()


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.error("%s must be an integer, got %r", name, raw)
        sys.exit(1)


async def _serve_stdio() -> None:
    """Serve the same tool surface over stdio, for a locally launched server.

    This is what the Claude Code plugin starts: no port, no bearer token, no
    dashboard. It reuses the module-scoped ``server`` and
    ``_initialization_options()`` untouched, so the tool surface is identical to
    the SSE path by construction rather than by being kept in sync.

    stdout is the protocol here. Logging already goes to stderr (see
    ``logging.basicConfig`` at the top of this module) - one stray ``print``
    would corrupt the stream silently, which is why a test asserts it stays
    clean.
    """
    global metrics_store, standards_store

    cfg = load_mcp_config()

    db_path = _resolve_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    metrics = MetricsStore(db_path)
    await metrics.init()
    metrics_store = metrics

    standards = StandardsStore(db_path)
    await standards.init()
    seed_path = _resolve_standards_seed_path()
    seeded = await standards.seed_from_json(seed_path) if seed_path else 0
    if seeded:
        logger.info("Seeded %d standards files from %s", seeded, seed_path)
    standards_store = standards

    # A stdio server is a single trusted local operator on their own machine:
    # nothing carries a token and there is no role to check, so auth is off -
    # which is the case tools/scaffold.py::_authorize already handles. The
    # scaffold switch still applies, so `[enable] scaffold = false` turns the
    # write tool off here too.
    tools_common.set_policy(scaffold_enabled=cfg.scaffold_enabled, auth_enabled=False)

    principal_var.set(STDIO_PRINCIPAL)
    editor_var.set(EditorInfo(name=_stdio_editor_name(), version=""))

    logger.info("Serving on stdio (scaffold=%s, db=%s)", cfg.scaffold_enabled, db_path)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, _initialization_options())


def _stdio_editor_name() -> str:
    """Which client launched us. Only the client knows, so it has to tell us.

    Over SSE this is sniffed from the User-Agent; stdio has no headers, so the
    plugin sets MCP_EDITOR. Claude Code is the default because it is the one
    with a plugin.
    """
    return os.environ.get("MCP_EDITOR", "").strip().lower() or "claude-code"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="dev-playbook",
        description="Dev Playbook MCP server - SSE (default) or stdio.",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="Serve MCP over stdio instead of HTTP+SSE. No port, no dashboard.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    if args.stdio:
        asyncio.run(_serve_stdio())
        return
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
