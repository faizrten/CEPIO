"""Opt-in composition on the actual Core host, with isolated module lifetimes.

The existing host is intentionally a singleton. Each test imports fresh host,
public API and legacy API modules, then restores every original module/package
binding. No production factory claims to clone those runtime-bound handlers.
Identity and persistence remain the synthetic signed/reference World fixtures.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import asyncio
import importlib
import json
import sys
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
import pytest

import cepio
from cepio.auth import get_actor_context
from cepio.model import OntologyObject
from cepio.integrations.microsoft.foundry_gateway import ActorContext, ContextVarActorProvider
from cepio.passport_qualification import PassportQualificationBoundary
from cepio.passport_transport import register_passport_mcp_tool
from cepio.passport_transport import build_passport_qualification_app
from passport_runtime_support import World


REST = "/qualification/passports/read"
TOOL = "cepio_read_passports"
ERROR = {"detail": {"code": "passport_unavailable", "message": "Passport unavailable"}}
GENERIC_TOOLS = {
    "cepio_get_object",
    "cepio_query_objects",
    "cepio_get_state_at",
    "cepio_explain_property",
    "cepio_call_function",
    "cepio_evaluate_skill",
    "cepio_recommend_action",
    "cepio_execute_action",
}


@pytest.fixture
def host(tmp_path, monkeypatch):
    world = World(tmp_path)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key()
    for key, value in {
        "CEPIO_ENVIRONMENT": "production",
        "CEPIO_AUTH_MODE": "entra",
        "CEPIO_DB_URL": "memory://",
        "CEPIO_ENTRA_TENANT_ID": "tenant-a",
        "CEPIO_ENTRA_AUDIENCE": "api://passport-host",
        "CEPIO_ENTRA_ISSUER": "https://issuer.test/tenant-a/v2.0",
        "CEPIO_ENTRA_JWKS_URI": "https://issuer.test/keys",
        "CEPIO_GROUP_ROLE_MAP": "{}",
        "CEPIO_MCP_ALLOWED_HOSTS": "testserver",
        "CEPIO_MCP_ALLOWED_ORIGINS": "https://studio.test",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(
        jwt.PyJWKClient,
        "get_signing_key_from_jwt",
        lambda self, token: SimpleNamespace(key=public),
    )

    def token(**updates):
        now = datetime.now(timezone.utc)
        claims = {
            "oid": "alice",
            "sub": "alice",
            "tid": "tenant-a",
            "roles": ["passport_reader", "maintenance_engineer"],
            "scp": "passport.read",
            "aud": "api://passport-host",
            "iss": "https://issuer.test/tenant-a/v2.0",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        }
        claims.update(updates)
        return jwt.encode(claims, private, algorithm="RS256")

    absent = object()
    names = ("api", "public_api", "host_api")
    modules = {name: sys.modules.get("cepio." + name, absent) for name in names}
    attributes = {name: getattr(cepio, name, absent) for name in names}
    for name in names:
        sys.modules.pop("cepio." + name, None)
        if hasattr(cepio, name):
            delattr(cepio, name)
    try:
        module = importlib.import_module("cepio.host_api")
        module.legacy.runtime.upsert_object(
            OntologyObject(id="HOST-PUMP", type="Pump", name="Host pump")
        )
        p = SimpleNamespace(world=world, token=token, module=module, app=module.app)

        @contextmanager
        def running():
            with TestClient(p.app, raise_server_exceptions=False) as client:
                p.client = client
                yield client

        p.running = running
        yield p
    finally:
        for name in names:
            if modules[name] is absent:
                sys.modules.pop("cepio." + name, None)
            else:
                sys.modules["cepio." + name] = modules[name]
            if attributes[name] is absent:
                if hasattr(cepio, name):
                    delattr(cepio, name)
            else:
                setattr(cepio, name, attributes[name])


def headers(p, token=None):
    return {
        "Authorization": "Bearer " + (token if token is not None else p.token()),
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-03-26",
    }


def rest(p, payload=None, *, token=None):
    return p.client.post(
        REST,
        headers=headers(p, token),
        json={"decision_id": p.world.decision_id} if payload is None else payload,
    )


def rpc(p, method, params, *, token=None):
    return p.client.post(
        "/mcp",
        headers=headers(p, token),
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )


def call(p, *, token=None, **extra):
    return rpc(
        p,
        "tools/call",
        {
            "name": TOOL,
            "arguments": {"decision_id": p.world.decision_id},
            **extra,
        },
        token=token,
    )


def projection(response):
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result.get("isError", False), result
    return result["structuredContent"]


def withheld(p, *, token=None):
    response = rest(p, token=token)
    assert response.status_code == 503
    assert response.json() == ERROR
    tool = call(p, token=token)
    assert tool.status_code == 200
    assert tool.json()["result"]["isError"] is True
    assert tool.json()["result"]["content"] == [
        {"type": "text", "text": "passport_unavailable"},
    ]
    assert "entity_passport" not in response.text + tool.text
    assert p.world.decision_id not in response.text + tool.text


def test_default_host_has_no_passport_route_or_tool(host):
    p = host
    assert all(getattr(r, "path", None) != REST for r in p.app.routes)
    with p.running():
        assert p.client.get("/api/v1/health").status_code == 200
        tools = rpc(p, "tools/list", {}).json()["result"]["tools"]
        assert {t["name"] for t in tools} == GENERIC_TOOLS
        assert REST not in p.client.get("/openapi.json").json()["paths"]


def test_opt_in_existing_host_rest_mcp_and_generic_tools_share_lifespan(host):
    p = host
    previous_schema = p.app.openapi()
    p.module.configure_host_passports(p.world.boundary())
    assert p.app.openapi() == previous_schema
    before = p.world.snapshot_counts()
    with p.running():
        response = rest(p)
        assert response.status_code == 200, response.text
        assert projection(call(p)) == response.json()
        assert response.json()["scope"] == "REFERENCE_HOST_ONLY"
        assert response.json()["execution_authority"] == "NONE"
        tools = rpc(p, "tools/list", {}).json()["result"]["tools"]
        assert {t["name"] for t in tools} == GENERIC_TOOLS | {TOOL}
        passport = next(t for t in tools if t["name"] == TOOL)
        assert passport["annotations"]["readOnlyHint"] is True
        assert set(passport["inputSchema"]["properties"]) == {"decision_id"}
        generic = rpc(
            p,
            "tools/call",
            {
                "name": "cepio_get_object",
                "arguments": {"object_id": "HOST-PUMP"},
            },
        )
        assert projection(generic)["id"] == "HOST-PUMP"
        assert REST not in p.client.get("/openapi.json").json()["paths"]
        assert p.client.get("/api/v1/health").status_code == 200
    assert p.world.snapshot_counts() == before


def test_host_selection_is_one_time_and_sealed_after_first_lifespan(host):
    p = host
    p.module.configure_host_passports(p.world.boundary())
    with pytest.raises(RuntimeError, match="already configured"):
        p.module.configure_host_passports(p.world.boundary())
    for _ in range(2):
        with p.running():
            assert rest(p).status_code == 200
            assert projection(call(p))["execution_authority"] == "NONE"
            with pytest.raises(RuntimeError, match="startup"):
                p.module.configure_host_passports(p.world.boundary())
    with pytest.raises(RuntimeError, match="startup"):
        p.module.configure_host_passports(p.world.boundary())


def test_default_host_cannot_enable_passports_after_startup(host):
    p = host
    with p.running():
        with pytest.raises(RuntimeError, match="startup"):
            p.module.configure_host_passports(p.world.boundary())
    assert all(getattr(r, "path", None) != REST for r in p.app.routes)


def test_configuration_cannot_change_an_already_served_host(host):
    p = host
    # Deliberately do not run ASGI lifespan: even improper pre-start serving
    # seals selection once the application's middleware stack has been built.
    client = TestClient(p.app)
    try:
        assert client.get("/api/v1/health").status_code == 200
    finally:
        client.close()
    assert p.module._host_started is False
    with pytest.raises(RuntimeError, match="startup"):
        p.module.configure_host_passports(p.world.boundary())


def test_invalid_configuration_adds_no_route_and_consumes_no_selection(host):
    p = host
    with pytest.raises(TypeError):
        p.module.configure_host_passports(object())
    for value in (0, -1, True, "4096"):
        with pytest.raises(ValueError):
            p.module.configure_host_passports(p.world.boundary(), max_request_bytes=value)
    assert all(getattr(r, "path", None) != REST for r in p.app.routes)
    p.module.configure_host_passports(p.world.boundary())
    with p.running():
        assert rest(p).status_code == 200


@pytest.mark.parametrize(
    "kind,identity",
    [
        ("actor", "alice"),
        ("source", "assessment-store"),
        ("property", "RISK-101.currentRiskScore"),
        ("decision", None),
    ],
)
def test_current_revocation_denies_both_existing_host_transports(host, kind, identity):
    p = host
    p.module.configure_host_passports(p.world.boundary())
    with p.running():
        assert rest(p).status_code == 200
        p.world.revoke("tenant-a", kind, identity or p.world.decision_id)
        withheld(p)


def test_request_bounds_and_error_redaction_are_scoped_to_passport_rest(host):
    p = host
    p.module.configure_host_passports(p.world.boundary(), max_request_bytes=512)
    with p.running():
        oversized = p.client.post(
            REST,
            headers=headers(p),
            content=iter([b'{"private":"', b"x" * 1024, b'"}']),
        )
        assert oversized.status_code == 413
        assert oversized.json() == ERROR
        for body in ({"decision_id": p.world.decision_id, "tenant_id": "private-forgery"}, {}):
            response = rest(p, body)
            assert response.status_code == 422
            assert response.json() == ERROR
        malformed = p.client.post(REST, headers=headers(p), content="{private-malformed-json")
        assert malformed.status_code == 422
        assert malformed.json() == ERROR
        query = p.client.post(
            REST + "?tenant_id=private-forgery",
            headers=headers(p),
            json={
                "decision_id": p.world.decision_id,
            },
        )
        assert query.status_code == 422
        assert query.json() == ERROR
        generic = p.client.put(
            "/api/v1/objects/HOST-PUMP",
            headers=headers(p),
            json={"private": "x" * 1024},
        )
        assert generic.status_code == 422
        assert generic.json()["code"] == "request_validation"
        assert "passport_unavailable" not in generic.text


@pytest.mark.parametrize("oversized_metadata", ["x" * 1024, "\U0001f9ea" * 100])
def test_shared_mcp_bounds_only_selected_tool_parsed_params(host, oversized_metadata):
    p = host
    p.module.configure_host_passports(p.world.boundary(), max_request_bytes=512)
    with p.running():
        denied = call(p, _meta={"private-marker": oversized_metadata})
        assert denied.status_code == 200
        assert denied.json()["result"]["isError"] is True
        assert "private-marker" not in denied.text
        generic = rpc(
            p,
            "tools/call",
            {
                "name": "cepio_get_object",
                "arguments": {"object_id": "HOST-PUMP"},
                "_meta": {"large-generic-metadata": "x" * 1024},
            },
        )
        assert projection(generic)["id"] == "HOST-PUMP"
        # Tool selection happens after SDK JSON parsing. Whitespace is not part
        # of the bounded canonical params; no new raw-body cap is claimed here.
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": TOOL,
                    "arguments": {"decision_id": p.world.decision_id},
                },
            }
        )
        padded = p.client.post("/mcp", headers=headers(p), content=" " * 1024 + body)
        assert projection(padded)["execution_authority"] == "NONE"
        generic_error = rpc(
            p,
            "tools/call",
            {
                "name": "cepio_get_object",
                "arguments": {},
            },
        )
        assert generic_error.json()["result"]["isError"] is True
        assert "passport_unavailable" not in generic_error.text


def test_passport_authentication_keeps_existing_entra_boundary(host):
    p = host
    p.module.configure_host_passports(p.world.boundary())
    with p.running():
        for path in (REST, "/mcp"):
            response = p.client.post(
                path,
                json={},
                headers={
                    "X-CEPIO-Dev-Actor": "alice",
                    "X-CEPIO-Dev-Roles": "passport_reader",
                },
            )
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"
        foreign = p.token(tid="tenant-b")
        assert rest(p, token=foreign).status_code == 401
        assert call(p, token=foreign).status_code == 401
        withheld(p, token=p.token(oid="intruder", sub="intruder"))


def test_concurrent_host_requests_do_not_share_principals(host):
    p = host
    p.module.configure_host_passports(p.world.boundary())
    with p.running():
        expected = rest(p).json()

        def request(index):
            permitted = index % 2 == 0
            actor = "alice-2" if permitted else "intruder"
            token = p.token(oid=actor, sub=actor)
            if index % 4 < 2:
                response = rest(p, token=token)
                assert response.status_code == (200 if permitted else 503)
                if permitted:
                    assert response.json() == expected
            else:
                response = call(p, token=token)
                if permitted:
                    assert projection(response) == expected
                else:
                    assert response.json()["result"]["isError"] is True
            return permitted

        with ThreadPoolExecutor(max_workers=2) as executor:
            assert sum(executor.map(request, range(12))) == 6


def test_rest_and_mcp_share_boundary_quota(host):
    p = host
    p.module.configure_host_passports(p.world.boundary(max_requests_per_actor=1))
    with p.running():
        assert rest(p).status_code == 200
        assert call(p).json()["result"]["isError"] is True


def test_small_output_budget_withholds_complete_bundle(host):
    p = host
    p.module.configure_host_passports(p.world.boundary(max_response_bytes=128))
    with p.running():
        withheld(p)


def test_unready_host_source_fails_closed_without_generic_error_changes(host):
    p = host

    def unavailable(*_args):
        raise RuntimeError("private-database-path and credential-material")

    p.module.configure_host_passports(PassportQualificationBoundary(unavailable))
    with p.running():
        withheld(p)
        assert p.client.get("/api/v1/health").status_code == 200


def test_unexpected_rest_identity_failure_is_redacted_only_on_passport_route(host):
    p = host
    p.module.configure_host_passports(p.world.boundary())

    def unavailable():
        raise RuntimeError("private-identity-source")

    p.app.dependency_overrides[get_actor_context] = unavailable
    with p.running():
        response = rest(p)
        assert response.status_code == 503
        assert response.json() == ERROR


@pytest.mark.parametrize("preexisting", [False, True])
def test_tool_registration_rejects_collision_without_replacing_boundary(host, preexisting):
    from mcp import Client
    from mcp.server.mcpserver import MCPServer

    p = host
    server = MCPServer("Existing authenticated host")
    provider = ContextVarActorProvider()
    if preexisting:

        @server.tool(name=TOOL)
        def existing(decision_id: str) -> dict[str, str]:
            return {"fixture": "existing", "decision_id": decision_id}
    else:
        register_passport_mcp_tool(server, provider, p.world.boundary())

    def forbidden(*_args):
        pytest.fail("Rejected registration replaced the original boundary")

    with pytest.raises(ValueError, match="already registered"):
        register_passport_mcp_tool(server, provider, PassportQualificationBoundary(forbidden))

    async def read():
        with provider.bind(
            ActorContext(
                subject_id="alice",
                tenant_id="tenant-a",
                roles={"passport_reader"},
            )
        ):
            async with Client(server) as client:
                assert [tool.name for tool in (await client.list_tools()).tools] == [TOOL]
                result = await client.call_tool(TOOL, {"decision_id": p.world.decision_id})
                assert not result.is_error
                return result.structured_content

    result = asyncio.run(read())
    if preexisting:
        assert result == {"fixture": "existing", "decision_id": p.world.decision_id}
    else:
        assert result["decision_record"]["origin"]["id"] == p.world.decision_id


def test_explicit_mcp_builder_rejects_missing_host_binding(host):
    from cepio.integrations.microsoft.hosted_mcp import build_hosted_mcp_with_passports

    with pytest.raises(TypeError, match="boundary required"):
        build_hosted_mcp_with_passports(host.module.legacy.runtime, None)


def test_standalone_mcp_retains_uniform_unexpected_auth_failure(host, monkeypatch):
    from cepio.integrations.microsoft import hosted_mcp

    def unavailable(_headers):
        raise RuntimeError("private-identity-provider-details")

    monkeypatch.setattr(hosted_mcp, "actor_from_headers", unavailable)
    app = build_passport_qualification_app(host.world.boundary())
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/mcp", headers=headers(host), json={})
    assert response.status_code == 503
    assert response.json() == ERROR
