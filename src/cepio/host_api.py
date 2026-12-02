from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import api as legacy
from .integrations.microsoft.hosted_mcp import build_hosted_mcp
from .integrations.microsoft.hosted_mcp import build_hosted_mcp_with_passports
from .management_remote import build_remote_management_router
from .management_runtime import build_management_service
from .passport_qualification import PassportQualificationBoundary
from .passport_transport import build_passport_router
from .public_api import app


# The hosted CEPIO process exposes three deliberately separate protocol surfaces:
# - /api/v1/*: Application Contract for industrial applications and SDK clients;
# - /management/v1/*: authenticated, read-only Management Contract projection;
# - /mcp: authenticated Streamable HTTP MCP projection for agents/Copilot/Foundry.
#
# All three surfaces converge on the same runtime, policy engine and industrial
# capability contracts. The standalone `cepio-management` process remains
# loopback-only and remote management mutation remains intentionally absent.
_management_service = build_management_service(legacy.runtime)
_management_service.configure_sources(remote_access=True)
app.include_router(build_remote_management_router(_management_service))


class _RestartSafeMCPMount:
    """Stable ASGI mount whose MCP transport is recreated for each host lifespan.

    MCP's StreamableHTTPSessionManager is deliberately single-use. A production
    process normally has one lifespan, but application hosts and tests may start
    and stop the same FastAPI app more than once. Rebuilding the protocol transport
    per lifespan preserves that SDK invariant without making the CEPIO host
    single-start-only.
    """

    def __init__(self) -> None:
        self.current_app: ASGIApp | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.current_app is None:
            response = JSONResponse(
                status_code=503,
                content={
                    "detail": {
                        "code": "mcp_not_ready",
                        "message": "CEPIO MCP transport is not running",
                    }
                },
            )
            await response(scope, receive, send)
            return
        await self.current_app(scope, receive, send)


_mcp_mount = _RestartSafeMCPMount()
_previous_lifespan = app.router.lifespan_context
_configuration_lock = Lock()
_host_started = False
_passport_boundary: PassportQualificationBoundary | None = None
_passport_max_request_bytes = 16_384


def configure_host_passports(
    boundary: PassportQualificationBoundary,
    *,
    max_request_bytes: int = 16_384,
) -> None:
    """Select one trusted Passport boundary on the existing singleton before use.

    This is composition, not an app/runtime clone or an authorization provider.
    Default hosting remains unchanged. No environment flag or request can select
    a boundary; reconfiguration is rejected after selection or first startup.
    """
    global _passport_boundary, _passport_max_request_bytes
    with _configuration_lock:
        if _host_started or app.middleware_stack is not None:
            raise RuntimeError("Passport configuration must precede host startup")
        if _passport_boundary is not None:
            raise RuntimeError("Passport qualification already configured")
        router = build_passport_router(boundary, max_request_bytes=max_request_bytes)
        # The existing root mount must remain last. Include the router using
        # FastAPI's normal dependency/route construction, then place its routes
        # before that mount without copying any runtime-bound public handlers.
        mount_index = next(
            i
            for i, route in enumerate(app.router.routes)
            if getattr(route, "app", None) is _mcp_mount
        )
        previous_count = len(app.router.routes)
        app.include_router(router, include_in_schema=False)
        added = app.router.routes[previous_count:]
        del app.router.routes[previous_count:]
        app.router.routes[mount_index:mount_index] = added
        # The public OpenAPI function still filters to /api/v1. Clear any
        # precomputed schema without broadening that stable public contract.
        app.openapi_schema = None
        _passport_boundary = boundary
        _passport_max_request_bytes = max_request_bytes


@asynccontextmanager
async def _hosted_lifespan(host_app: FastAPI) -> AsyncIterator[None]:
    # Mounted Starlette sub-app lifespans are not started by the parent. Build a
    # fresh MCP server for every parent lifespan because the official MCP session
    # manager is intentionally single-use and cannot be restarted after shutdown.
    global _host_started
    with _configuration_lock:
        _host_started = True
        boundary = _passport_boundary
        max_request_bytes = _passport_max_request_bytes
    if boundary is None:
        mcp_server, mcp_http_app = build_hosted_mcp(legacy.runtime)
    else:
        mcp_server, mcp_http_app = build_hosted_mcp_with_passports(
            legacy.runtime,
            boundary,
            max_request_bytes=max_request_bytes,
        )
    _mcp_mount.current_app = mcp_http_app
    try:
        async with _previous_lifespan(host_app):
            async with mcp_server.session_manager.run():
                yield
    finally:
        _mcp_mount.current_app = None


app.router.lifespan_context = _hosted_lifespan

# Mount at the root *after* all explicit REST and management routes. The MCP child
# app owns `/mcp`, while existing FastAPI routes continue to win by route order.
app.mount("/", _mcp_mount, name="cepio-mcp")
