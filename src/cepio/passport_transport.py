"""Explicit REST/MCP composition for reference-host Passport qualification.

Nothing imports or mounts this factory in the default production host. Identity
uses the existing CEPIO authentication implementation. Source/current-rights
authority belongs to the injected Passport session factory, never tool input.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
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


def build_passport_qualification_app(
    boundary: PassportQualificationBoundary,
    *,
    max_request_bytes: int = 16_384,
) -> FastAPI:
    """Mount a bounded read-only reference surface by explicit host selection."""
    if not isinstance(boundary, PassportQualificationBoundary):
        raise TypeError("Passport qualification boundary required")
    if type(max_request_bytes) is not int or max_request_bytes < 1:
        raise ValueError("Positive request bound required")
    from mcp.server.mcpserver import MCPServer
    from mcp.types import CallToolResult, TextContent, ToolAnnotations

    provider = ContextVarActorProvider()
    mount = _MCPMount()

    def tool_error():
        return CallToolResult(
            content=[TextContent(type="text", text="passport_unavailable")],
            is_error=True,
        )

    async def sanitize_tool_calls(context, call_next):
        if context.method != "tools/call":
            return await call_next(context)
        try:
            params = context.params
            if (
                type(params) is not dict
                or params.get("name") != "cepio_read_passports"
                or set(params) - {"name", "arguments", "_meta"}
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

    def server_for_lifespan():
        server = MCPServer(
            "CEPIO Passport qualification",
            middleware=[sanitize_tool_calls],
            instructions="Read-only linked Passport evidence; execution authority is NONE.",
        )

        @server.tool(
            name="cepio_read_passports",
            title="Read linked CEPIO Passports",
            annotations=ToolAnnotations(
                read_only_hint=True,
                destructive_hint=False,
                idempotent_hint=True,
                open_world_hint=False,
            ),
        )
        def read_passports(decision_id: Identifier) -> dict[str, Any]:
            actor = provider.current_actor()
            context = ExecutionContext(
                actor_id=actor.subject_id,
                actor_roles=frozenset(actor.roles),
                tenant_id=actor.tenant_id,
            )
            return boundary.read({"decision_id": decision_id}, context)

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

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse({"detail": _ERROR}, status_code=422)

    @app.exception_handler(Exception)
    async def unavailable(_request, _error):
        return JSONResponse({"detail": _ERROR}, status_code=503)

    @app.post("/qualification/passports/read")
    def read_passports(
        request: Request,
        query: PassportReadRequest,
        actor: ActorContext = Depends(get_actor_context),
    ) -> dict[str, Any]:
        if request.query_params:
            raise HTTPException(status_code=422, detail=_ERROR)
        try:
            return boundary.read(
                query,
                ExecutionContext(
                    actor_id=actor.actor_id,
                    actor_roles=frozenset(actor.roles),
                    tenant_id=actor.tenant_id,
                ),
            )
        except PassportUnavailable:
            raise HTTPException(status_code=503, detail=_ERROR) from None

    app.mount("/", mount)
    return app
