"""Synthetic persistent reference host for Passport integration qualification.

This is test infrastructure, never a production tenant/source authority. Every
request gets fresh read-only SQLite connections. Local writes and rights changes
share a lock; a content revision also detects external changes. Source archives,
registry entries and principal grants are explicitly synthetic host inputs.
"""

from contextlib import contextmanager
from copy import copy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from threading import RLock
from unittest.mock import patch
from uuid import UUID

from cepio.application_contract import CEPIOApplicationService, ExecutionContext
from cepio.bootstrap import build_runtime
from cepio.capability_registry import CapabilityRegistry
from cepio.model import ObjectRef, OntologyObject, Relationship
from cepio.maintenance_deferral_skill import MAINTENANCE_DEFERRAL_SKILL_ID
from cepio.passport_qualification import PassportQualificationBoundary
from cepio.platform_bindings import EvidenceEnvelope
from cepio.policy import RolePolicyEngine
from cepio.temporal import TemporalSQLiteRepository
from examples.atomic_decision_replay import DecisionHost
from examples.capability_passport import capability_passport
from examples.decision_evidence import _digest
from examples.decision_source_lineage import AtomicSourceRepository, ingest_field, source_for_field
from examples.industrial_entity_passport import industrial_entity_passport
from examples.passport_capture import PassportInvocationRepository, capture_passport_skill
from test_application_contract_v02 import application_service, invocation, seed_deferral_case


CAPABILITY = "cepio.capability.maintenance.reference"
SHARED_DECISION = "00000000-0000-4000-8000-000000000201"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def ref_key(reference):
    return canonical(reference.model_dump(mode="json"))


class ReadOnlyHistory(TemporalSQLiteRepository):
    def __init__(self, path):
        self.path = str(path)
        self._lock = RLock()
        self._conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("BEGIN")


class DisclosurePolicy(RolePolicyEngine):
    def __init__(self, base, rights):
        super().__init__(
            {
                **base.policies,
                "passport_reader": {
                    "read_types": ["*"],
                    "read_scopes": ["*"],
                },
            },
            type_registry=base.type_registry,
        )
        self.rights = rights

    def can_read_object(self, roles, obj):
        return obj.id not in self.rights()["denied"]["object"] and super().can_read_object(
            roles, obj
        )

    def filter_properties(self, roles, obj):
        result = super().filter_properties(roles, obj)
        denied = self.rights()["denied"]["property"]
        result.properties = {
            key: value
            for key, value in result.properties.items()
            if obj.id + "." + key.rsplit("#", 1)[-1] not in denied
        }
        return result


class World:
    """Two fixed synthetic partitions; paths never derive from request strings."""

    decision_id = SHARED_DECISION

    def __init__(self, path, *, initialize=True):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.tenants = {key: self.path / key for key in ("tenant-a", "tenant-b")}
        self.template = build_runtime()
        self.hook = None
        if initialize:
            self._seed("tenant-a", "alice", 0.38)
            self._seed("tenant-b", "bob", 0.22)

    def _file(self, tenant, name):
        return self.tenants[tenant] / name

    def state(self, tenant):
        return json.loads(self._file(tenant, "rights.json").read_text())

    def _write_json(self, path, data):
        path.write_text(canonical(data))

    def _registry(self, tenant):
        return CapabilityRegistry.model_validate_json(
            self._file(tenant, "registry.json").read_text()
        )

    def _archive(self, tenant):
        return json.loads(self._file(tenant, "archive.json").read_text())

    def _revision(self, tenant):
        digest = sha256()
        for name in ("tenant.sqlite", "rights.json", "registry.json", "archive.json"):
            digest.update(name.encode())
            digest.update(self._file(tenant, name).read_bytes())
        return digest.hexdigest()

    @contextmanager
    def writer(self, tenant):
        with self.lock:
            path = self._file(tenant, "tenant.sqlite")
            runtime = build_runtime(sqlite_path=path)
            runtime.object_repository.close()
            objects = AtomicSourceRepository(path)
            runtime.object_repository = objects
            runtime.event_repository = objects
            runtime.audit_repository = objects
            decisions = PassportInvocationRepository(path)
            decisions.initialize_manifest()
            runtime.decision_repository = decisions
            try:
                yield runtime
            finally:
                decisions.close()
                objects.close()
                runtime.provenance_repository.connection.close()

    def _seed(self, tenant, actor, score):
        folder = self.tenants[tenant]
        folder.mkdir(exist_ok=True)
        self._write_json(
            folder / "rights.json",
            {
                "actors": [actor, "alice-2"] if tenant == "tenant-a" else [actor],
                "denied": {
                    key: []
                    for key in (
                        "actor",
                        "source",
                        "object",
                        "property",
                        "capability",
                        "decision",
                        "relationship",
                    )
                },
            },
        )
        self._write_json(
            folder / "registry.json",
            {
                "id": "synthetic-reference-registry",
                "version": "0.1",
                "capabilities": [
                    {
                        "id": CAPABILITY,
                        "version": "0.1",
                        "title": "Synthetic maintenance decision replay",
                        "description": "Reference test only",
                        "layer": "PROFILE",
                        "maturity": "PREVIEW",
                        "skills": [MAINTENANCE_DEFERRAL_SKILL_ID],
                        "runtime_bindings": ["maintenance-deferral-v0.3"],
                        "provenance": {
                            "mode": "synthetic-qualification",
                            "source_ids": ["test-fixture"],
                        },
                        "evidence": [],
                    }
                ],
            },
        )
        source = EvidenceEnvelope(
            reference={
                "source_system": "assessment-store",
                "partition": tenant,
                "record_kind": "risk",
                "record_id": "assess-1",
                "record_version": "1",
            },
            evidence={"score": score},
        )
        archive = {ref_key(source.reference): source.model_dump(mode="json")}
        self._write_json(folder / "archive.json", archive)
        with self.writer(tenant) as runtime:
            seed = seed_deferral_case()
            for obj in seed.list_objects():
                if obj.id == "P-101":
                    obj = obj.model_copy(
                        update={"id": "K-201", "type": "Compressor", "name": "K-201 " + tenant}
                    )
                runtime.upsert_object(obj)
            for obj in seed.list_objects():
                for edge in seed.object_repository.get_relationships(obj.id):
                    data = edge.model_dump(mode="json")
                    if data["source"]["id"] == "P-101":
                        data["source"] = {"id": "K-201", "type": "Compressor"}
                    runtime.add_relationship(Relationship.model_validate(data))

            def resolve(ref):
                return EvidenceEnvelope.model_validate(archive[ref_key(ref)])

            ingest_field(
                runtime,
                "RISK-101",
                "currentRiskScore",
                "score",
                source.reference,
                resolve=resolve,
                expected_version=runtime.get_object("RISK-101").version,
                expected_envelope_sha256=_digest(source),
                principal=actor,
                request_id="source-1",
            )
            service = application_service(runtime)
            ctx = ExecutionContext(
                actor_id=actor, tenant_id=tenant, actor_roles={"ai_agent_recommender"}
            )
            call = invocation().model_copy(
                update={"subject": ObjectRef(id="K-201", type="Compressor")}
            )

            def upstream(obj):
                if obj.id == "RISK-101":
                    return [source_for_field(runtime, obj, "currentRiskScore", resolve=resolve)]
                return []

            # Fixed UUID is a deliberate cross-tenant collision test. The actual
            # Skill, governed proposal and atomic Decision writer are unchanged.
            with patch("cepio.model.uuid4", return_value=UUID(SHARED_DECISION)):
                result, binding = capture_passport_skill(
                    call,
                    ctx,
                    capability_id=CAPABILITY,
                    capability_version="0.1",
                    decision_subject=ObjectRef(id="WO-101", type="WorkOrder"),
                    valid_at=datetime.now(timezone.utc),
                    service_for=lambda _: service,
                    read_registry=lambda: self._registry(tenant),
                    revision=lambda: "fixture-locked-1",
                    upstream_for=upstream,
                )
            if result.decision is None:
                raise AssertionError(result.model_dump_json())
            archive[ref_key(binding.reference)] = binding.model_dump(mode="json")
            row = runtime.decision_repository._conn.execute(
                "SELECT pins FROM decision_input_sets WHERE id=?", (self.decision_id,)
            ).fetchone()
            for reference_json, _, _ in json.loads(row[0]):
                from cepio.domain_bindings import ExternalRecordReference

                ref = ExternalRecordReference.model_validate_json(reference_json)
                if ref_key(ref) in archive:
                    continue
                if ref.record_kind == "object-read":
                    payload = {"object": runtime.get_object(ref.record_id).model_dump(mode="json")}
                elif ref.record_kind.startswith("relationships-"):
                    direction = ref.record_kind.removeprefix("relationships-")
                    payload = {
                        "relationships": [
                            edge.model_dump(mode="json")
                            for edge in runtime.object_repository.get_relationships(
                                ref.record_id, direction=direction
                            )
                        ]
                    }
                else:
                    raise AssertionError("Uncaptured synthetic source")
                archive[ref_key(ref)] = EvidenceEnvelope(
                    reference=ref, evidence=payload
                ).model_dump(mode="json")
        self._write_json(folder / "archive.json", archive)

    def boundary(self, **kwargs):
        return PassportQualificationBoundary(self.open_session, **kwargs)

    def revoke(self, tenant, kind, identity):
        with self.lock:
            rights = self.state(tenant)
            rights["denied"][kind].append(identity)
            self._write_json(self._file(tenant, "rights.json"), rights)

    def correct(self, tenant):
        with self.writer(tenant) as runtime:
            archive = self._archive(tenant)
            env = EvidenceEnvelope(
                reference={
                    "source_system": "assessment-store",
                    "partition": tenant,
                    "record_kind": "risk",
                    "record_id": "assess-1",
                    "record_version": "2",
                },
                evidence={"score": 0.62},
            )
            archive[ref_key(env.reference)] = env.model_dump(mode="json")
            ingest_field(
                runtime,
                "RISK-101",
                "currentRiskScore",
                "score",
                env.reference,
                resolve=lambda _: env,
                expected_version=runtime.get_object("RISK-101").version,
                expected_envelope_sha256=_digest(env),
                principal="fixture",
                request_id="source-2",
            )
            self._write_json(self._file(tenant, "archive.json"), archive)

    def substitute_source(self, tenant):
        with self.lock:
            archive = self._archive(tenant)
            for envelope in archive.values():
                if envelope["reference"]["source_system"] == "assessment-store":
                    envelope["evidence"]["score"] = 0.99
            self._write_json(self._file(tenant, "archive.json"), archive)

    def snapshot_counts(self):
        return {tenant: self._revision(tenant) for tenant in self.tenants}

    @contextmanager
    def open_session(self, context, decision_id):
        with self.lock:
            if context.tenant_id not in self.tenants:
                raise PermissionError("Private tenant directory")
            tenant = context.tenant_id
            rights = self.state(tenant)
            if (
                context.actor_id not in rights["actors"]
                or context.actor_id in rights["denied"]["actor"]
                or "passport_reader" not in context.actor_roles
            ):
                raise PermissionError("Private principal")
            runtime = copy(self.template)
            repo = ReadOnlyHistory(self._file(tenant, "tenant.sqlite"))
            runtime.object_repository = repo
            runtime.event_repository = repo
            runtime.audit_repository = repo
            runtime.policy_engine = DisclosurePolicy(
                self.template.policy_engine, lambda: self.state(tenant)
            )
            decisions = DecisionHost(self._file(tenant, "tenant.sqlite"), read_only=True)
            decisions._conn.execute("BEGIN")
            runtime.decision_repository = decisions
            session = Session(self, tenant, context, runtime, decisions)
            try:
                yield session
            finally:
                decisions.close()
                repo.close()


class Session:
    def __init__(self, world, tenant, context, runtime, decisions):
        self.world, self.tenant, self.context = world, tenant, context
        self.runtime, self.decisions = runtime, decisions
        self.service = CEPIOApplicationService(runtime)

    def revision(self):
        return self.world._revision(self.tenant)

    def _hook(self, stage):
        if self.world.hook:
            self.world.hook(stage, self)

    def _rights(self):
        rights = self.world.state(self.tenant)
        if self.context.actor_id in rights["denied"]["actor"]:
            raise PermissionError("Principal revoked")
        return rights["denied"]

    def _whole_object(self, obj):
        current = self.service.read_object(obj.id, self.context)
        policy, roles = self.runtime.policy_engine, set(self.context.actor_roles)
        if (
            current.type != obj.type
            or not policy.can_read_object(roles, obj)
            or policy.filter_properties(roles, obj).properties != obj.properties
        ):
            raise PermissionError("Captured fields unavailable")

    def _resolve(self, ref):
        denied = self._rights()
        if ref.partition != self.tenant or ref.source_system in denied["source"]:
            raise PermissionError("Source unavailable")
        value = self.world._archive(self.tenant).get(ref_key(ref))
        if value is None:
            return None
        envelope = EvidenceEnvelope.model_validate(value)
        if ref.source_system == "assessment-store":
            self._whole_object(self.runtime.get_object("RISK-101"))
            if "RISK-101.currentRiskScore" in denied["property"]:
                raise PermissionError("Source field unavailable")
        elif ref.record_kind == "object-read":
            self._whole_object(OntologyObject.model_validate(envelope.evidence["object"]))
        elif ref.record_kind.startswith("relationships-"):
            for value in envelope.evidence["relationships"]:
                edge = Relationship.model_validate(value)
                if edge.id in denied["relationship"]:
                    raise PermissionError("Relationship unavailable")
                for endpoint in (edge.source, edge.target):
                    obj = self.service.read_object(endpoint.id, self.context)
                    if obj.type != endpoint.type:
                        raise PermissionError("Related identity unavailable")
        elif ref.record_kind == "passport-binding":
            if envelope.evidence["capability_id"] in denied["capability"]:
                raise PermissionError("Capability unavailable")
        else:
            raise PermissionError("Unregistered source")
        return envelope

    def read_decision(self, identity):
        def allow(origin):
            if origin.id in self._rights()["decision"]:
                return False
            obj = self.service.read_object(origin.subject.id, self.context)
            return obj.type == origin.subject.type

        result = self.decisions.read_inputs(identity, allow, self._resolve)
        self._hook("decision")
        return result

    def read_entity(self, object_id, valid_at, known_at):
        result = industrial_entity_passport(
            object_id,
            valid_at,
            known_at,
            context=self.context,
            tenant_service=lambda _: self.service,
            may_disclose_link=lambda _, edge: edge.id not in self._rights()["relationship"],
        )
        self._hook("entity")
        return result

    def read_capability(self, identity, version):
        def read():
            if identity in self._rights()["capability"]:
                raise PermissionError("Capability unavailable")
            return self.world._registry(self.tenant)

        result = capability_passport(identity, version, read=read)
        self._hook("capability")
        return result
