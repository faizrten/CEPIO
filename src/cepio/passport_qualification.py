"""Opt-in read-only qualification of a host-bound Passport/Decision snapshot.

The host authenticates the principal, selects its tenant partition and holds
current permissions and data stable for the entire session. Hashes establish
consistency, not authentication, source rights or industrial competence. This
module does not create Decisions, grant execution authority or mount a route.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from threading import BoundedSemaphore, Lock
import time
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .application_contract import ExecutionContext


Identifier = Annotated[str, Field(strict=True, min_length=1, max_length=512)]
Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]


class PassportUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("passport_unavailable")


class _StrictModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class PassportReadRequest(_StrictModel):
    """The caller can select an existing Decision, never its host authority."""

    decision_id: Identifier

    @field_validator("decision_id")
    @classmethod
    def valid_identity(cls, value: str) -> str:
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("Invalid Decision identity")
        return value


class _Subject(_StrictModel):
    id: Identifier
    type: Identifier


class _Entity(_Subject):
    version: Annotated[int, Field(strict=True, ge=1)]


class PassportBinding(_StrictModel):
    """A host-captured input inside the immutable Decision evidence manifest."""

    schema_version: Literal["0.1"]
    tenant_id: Identifier
    entity: _Entity
    decision_subject: _Subject
    capability_id: Identifier
    capability_version: Identifier
    capability_sha256: Digest
    skill_id: Identifier
    valid_at: Annotated[str, Field(strict=True, min_length=1, max_length=64)]

    @field_validator("valid_at")
    @classmethod
    def utc_time(cls, value: str) -> str:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() != timedelta(0):
            raise ValueError("UTC timestamp required")
        return value


class PassportReadSession(Protocol):
    def read_decision(self, identity: str) -> dict[str, Any]: ...
    def read_entity(
        self, object_id: str, valid_at: datetime, known_at: datetime
    ) -> dict[str, Any]: ...
    def read_capability(self, capability_id: str, version: str) -> dict[str, Any]: ...
    def revision(self) -> str: ...


SessionFactory = Callable[[ExecutionContext, str], AbstractContextManager[PassportReadSession]]


def passport_binding_digest(payload: Any) -> str:
    """Canonical digest used for both the binding and captured capability view."""
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


def _timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or len(value) > 64:
        raise PassportUnavailable()
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise PassportUnavailable()
    return result


class PassportQualificationBoundary:
    """One bounded composite read, with no repository or authority in its input.

    ``open_session`` must use an authenticated tenant partition and stable current
    disclosure decisions. Its revision covers authority, registry and data state.
    Two equal reads and revision checks detect drift; they do not replace the
    host's stable transaction/lock. Process-local limits are not a distributed SLA.
    """

    def __init__(
        self,
        open_session: SessionFactory,
        *,
        max_concurrent: int = 4,
        max_response_bytes: int = 262_144,
        max_requests_per_actor: int = 30,
        max_requests_total: int = 120,
    ) -> None:
        limits = (max_concurrent, max_response_bytes, max_requests_per_actor, max_requests_total)
        if not callable(open_session) or any(
            type(value) is not int or value < 1 for value in limits
        ):
            raise ValueError("Positive host-bound limits and session factory required")
        self._open_session = open_session
        self._slots = BoundedSemaphore(max_concurrent)
        self._max_bytes = max_response_bytes
        self._per_actor = max_requests_per_actor
        self._max_total = max_requests_total
        self._lock = Lock()
        self._window = time.monotonic()
        self._counts: dict[tuple[str, str], int] = {}
        self._total = 0

    def _admit(self, context: ExecutionContext) -> None:
        if (
            type(context) is not ExecutionContext
            or not context.actor_id.strip()
            or not context.tenant_id
            or not context.tenant_id.strip()
            or not context.actor_roles
            or len(context.actor_id) > 512
            or len(context.tenant_id) > 512
            or len(context.actor_roles) > 32
            or any(not role.strip() or len(role) > 128 for role in context.actor_roles)
        ):
            raise PassportUnavailable()
        with self._lock:
            now = time.monotonic()
            if now - self._window >= 60:
                self._window, self._counts, self._total = now, {}, 0
            key = (context.tenant_id, context.actor_id)
            count = self._counts.get(key, 0)
            if self._total >= self._max_total or count >= self._per_actor:
                raise PassportUnavailable()
            self._counts[key], self._total = count + 1, self._total + 1

    def _freeze(self, value: Any) -> tuple[Any, str]:
        chunks, size = [], 0
        for chunk in json.JSONEncoder(
            sort_keys=True, separators=(",", ":"), allow_nan=False
        ).iterencode(value):
            size += len(chunk.encode("utf-8"))
            if size > self._max_bytes:
                raise PassportUnavailable()
            chunks.append(chunk)
        encoded = "".join(chunks)
        return json.loads(encoded), encoded

    @staticmethod
    def _revision(session: PassportReadSession) -> str:
        revision = session.revision()
        if type(revision) is not str or not revision.strip() or len(revision) > 512:
            raise PassportUnavailable()
        return revision

    def _project(
        self, session: PassportReadSession, decision_id: str, context: ExecutionContext
    ) -> tuple[dict[str, Any], str]:
        record, _ = self._freeze(session.read_decision(decision_id))
        if type(record) is not dict or set(record) != {"origin", "knowledge_cutoff", "evidence"}:
            raise PassportUnavailable()
        origin, evidence = record["origin"], record["evidence"]
        if type(origin) is not dict or origin.get("id") != decision_id:
            raise PassportUnavailable()
        known_at = _timestamp(record["knowledge_cutoff"])
        if known_at > datetime.now(timezone.utc):
            raise PassportUnavailable()
        if type(evidence) is not list or not 1 <= len(evidence) <= 256:
            raise PassportUnavailable()
        bindings = []
        for envelope in evidence:
            if type(envelope) is not dict or set(envelope) != {"reference", "evidence"}:
                raise PassportUnavailable()
            reference = envelope["reference"]
            if type(reference) is not dict or type(envelope["evidence"]) is not dict:
                raise PassportUnavailable()
            if reference.get("record_kind") == "passport-binding":
                bindings.append(envelope)
        if len(bindings) != 1:
            raise PassportUnavailable()
        envelope = bindings[0]
        binding = PassportBinding.model_validate(envelope["evidence"])
        ref = envelope["reference"]
        if (
            set(ref)
            - {
                "source_system",
                "record_kind",
                "record_id",
                "source_service",
                "record_version",
                "partition",
                "dataset_id",
                "source_uri",
                "metadata",
            }
            or ref.get("source_system") != "CEPIO"
            or ref.get("record_id") != binding.skill_id
            or ref.get("partition") != context.tenant_id
            or binding.tenant_id != context.tenant_id
            or ref.get("record_version") != passport_binding_digest(envelope["evidence"])
            or origin.get("subject") != binding.decision_subject.model_dump()
        ):
            raise PassportUnavailable()
        valid_at = _timestamp(binding.valid_at)
        entity, _ = self._freeze(session.read_entity(binding.entity.id, valid_at, known_at))
        if (
            type(entity) is not dict
            or _timestamp(entity.get("valid_at")) != valid_at
            or _timestamp(entity.get("known_at")) != known_at
            or type(entity.get("subject")) is not dict
            or any(
                entity["subject"].get(key) != value
                for key, value in binding.entity.model_dump().items()
            )
            or type(entity["subject"].get("version")) is not int
        ):
            raise PassportUnavailable()
        capability, _ = self._freeze(
            session.read_capability(binding.capability_id, binding.capability_version)
        )
        if (
            type(capability) is not dict
            or capability.get("capability") != binding.capability_id
            or capability.get("version") != binding.capability_version
            or type(capability.get("declared_skills")) is not list
            or binding.skill_id not in capability["declared_skills"]
            or capability.get("runtime_applicability") != "NOT_ASSESSED"
            or capability.get("method_version_verification") != "NOT_ASSESSED"
            or capability.get("execution_authority") != "NONE"
            or passport_binding_digest(capability) != binding.capability_sha256
        ):
            raise PassportUnavailable()
        return self._freeze(
            {
                "schema_version": "0.1",
                "scope": "REFERENCE_HOST_ONLY",
                "entity_passport": entity,
                "capability_passport": capability,
                "decision_record": record,
                "execution_authority": "NONE",
            }
        )

    def read(
        self, request: PassportReadRequest | dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        if not self._slots.acquire(blocking=False):
            raise PassportUnavailable()
        try:
            self._admit(context)
            query = PassportReadRequest.model_validate(
                request.model_dump() if isinstance(request, PassportReadRequest) else request
            )
            # Revalidation rejects forged/mutated model instances. The host sees
            # one fresh frozen context, rather than caller-owned mutable data.
            captured = ExecutionContext.model_validate(context.model_dump())
            with self._open_session(captured, query.decision_id) as session:
                revision = self._revision(session)
                result, encoded = self._project(session, query.decision_id, captured)
                if self._revision(session) != revision:
                    raise PassportUnavailable()
                _, repeated = self._project(session, query.decision_id, captured)
                if self._revision(session) != revision or encoded != repeated:
                    raise PassportUnavailable()
            return result
        except Exception:
            raise PassportUnavailable() from None
        finally:
            self._slots.release()
