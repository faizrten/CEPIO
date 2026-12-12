"""Signed local REST/MCP conformance over actual captured SQLite Decisions.

This is reference-host qualification with a synthetic issuer. Only JWKS key
discovery is substituted; signature/issuer/audience/time/tenant validation uses
the existing CEPIO authentication implementation. It is not live Entra proof.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import asyncio
import json

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from cepio.auth import get_actor_context
from cepio.passport_qualification import PassportQualificationBoundary
from cepio.passport_transport import _BoundedBody, build_passport_qualification_app
from passport_runtime_support import World


REST_PATH = "/qualification/passports/read"
TOOL_NAME = "cepio_read_passports"
CAPABILITY_ID = "cepio.capability.maintenance.reference"


@pytest.fixture
def protocols(tmp_path, monkeypatch):
    world = World(tmp_path)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key()
    for key, value in {
        "CEPIO_ENVIRONMENT": "production",
        "CEPIO_AUTH_MODE": "entra",
        "CEPIO_ENTRA_TENANT_ID": "tenant-a",
        "CEPIO_ENTRA_AUDIENCE": "api://passport-reference-host",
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
            "roles": ["passport_reader"],
            "scp": "passport.read",
            "aud": "api://passport-reference-host",
            "iss": "https://issuer.test/tenant-a/v2.0",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        }
        claims.update(updates)
        return jwt.encode(claims, private, algorithm="RS256")

    boundary = world.boundary()
    app = build_passport_qualification_app(boundary)
    with TestClient(app) as client:
        yield SimpleNamespace(
            world=world,
            token=token,
            client=client,
            boundary=boundary,
            app=app,
        )


def headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-03-26",
    }


def rest(p, payload=None, *, token=None):
    return p.client.post(
        REST_PATH,
        headers=headers(token if token is not None else p.token()),
        json={"decision_id": p.world.decision_id} if payload is None else payload,
    )


def rpc(p, method, params, *, token=None):
    return p.client.post(
        "/mcp",
        headers=headers(token if token is not None else p.token()),
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )


def call(p, payload=None, *, token=None):
    return rpc(
        p,
        "tools/call",
        {
            "name": TOOL_NAME,
            "arguments": {"decision_id": p.world.decision_id} if payload is None else payload,
        },
        token=token,
    )


def mcp_projection(response):
    assert response.status_code == 200
    result = response.json()["result"]
    assert not result.get("isError", False), result
    assert isinstance(result.get("structuredContent"), dict), result
    return result["structuredContent"]


def assert_withheld(p):
    response = rest(p)
    assert response.status_code == 503
    assert "passport_unavailable" in response.text
    tool = call(p)
    assert tool.status_code == 200
    assert tool.json()["result"].get("isError") is True
    for text in (response.text, tool.text):
        assert "K-201" not in text
        assert "RISK-101" not in text
        assert "assessment-store" not in text
        assert "currentRiskScore" not in text
        assert p.world.decision_id not in text


def test_signed_rest_mcp_parity_on_three_captured_artifacts(protocols):
    p = protocols
    before = p.world.snapshot_counts()
    response = rest(p)
    assert response.status_code == 200, response.text
    view = response.json()
    assert mcp_projection(call(p)) == view
    assert view["scope"] == "REFERENCE_HOST_ONLY"
    assert view["entity_passport"]["subject"]["id"] == "K-201"
    assert view["entity_passport"]["subject"]["type"] == "Compressor"
    assert view["capability_passport"]["capability"] == CAPABILITY_ID
    assert view["decision_record"]["origin"]["id"] == p.world.decision_id
    assert view["decision_record"]["origin"]["subject"]["id"] == "WO-101"
    assert view["decision_record"]["origin"]["created_by"] == "alice"
    assert view["execution_authority"] == "NONE"
    assert view["capability_passport"]["execution_authority"] == "NONE"
    assert view["capability_passport"]["method_version_verification"] == "NOT_ASSESSED"
    assert view["capability_passport"]["runtime_applicability"] == "NOT_ASSESSED"
    assert p.world.snapshot_counts() == before


def test_mcp_initialize_discovery_exposes_only_read_only_decision_lookup(protocols):
    p = protocols
    initialized = rpc(
        p,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "passport-local-qualification", "version": "0.1"},
        },
    )
    assert initialized.status_code == 200
    assert initialized.json()["result"]["protocolVersion"]
    listed = rpc(p, "tools/list", {})
    assert listed.status_code == 200
    tools = listed.json()["result"]["tools"]
    assert [tool["name"] for tool in tools] == [TOOL_NAME]
    schema = tools[0]["inputSchema"]
    assert set(schema["properties"]) == {"decision_id"}
    assert schema["required"] == ["decision_id"]
    assert not {"actor_id", "tenant_id", "roles", "qualified", "authority"}.intersection(
        schema["properties"]
    )
    assert tools[0]["annotations"]["readOnlyHint"] is True
    assert tools[0]["annotations"]["destructiveHint"] is False


@pytest.mark.parametrize(
    "updates",
    [
        {"aud": "api://another-service"},
        {"iss": "https://other-issuer.test"},
        {"tid": "tenant-b"},
        {"exp": datetime(2000, 1, 1, tzinfo=timezone.utc)},
        {"nbf": datetime.now(timezone.utc) + timedelta(days=1)},
    ],
)
def test_invalid_signed_bearer_claims_rejected_by_both_protocols(protocols, updates):
    bearer = protocols.token(**updates)
    assert rest(protocols, token=bearer).status_code == 401
    assert call(protocols, token=bearer).status_code == 401


def test_missing_token_and_forged_development_headers_cannot_select_principal(protocols):
    p = protocols
    spoof = {"X-CEPIO-Dev-Actor": "alice", "X-CEPIO-Dev-Roles": "passport_reader"}
    assert (
        p.client.post(
            REST_PATH,
            headers=spoof,
            json={"decision_id": p.world.decision_id},
        ).status_code
        == 401
    )
    assert p.client.post("/mcp", headers=spoof, json={}).status_code == 401
    assert rest(p, token="").status_code == 401
    assert call(p, token="").status_code == 401


def test_wrong_signing_key_and_unsigned_token_rejected(protocols):
    p = protocols
    claims = jwt.decode(p.token(), options={"verify_signature": False})
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for bearer in (
        jwt.encode(claims, other, algorithm="RS256"),
        jwt.encode(claims, key=None, algorithm="none"),
    ):
        assert rest(p, token=bearer).status_code == 401
        assert call(p, token=bearer).status_code == 401


def test_roleless_principal_cannot_read_but_verified_group_mapping_can(protocols, monkeypatch):
    p = protocols
    bearer = p.token(roles=[])
    assert rest(p, token=bearer).status_code in {403, 503}
    assert call(p, token=bearer).status_code == 403
    monkeypatch.setenv(
        "CEPIO_GROUP_ROLE_MAP",
        json.dumps({"passport-readers": ["passport_reader"]}),
    )
    grouped = p.token(roles=[], groups=["passport-readers"])
    assert rest(p, token=grouped).status_code == 200
    assert mcp_projection(call(p, token=grouped))["execution_authority"] == "NONE"


@pytest.mark.parametrize(
    "extra",
    [
        {"actor_id": "alice"},
        {"tenant_id": "tenant-b"},
        {"roles": ["administrator"]},
        {"qualified": True},
        {"source_ids": ["private-source-forgery"]},
        {"known_at": "2026-12-03T00:00:00Z"},
        {"execution_authority": "APPROVED"},
    ],
)
def test_client_cannot_supply_identity_qualification_or_cutoff(protocols, extra):
    p = protocols
    payload = {"decision_id": p.world.decision_id, **extra}
    denied = rest(p, payload)
    assert denied.status_code in {400, 422, 503}
    tool = call(p, payload)
    assert tool.status_code == 200
    assert tool.json()["result"]["isError"] is True
    assert "private-source-forgery" not in denied.text + tool.text
    assert p.world.decision_id not in denied.text + tool.text


@pytest.mark.parametrize("identity", [None, 7, "", " ", "private-id-" * 1000])
def test_malformed_or_oversized_decision_identity_has_no_projection(protocols, identity):
    p = protocols
    denied = rest(p, {"decision_id": identity})
    assert denied.status_code in {400, 413, 422, 503}
    tool = call(p, {"decision_id": identity})
    if tool.status_code == 200:
        assert tool.json()["result"]["isError"] is True
    else:
        assert tool.status_code in {400, 413, 422}
    assert "private-id-" not in denied.text + tool.text


@pytest.mark.parametrize(
    "kind,identity",
    [
        ("actor", "alice"),
        ("source", "assessment-store"),
        ("object", "K-201"),
        ("property", "RISK-101.currentRiskScore"),
        ("capability", CAPABILITY_ID),
        ("decision", None),
    ],
)
def test_current_revocation_withholds_entire_historical_bundle(protocols, kind, identity):
    p = protocols
    assert rest(p).status_code == 200
    p.world.revoke("tenant-a", kind, identity or p.world.decision_id)
    assert_withheld(p)


def test_correction_retains_exact_original_source_and_decision(protocols):
    p = protocols
    original = rest(p)
    assert original.status_code == 200, original.text
    expected = original.json()
    sources = [
        evidence
        for evidence in expected["decision_record"]["evidence"]
        if evidence["reference"]["source_system"] == "assessment-store"
    ]
    assert sources
    assert all(item["reference"]["record_version"] == "1" for item in sources)
    assert all(item["evidence"]["score"] == 0.38 for item in sources)
    p.world.correct("tenant-a")
    assert rest(p).json() == expected
    assert mcp_projection(call(p)) == expected


def test_same_version_substitution_is_rejected_over_both_protocols(protocols):
    p = protocols
    assert rest(p).status_code == 200
    p.world.substitute_source("tenant-a")
    assert_withheld(p)


def test_missing_and_forbidden_decisions_have_same_non_disclosing_error(protocols):
    p = protocols
    missing_id = "private-missing-id-never-disclose"
    missing_rest = rest(p, {"decision_id": missing_id})
    missing_mcp = call(p, {"decision_id": missing_id})
    intruder = p.token(oid="intruder", sub="intruder")
    denied_rest = rest(p, token=intruder)
    denied_mcp = call(p, token=intruder)
    assert missing_rest.status_code == denied_rest.status_code == 503
    assert missing_rest.json() == denied_rest.json()
    assert missing_mcp.json()["result"] == denied_mcp.json()["result"]
    assert missing_mcp.json()["result"]["isError"] is True
    for response in (missing_rest, missing_mcp, denied_rest, denied_mcp):
        assert missing_id not in response.text
        assert p.world.decision_id not in response.text
        assert "assessment-store" not in response.text


def test_concurrent_authenticated_requests_do_not_share_actor_context(protocols):
    p = protocols
    expected = rest(p).json()
    before = p.world.snapshot_counts()

    def read(index):
        permitted = index % 2 == 0
        actor = "alice-2" if permitted else "intruder"
        bearer = p.token(oid=actor, sub=actor)
        if index % 4 < 2:
            response = rest(p, token=bearer)
            if permitted:
                assert response.status_code == 200, response.text
                assert response.json() == expected
            else:
                assert response.status_code == 503
        else:
            response = call(p, token=bearer)
            if permitted:
                assert mcp_projection(response) == expected
            else:
                assert response.json()["result"]["isError"] is True
        return permitted

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(read, range(12))).count(True) == 6
    assert p.world.snapshot_counts() == before


def test_read_only_surface_has_no_action_or_decision_creation_operation(protocols):
    p = protocols
    before = p.world.snapshot_counts()
    for name in ("cepio_execute_action", "cepio_propose_decision", "cepio_write_passport"):
        response = rpc(p, "tools/call", {"name": name, "arguments": {}})
        assert response.status_code == 200
        assert response.json()["result"]["isError"] is True
    for path in ("/qualification/actions", "/qualification/decisions", "/decisions"):
        response = p.client.post(path, headers=headers(p.token()), json={})
        assert response.status_code == 404
    assert p.world.snapshot_counts() == before


def test_same_version_capability_maturity_change_cannot_relabel_original_decision(protocols):
    p = protocols
    assert rest(p).status_code == 200
    path = p.world.path / "tenant-a" / "registry.json"
    registry = json.loads(path.read_text())
    record = registry["capabilities"][0]
    original_version = record["version"]
    record["maturity"] = "QUALIFIED"
    path.write_text(json.dumps(registry))
    assert json.loads(path.read_text())["capabilities"][0]["version"] == original_version
    assert_withheld(p)


@pytest.mark.parametrize("transport", ["rest", "mcp"])
@pytest.mark.parametrize("stage", ["entity", "capability"])
def test_access_revoked_during_assembly_prevents_release(protocols, transport, stage):
    p = protocols
    observed = []

    def revoke_after_projection(current_stage, _session):
        if current_stage == stage and not observed:
            observed.append(current_stage)
            p.world.revoke("tenant-a", "source", "assessment-store")

    p.world.hook = revoke_after_projection
    response = rest(p) if transport == "rest" else call(p)
    assert observed == [stage]
    if transport == "rest":
        assert response.status_code == 503
    else:
        assert response.status_code == 200
        assert response.json()["result"]["isError"] is True
    assert "assessment-store" not in response.text
    assert "K-201" not in response.text
    assert "entity_passport" not in response.text
    assert "decision_record" not in response.text


@pytest.mark.parametrize("path", [REST_PATH, "/mcp"])
def test_streamed_request_body_budget_rejects_before_projection(protocols, path):
    p = protocols
    before = p.world.snapshot_counts()
    chunks = (b'{"private-input":"', b"private-input-marker" * 1200, b'"}')
    response = p.client.post(path, headers=headers(p.token()), content=iter(chunks))
    assert response.status_code == 413
    assert "passport_unavailable" in response.text
    assert "private-input-marker" not in response.text
    assert p.world.snapshot_counts() == before


@pytest.mark.parametrize(
    "prefix",
    [
        [],
        [
            {"type": "http.request", "body": b'{"decision_id":', "more_body": True},
        ],
    ],
)
def test_disconnected_incomplete_request_never_reaches_reader(prefix):
    sent = []
    messages = iter([*prefix, {"type": "http.disconnect"}])

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    async def downstream(_scope, _receive, _send):
        pytest.fail("Disconnected incomplete request reached the application")

    asyncio.run(_BoundedBody(downstream, 1024)({"type": "http"}, receive, send))
    assert sent == []


def test_bounded_stream_preserves_complete_body_then_disconnect():
    seen = []
    messages = iter(
        [
            {"type": "http.request", "body": b'{"decision_', "more_body": True},
            {"type": "http.request", "body": b'id":"existing"}', "more_body": False},
            {"type": "http.disconnect"},
        ]
    )

    async def receive():
        return next(messages)

    async def send(_message):
        pytest.fail("The body adapter must not synthesize a response for a valid stream")

    async def downstream(_scope, bounded_receive, _send):
        seen.append(await bounded_receive())
        seen.append(await bounded_receive())

    asyncio.run(_BoundedBody(downstream, 1024)({"type": "http"}, receive, send))
    assert seen == [
        {"type": "http.request", "body": b'{"decision_id":"existing"}', "more_body": False},
        {"type": "http.disconnect"},
    ]


def test_mcp_fails_closed_without_started_host_lifespan():
    def forbidden_session(*_args):
        pytest.fail("An unavailable MCP lifespan opened a Passport session")

    app = build_passport_qualification_app(PassportQualificationBoundary(forbidden_session))
    # Deliberately omit TestClient's context manager: ASGI lifespan has not run.
    client = TestClient(app)
    try:
        response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    finally:
        client.close()
    assert response.status_code == 503
    assert response.json() == {
        "detail": {"code": "passport_unavailable", "message": "Passport unavailable"},
    }


def test_factory_rejects_unbounded_or_non_boundary_host_configuration():
    with pytest.raises(TypeError, match="boundary required"):
        build_passport_qualification_app(object())
    boundary = PassportQualificationBoundary(lambda *_args: None)
    for value in (0, -1, True, 1.5, "4096"):
        with pytest.raises(ValueError, match="Positive request bound required"):
            build_passport_qualification_app(boundary, max_request_bytes=value)


def test_unexpected_host_auth_failure_is_normalized_before_disclosure(protocols):
    p = protocols
    before = p.world.snapshot_counts()
    app = build_passport_qualification_app(p.boundary)

    def unavailable_identity():
        raise RuntimeError("private-identity-store: credential-material-never-disclose")

    app.dependency_overrides[get_actor_context] = unavailable_identity
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(
            REST_PATH,
            headers=headers(p.token()),
            json={"decision_id": p.world.decision_id},
        )
    assert response.status_code == 503
    assert response.json() == {
        "detail": {"code": "passport_unavailable", "message": "Passport unavailable"},
    }
    assert "private-identity-store" not in response.text
    assert "credential-material" not in response.text
    assert p.world.snapshot_counts() == before


def test_rest_query_parameters_cannot_supply_host_scope(protocols):
    p = protocols
    before = p.world.snapshot_counts()
    response = p.client.post(
        REST_PATH + "?actor_id=private-forged-actor&tenant_id=private-forged-tenant",
        headers=headers(p.token()),
        json={"decision_id": p.world.decision_id},
    )
    assert response.status_code == 422
    assert "passport_unavailable" in response.text
    assert "private-forged" not in response.text
    assert p.world.snapshot_counts() == before
