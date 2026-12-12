"""Opt-in Passport adapters over existing CEPIO authentication and MCP.

The default host supplies no Passport boundary. A trusted host may explicitly
select one before startup; source/current-rights authority belongs to that
session factory, never to a request, environment flag or transport adapter.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi import APIRouter
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .application_contract import ExecutionContext
from .auth import ActorContext, get_actor_context
from .integrations.microsoft.foundry_gateway import ContextVarActorProvider
from .integrations.microsoft.hosted_mcp import MCPActorBindingMiddleware, _transport_security
from .passport_qualification import (
    Identifier,
    PassportQualificationBoundary,
    PassportReadRequest,
    PassportUnavailable,
)


_ERROR = {"code": "passport_unavailable", "message": "Passport unavailable"}
_TOOL_NAME = "cepio_read_passports"


def _validate_configuration(boundary, max_request_bytes):
    if not isinstance(boundary, PassportQualificationBoundary):
        raise TypeError("Passport qualification boundary required")
    if type(max_request_bytes) is not int or max_request_bytes < 1:
        raise ValueError("Positive request bound required")


def _params_within_budget(params, max_bytes):
    remaining = max_bytes
    encoder = json.JSONEncoder(separators=(",", ":"), allow_nan=False, ensure_ascii=False)
    for chunk in encoder.iterencode(params):
        if len(chunk) > remaining:
            return False
        remaining -= len(chunk.encode("utf-8"))
        if remaining < 0:
            return False
    return True


class _BoundedBody:
    """Bound bytes before either HTTP adapter or the SDK parses JSON."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.max_bytes:
                await JSONResponse({"detail": _ERROR}, status_code=413)(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break
        delivered = False

        async def bounded_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, bounded_receive, send)


class _MCPMount:
    """Recreate the SDK's single-use session manager for every app lifespan."""

    current: ASGIApp | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.current is None:
            await JSONResponse({"detail": _ERROR}, status_code=503)(scope, receive, send)
            return
        await self.current(scope, receive, send)


def build_passport_router(
    boundary: PassportQualificationBoundary,
    *,
    max_request_bytes: int = 16_384,
) -> APIRouter:
    """Build one bounded REST route without changing the host's error handlers.

    The ASGI route bounds raw bytes before FastAPI parses the request body. Its
    validation/unexpected failures are sanitized locally; existing authentication
    HTTP errors retain their original status and Bearer challenge.
    """
    _validate_configuration(boundary, max_request_bytes)

    class PassportRoute(APIRoute):
        async def handle(self, scope, receive, send):
            await _BoundedBody(super().handle, max_request_bytes)(scope, receive, send)

        def get_route_handler(self):
            handler = super().get_route_handler()

            async def guarded(request):
                try:
                    return await handler(request)
                except RequestValidationError:
                    return JSONResponse({"detail": _ERROR}, status_code=422)
                except PassportUnavailable:
                    return JSONResponse({"detail": _ERROR}, status_code=503)
                except HTTPException:
                    raise
                except Exception:
                    return JSONResponse({"detail": _ERROR}, status_code=503)

            return guarded

    router = APIRouter(route_class=PassportRoute)

    @router.post("/qualification/passports/read", response_model=dict[str, Any])
    def read_passports(
        request: Request,
        query: PassportReadRequest,
        actor: ActorContext = Depends(get_actor_context),
    ) -> dict[str, Any] | JSONResponse:
        if request.query_params:
            return JSONResponse({"detail": _ERROR}, status_code=422)
        return boundary.read(
            query,
            ExecutionContext(
                actor_id=actor.actor_id,
                actor_roles=frozenset(actor.roles),
                tenant_id=actor.tenant_id,
            ),
        )

    return router


def register_passport_mcp_tool(
    server,
    actor_provider: ContextVarActorProvider,
    boundary: PassportQualificationBoundary,
    *,
    max_request_bytes: int = 16_384,
    exclusive: bool = False,
) -> None:
    """Add the read tool to one existing server and authenticated actor provider.

    Shared MCP bounds the selected tool's canonical parsed params, including
    metadata, before opening a Passport session. Tool selection follows SDK JSON
    parsing: this is not a raw HTTP byte limit. Other tools keep existing limits
    and errors. ``exclusive`` is only for the standalone Passport-only server.
    """
    _validate_configuration(boundary, max_request_bytes)
    from mcp.types import CallToolResult, TextContent, ToolAnnotations

    # SDK 2.x registration may preserve an existing same-name tool. Reject the
    # collision before altering either registry or middleware; otherwise the
    # advertised Passport operation could execute a different host callback.
    if server._tool_manager.get_tool(_TOOL_NAME) is not None:
        raise ValueError("Passport tool already registered")

    def tool_error():
        return CallToolResult(
            content=[TextContent(type="text", text="passport_unavailable")],
            is_error=True,
        )

    async def sanitize_tool_calls(context, call_next):
        if context.method != "tools/call":
            return await call_next(context)
        params = context.params
        selected = type(params) is dict and params.get("name") == _TOOL_NAME
        if not selected and not exclusive:
            return await call_next(context)
        try:
            if (
                not selected
                or set(params) - {"name", "arguments", "_meta"}
                or not _params_within_budget(params, max_request_bytes)
            ):
                return tool_error()
            PassportReadRequest.model_validate(params.get("arguments"))
            result = await call_next(context)
            encoded = result.model_dump(by_alias=True) if hasattr(result, "model_dump") else result
            if not isinstance(encoded, dict) or encoded.get("isError") or encoded.get("is_error"):
                return tool_error()
            return result
        except Exception:
            return tool_error()

    server.middleware.append(sanitize_tool_calls)

    @server.tool(
        name=_TOOL_NAME,
        title="Read linked CEPIO Passports",
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def read_passports(decision_id: Identifier) -> dict[str, Any]:
        actor = actor_provider.current_actor()
        context = ExecutionContext(
            actor_id=actor.subject_id,
            actor_roles=frozenset(actor.roles),
            tenant_id=actor.tenant_id,
        )
        return boundary.read({"decision_id": decision_id}, context)


def build_passport_qualification_app(
    boundary: PassportQualificationBoundary,
    *,
    max_request_bytes: int = 16_384,
) -> FastAPI:
    """Build the standalone Passport-only host with eager whole-body bounds."""
    _validate_configuration(boundary, max_request_bytes)
    from mcp.server.mcpserver import MCPServer

    provider = ContextVarActorProvider()
    mount = _MCPMount()

    def server_for_lifespan():
        server = MCPServer(
            "CEPIO Passport qualification",
            instructions="Read-only linked Passport evidence; execution authority is NONE.",
        )
        register_passport_mcp_tool(
            server,
            provider,
            boundary,
            max_request_bytes=max_request_bytes,
            exclusive=True,
        )
        return server

    @asynccontextmanager
    async def lifespan(_app):
        server = server_for_lifespan()
        mount.current = MCPActorBindingMiddleware(
            server.streamable_http_app(
                streamable_http_path="/mcp",
                stateless_http=True,
                json_response=True,
                transport_security=_transport_security(),
            ),
            provider,
        )
        try:
            async with server.session_manager.run():
                yield
        finally:
            mount.current = None

    app = FastAPI(title="CEPIO Passport runtime qualification", lifespan=lifespan)
    app.add_middleware(_BoundedBody, max_bytes=max_request_bytes)

    @app.exception_handler(Exception)
    async def unavailable(_request, _error):
        return JSONResponse({"detail": _ERROR}, status_code=503)

    app.include_router(build_passport_router(boundary, max_request_bytes=max_request_bytes))
    app.mount("/", mount)
    return app
