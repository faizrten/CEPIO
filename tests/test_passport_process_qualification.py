"""Actual loopback TCP/JWKS/HTTP qualification across fresh server processes.

The synthetic source archive and test issuer do not qualify a live Entra tenant
or Azure deployment. No bearer validator or production authentication is mocked.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Thread
import time

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from passport_runtime_support import World


@contextmanager
def issuer():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    jwk.update({"kid": "synthetic-reference-key", "use": "sig", "alg": "RS256"})
    payload = json.dumps({"keys": [jwk]}).encode()
    requests = []

    class Keys(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if self.path != "/keys":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Keys)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"

    def token(actor="alice", tenant="tenant-a"):
        now = datetime.now(timezone.utc)
        return jwt.encode(
            {
                "oid": actor,
                "tid": tenant,
                "roles": ["passport_reader"],
                "scp": "passport.read",
                "aud": "api://passport-process",
                "iss": url,
                "iat": now,
                "exp": now + timedelta(minutes=5),
            },
            private,
            algorithm="RS256",
            headers={"kid": "synthetic-reference-key"},
        )

    try:
        yield url, token, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@contextmanager
def live_server(root, issuer_url, log_path, *, tenant="tenant-a"):
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        port = candidate.getsockname()[1]
    env = os.environ.copy()
    env.update(
        {
            "CEPIO_PASSPORT_TEST_ROOT": str(root),
            "CEPIO_ENVIRONMENT": "production",
            "CEPIO_AUTH_MODE": "entra",
            "CEPIO_ENTRA_TENANT_ID": tenant,
            "CEPIO_ENTRA_AUDIENCE": "api://passport-process",
            "CEPIO_ENTRA_ISSUER": issuer_url,
            "CEPIO_ENTRA_JWKS_URI": issuer_url + "/keys",
            "CEPIO_GROUP_ROLE_MAP": "{}",
            "CEPIO_MCP_ALLOWED_HOSTS": f"127.0.0.1:{port}",
            "CEPIO_MCP_ALLOWED_ORIGINS": "https://studio.test",
        }
    )
    with open(log_path, "wb") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "passport_process_server:create_app",
                "--app-dir",
                str(Path(__file__).resolve().parent),
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            env=env,
            cwd=Path(__file__).resolve().parents[1],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        url = f"http://127.0.0.1:{port}"
        try:
            with httpx.Client(base_url=url, timeout=10, trust_env=False) as client:
                deadline = time.monotonic() + 20
                while True:
                    if process.poll() is not None:
                        raise AssertionError(Path(log_path).read_text())
                    try:
                        if client.get("/openapi.json").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    if time.monotonic() > deadline:
                        raise AssertionError("Reference server startup timed out")
                    time.sleep(0.05)
                yield client
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)


def read_pair(client, token, identity):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-03-26",
    }
    rest = client.post(
        "/qualification/passports/read", headers=headers, json={"decision_id": identity}
    )
    mcp = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "cepio_read_passports", "arguments": {"decision_id": identity}},
        },
    )
    return rest, mcp


def test_actual_tcp_jwks_auth_exact_replay_restart_and_revocation(tmp_path):
    root = tmp_path / "persistent-host"
    world = World(root)
    before = world.snapshot_counts()
    with issuer() as (url, token, key_requests):
        with live_server(root, url, tmp_path / "first-server.log") as client:
            rest, mcp = read_pair(client, token(), world.decision_id)
            assert rest.status_code == 200, rest.text
            initial = rest.json()
            assert mcp.json()["result"]["structuredContent"] == initial
            assert key_requests == ["/keys", "/keys"]
            other, other_mcp = read_pair(client, token(tenant="tenant-b"), world.decision_id)
            assert other.status_code == other_mcp.status_code == 401
            assert world.snapshot_counts() == before

        # New process reconstructs from disk, never from a parent's runtime,
        # registry object or in-memory Decision archive.
        world.correct("tenant-a")
        corrected = world.snapshot_counts()
        with live_server(root, url, tmp_path / "second-server.log") as client:
            rest, mcp = read_pair(client, token(), world.decision_id)
            assert rest.status_code == 200, rest.text
            assert rest.json() == initial == mcp.json()["result"]["structuredContent"]
            assert world.snapshot_counts() == corrected
            world.revoke("tenant-a", "source", "assessment-store")
            revoked = world.snapshot_counts()
            denied, denied_mcp = read_pair(client, token(), world.decision_id)
            assert denied.status_code == 503
            assert denied_mcp.json()["result"]["isError"] is True
            assert "0.380" not in denied.text + denied_mcp.text
            assert "assessment-store" not in denied.text + denied_mcp.text
            assert world.snapshot_counts() == revoked
        # A second legitimate tenant has colliding local asset/Decision IDs.
        # Its independently configured host still returns only its own evidence.
        with live_server(root, url, tmp_path / "tenant-b-server.log", tenant="tenant-b") as client:
            rest, mcp = read_pair(client, token(actor="bob", tenant="tenant-b"), world.decision_id)
            assert rest.status_code == 200, rest.text
            tenant_b = rest.json()
            assert mcp.json()["result"]["structuredContent"] == tenant_b
            assert tenant_b["entity_passport"]["subject"]["name"] == "K-201 tenant-b"
            assert tenant_b["decision_record"]["origin"]["created_by"] == "bob"
            assert all(
                e["reference"]["partition"] == "tenant-b"
                for e in tenant_b["decision_record"]["evidence"]
            )
            denied, denied_mcp = read_pair(client, token(), world.decision_id)
            assert denied.status_code == denied_mcp.status_code == 401
        assert len(key_requests) >= 12
