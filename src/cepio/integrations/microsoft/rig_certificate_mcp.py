"""Optional delegated read of an existing Industry IQ rig assessment on the canonical MCP host."""

from __future__ import annotations

import os
import time
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from ...runtime import AuthorizationError
from .foundry_gateway import ActorProvider

_TOOL = "cepio_get_rig_certificate_horizon"
_READER = "cepio_labs_reader"
_MAX_BYTES = 1_048_576
_GUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
BusinessDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class _Certificate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    record_id: str
    certificate_type: str
    authority_role: str
    expires_on: BusinessDate
    days_to_expiry: int


class _Finding(BaseModel):
    """Shape of the saved broker projection; the broker owns the date calculation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_id: Literal["cepio.rig-certificate-lookup/0.1"] = Field(alias="schema")
    qualification: Literal["SYNTHETIC_DEVELOPMENT_ONLY"]
    rig_id: str
    as_of: BusinessDate
    source_read_at: str
    window_days: Literal[30]
    due_count: int
    overdue_count: int
    due: list[_Certificate] = Field(max_length=512)
    overdue: list[_Certificate] = Field(max_length=512)
    case_id: str = Field(pattern="^rig-certificate-horizon:" + _GUID + "$")
    assessment_id: str = Field(pattern="^" + _GUID + "$")
    revision: int = Field(ge=1)
    studio_url: str
    snapshot_sha256: str = Field(pattern="^[a-f0-9]{64}$")


def _relay_url(origin: str) -> str:
    url = urlsplit(origin)
    test_loopback = (
        os.getenv("CEPIO_ENVIRONMENT") == "test"
        and url.scheme == "http"
        and url.hostname == "127.0.0.1"
    )
    if (
        not (url.scheme == "https" or test_loopback)
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or url.path not in ("", "/")
        or any(c.isspace() or c == "\\" for c in origin)
    ):
        raise ValueError("Expected a fixed HTTPS Labs origin")
    return origin.rstrip("/") + "/labs/v1/rig-certificate-proof/lookup"


async def _read_lookup(url: str, assertion: str, app_url: str, rig: str) -> dict[str, Any]:
    # No incoming authorization or pasted URL participates in destination selection.
    async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False) as client:
        async with client.stream(
            "POST",
            url,
            json={"app_url": app_url, "rig": rig},
            headers={"Authorization": "Bearer " + assertion, "Accept": "application/json"},
        ) as response:
            if response.status_code != 200:
                raise ValueError("Lookup unavailable")
            raw = bytearray()
            async for part in response.aiter_bytes():
                if len(raw) + len(part) > _MAX_BYTES:
                    raise ValueError("Lookup unavailable")
                raw.extend(part)
    result = _Finding.model_validate_json(raw)
    link = urlsplit(result.studio_url)
    if (
        link.scheme != "https"
        or not link.hostname
        or link.path != "/cases"
        or link.fragment
        or link.username is not None
        or link.password is not None
        or parse_qs(link.query, keep_blank_values=True, strict_parsing=True)
        != {"case": [result.case_id], "assessment": [result.assessment_id]}
        or result.due_count != len(result.due)
        or result.overdue_count != len(result.overdue)
    ):
        raise ValueError("Lookup unavailable")
    return result.model_dump(by_alias=True)


def register_rig_certificate_lookup(server: Any, actors: ActorProvider) -> None:
    """Attach a single read when the host elects to provide the private pilot binding."""
    tenant = str(UUID(os.environ["CEPIO_ENTRA_TENANT_ID"]))
    client_id = str(UUID(os.environ["CEPIO_RIG_LOOKUP_CLIENT_ID"]))
    scope = os.environ["CEPIO_RIG_LOOKUP_SCOPE"]
    key = os.environ["CEPIO_RIG_LOOKUP_SIGNING_KEY"]
    url = _relay_url(os.environ["CEPIO_RIG_LOOKUP_BASE_URL"])
    restricted = {
        s.strip().lower() for s in os.getenv("CEPIO_MCP_READ_ONLY_CLIENT_IDS", "").split(",")
    }
    if (
        os.getenv("CEPIO_AUTH_MODE", "entra") != "entra"
        or client_id not in restricted
        or not scope
        or any(c.isspace() for c in scope)
        or len(key.encode()) < 32
    ):
        raise ValueError(
            "A pinned read-only Entra client, delegated scope and relay signing key are required"
        )

    @server.tool(
        name=_TOOL,
        title="Read saved rig certificate horizon",
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        ),
    )
    async def get_rig_certificate_horizon(
        app_url: Annotated[str, Field(min_length=1, max_length=2048)],
        rig: Annotated[str, Field(min_length=1, max_length=256)],
    ) -> dict[str, Any]:
        """Read dated 30-day and overdue certificates for a rig using its registered operator app URL."""
        actor = actors.current_actor()
        if (
            actor.tenant_id != tenant
            or (actor.client_id or "").lower() != client_id
            or actor.auth_mode != "oauth2"
            or actor.principal_type != "user"
            or scope not in actor.delegated_scopes
            or _READER not in actor.roles
        ):
            raise AuthorizationError("Rig certificate lookup unavailable to this account")
        try:
            oid = str(UUID(actor.subject_id))
            now = int(time.time())
            assertion = jwt.encode(
                {
                    "iss": "cepio-industry-iq-core",
                    "aud": "cepio-labs-rig-lookup",
                    "azp": "copilot",
                    "tid": tenant,
                    "oid": oid,
                    "roles": [_READER],
                    "jti": str(uuid4()),
                    "iat": now,
                    "exp": now + 60,
                },
                key,
                algorithm="HS256",
            )
            return await _read_lookup(url, assertion, app_url, rig)
        except (ValueError, httpx.HTTPError):
            # Withhold upstream response text, identifiers and account/resource existence.
            raise ValueError("The saved assessment is unavailable for this connection.") from None
