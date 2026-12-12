"""Exercise the canonical HTTP tool boundary with synthetic signed identities and a read-only broker."""

from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from cepio.integrations.microsoft import rig_certificate_mcp as binding

TENANT = "9b977738-b13e-439a-8563-a11994e7f58c"
CLIENT = "63b6139a-7c0f-4436-82b0-b9859cf3a4bd"
READER = "97facc12-7b11-4155-9137-afc8d9f55ef2"
OTHER = "676b3993-fc08-404b-b06c-90edd4e1c727"
SECRET = "synthetic-key-for-the-rig-broker-in-tests"
ARGS = {"app_url": "https://operator.example", "rig": "Test Rig"}
READ = "cepio_get_rig_certificate_horizon"


def configure(monkeypatch, origin):
    for k, v in {
        "CEPIO_ENVIRONMENT": "test",
        "CEPIO_AUTH_MODE": "entra",
        "CEPIO_ENTRA_TENANT_ID": TENANT,
        "CEPIO_ENTRA_AUDIENCE": "test-api",
        "CEPIO_RIG_LOOKUP_ENABLED": "true",
        "CEPIO_RIG_LOOKUP_CLIENT_ID": CLIENT,
        "CEPIO_MCP_READ_ONLY_CLIENT_IDS": CLIENT,
        "CEPIO_RIG_LOOKUP_SCOPE": "rig.read",
        "CEPIO_RIG_LOOKUP_SIGNING_KEY": SECRET,
        "CEPIO_RIG_LOOKUP_BASE_URL": origin,
    }.items():
        monkeypatch.setenv(k, v)


@pytest.fixture
def broker():
    case = "rig-certificate-horizon:" + OTHER
    result = {
        "schema": "cepio.rig-certificate-lookup/0.1",
        "due_count": 1,
        "overdue_count": 0,
        "qualification": "SYNTHETIC_DEVELOPMENT_ONLY",
        "rig_id": "TEST",
        "as_of": "2026-05-01",
        "source_read_at": "2026-05-01T09:00:00+00:00",
        "window_days": 30,
        "case_id": case,
        "assessment_id": CLIENT,
        "revision": 2,
        "studio_url": f"https://studio.example/cases?case={case}&assessment={CLIENT}",
        "snapshot_sha256": "a" * 64,
        "overdue": [],
        "due": [
            {
                "record_id": "C51",
                "certificate_type": "Survey",
                "authority_role": "Class",
                "expires_on": "2026-05-29",
                "days_to_expiry": 28,
            }
        ],
    }
    state = {"response": json.dumps(result).encode(), "grant": True, "reads": []}

    class Reader(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            argument = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            token = self.headers["Authorization"].removeprefix("Bearer ")
            claims = jwt.decode(
                token,
                SECRET,
                algorithms=["HS256"],
                audience="cepio-labs-rig-lookup",
                issuer="cepio-industry-iq-core",
            )
            assert claims["roles"] == ["cepio_labs_reader"] and claims["azp"] == "copilot"
            assert claims["exp"] - claims["iat"] == 60 and claims["tid"] == TENANT
            state["reads"].append((self.path, argument, claims["oid"], claims["jti"]))
            allowed = claims["oid"] == READER and state["grant"]
            self.send_response(200 if allowed else 404)
            self.end_headers()
            self.wfile.write(state["response"] if allowed else b"PRIVATE DENIAL DETAIL")

    with ThreadingHTTPServer(("127.0.0.1", 0), Reader) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield "http://127.0.0.1:" + str(server.server_port), state, result
        finally:
            server.shutdown()
            worker.join()


def test_canonical_mcp_delegates_verified_principal_and_rechecks_grant(monkeypatch, broker):
    origin, state, result = broker
    configure(monkeypatch, origin)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        jwt.PyJWKClient,
        "get_signing_key_from_jwt",
        lambda self, token: SimpleNamespace(key=key.public_key()),
    )

    def headers(**overrides):
        now = int(time.time())
        claims = {
            "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
            "aud": "test-api",
            "iat": now,
            "exp": now + 120,
            "tid": TENANT,
            "azp": CLIENT,
            "oid": READER,
            "roles": ["cepio_labs_reader"],
            "scp": "user.read rig.read",
        }
        claims.update(overrides)
        return {
            "Authorization": "Bearer " + jwt.encode(claims, key, algorithm="RS256"),
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }

    from cepio.host_api import app

    with TestClient(app) as client:

        def rpc(method, params, **claims):
            resp = client.post(
                "/mcp",
                headers=headers(**claims),
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )
            resp.raise_for_status()
            return resp.json()["result"]

        def call(**claims):
            return rpc("tools/call", {"name": READ, "arguments": ARGS}, **claims)

        tool = next(t for t in rpc("tools/list", {})["tools"] if t["name"] == READ)
        assert set(tool["inputSchema"]["properties"]) == {"app_url", "rig"}
        assert tool["annotations"]["readOnlyHint"] is True
        ok = call()
        assert not ok["isError"] and json.loads(ok["content"][0]["text"]) == result
        assert ok["structuredContent"] == result
        assert state["reads"][0][:3] == ("/labs/v1/rig-certificate-proof/lookup", ARGS, READER)
        # No extra authorization is implied by being a Copilot user.
        for bad in (
            {"scp": "unrelated"},
            {"azp": OTHER},
            {"idtyp": "app"},
            {"roles": ["cepio_admin"]},
            {"oid": None, "sub": READER},
            {"oid": "invalid"},
        ):
            assert call(**bad)["isError"]
        assert len(state["reads"]) == 1
        assert rpc(
            "tools/call",
            {"name": "cepio_call_function", "arguments": {"function_name": "x", "arguments": {}}},
        )["isError"]
        for args in ({"oid": OTHER}, {}):
            if not args:
                state["grant"] = False
            denied = call(**args)
            assert denied["isError"] and "PRIVATE DENIAL DETAIL" not in str(denied)
            assert "studio.example" not in str(denied)
        assert [r[2] for r in state["reads"]] == [READER, OTHER, READER]
        assert len({r[3] for r in state["reads"]}) == 3
        state["grant"] = True
        for content in (
            b'{"schema":"wrong"}',
            b"{",
            json.dumps({**result, "studio_url": "https://studio.example/cases"}).encode(),
            b"x" * (1_048_576 + 1),
        ):
            state["response"] = content
            assert call()["isError"]


def test_invalid_host_binding_fails_at_startup(monkeypatch):
    configure(monkeypatch, "https://registered.example/")
    assert (
        binding._relay_url("https://registered.example/")
        == "https://registered.example/labs/v1/rig-certificate-proof/lookup"
    )
    for url in ("http://untrusted.example", "https://a.example/my/path", "https://x@y.example"):
        with pytest.raises(ValueError, match="fixed HTTPS"):
            binding._relay_url(url)
    monkeypatch.setenv("CEPIO_ENVIRONMENT", "production")
    with pytest.raises(ValueError):
        binding._relay_url("http://127.0.0.1:7777")
    monkeypatch.delenv("CEPIO_MCP_READ_ONLY_CLIENT_IDS")
    with pytest.raises(ValueError, match="pinned"):
        binding.register_rig_certificate_lookup(None, None)
