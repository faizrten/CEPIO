"""Fail-closed installed Passport contracts newly measured by package coverage."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from cepio.application_contract import DecisionProposal, ExecutionContext
from cepio.model import ObjectRef, OntologyObject
from cepio.passports import (
    atomic_decision_replay,
    decision_evidence,
    decision_record,
    decision_source_lineage,
    governed_decision_capture,
    passport_capture,
    skill_decision_capture,
)
from cepio.provenance import (
    InMemoryProvenanceRepository,
    PropertyProvenance,
    SourceReference,
    SQLiteProvenanceRepository,
    TransformationRun,
)
from test_atomic_decision_replay import decision, envelope
from test_atomic_source_ingestion import host as source_host, source
import test_governed_decision_capture as governed_cases
import test_industrial_entity_passport as entity_cases
from test_passport_capture_qualification import assert_clean, capture_host as capture_host

governed_host = governed_cases.host
entity_fixture = entity_cases.fixture


def capture(host, **overrides):
    options = dict(
        capability_id="maintenance-reference",
        capability_version="1",
        decision_subject=host.subject,
        valid_at=datetime.now(timezone.utc),
        service_for=lambda _: host.service,
        read_registry=lambda: host.registry,
        revision=lambda: host.revision,
    )
    options.update(overrides)
    return passport_capture.capture_passport_skill(host.call, host.context, **options)


def invoke(entry, host):
    if entry == "passport":
        return capture(host)
    if entry == "skill":
        return skill_decision_capture.evaluate_with_capture(
            host.call, host.context, service_for=lambda _: host.service
        )
    return governed_decision_capture.propose_from_method(
        host.context,
        host.subject,
        "inspect",
        service_for=lambda _: host.service,
        method=lambda _: pytest.fail("Rejected invocation executed a method"),
        resolve=lambda *_: pytest.fail("Rejected invocation resolved evidence"),
    )


@pytest.mark.parametrize("entry", ["passport", "skill", "method"])
def test_capture_entry_requires_authenticated_tenant(capture_host, entry):
    host = capture_host
    host.context = host.context.model_copy(update={"tenant_id": None})
    with pytest.raises(PermissionError):
        invoke(entry, host)
    assert_clean(host)


@pytest.mark.parametrize("entry", ["passport", "skill", "method"])
def test_capture_rejects_repository_lookalike_before_execution(capture_host, monkeypatch, entry):
    host = capture_host
    # Matching methods do not establish the concrete transaction contract.
    lookalike = SimpleNamespace(
        _conn=host.repo._conn,
        _pending_inputs=None,
        save_decision=host.repo.save_decision,
        _save_inputs=host.repo._save_inputs,
    )
    monkeypatch.setattr(host.runtime, "decision_repository", lookalike)
    with pytest.raises(TypeError, match="[Rr]epository required"):
        invoke(entry, host)
    assert_clean(host)


@pytest.mark.parametrize("kind", ["naive", "future"])
def test_passport_capture_requires_explicit_historical_time(capture_host, kind):
    at = datetime(2020, 1, 1) if kind == "naive" else datetime.now(timezone.utc) + timedelta(days=1)
    with pytest.raises(ValueError, match="historical valid time"):
        capture(capture_host, valid_at=at)
    assert_clean(capture_host)


@pytest.mark.parametrize("revision", ["", 17])
def test_passport_capture_requires_stable_server_revision(capture_host, revision):
    with pytest.raises(PermissionError, match="Stable host revision"):
        capture(capture_host, revision=lambda: revision)
    assert_clean(capture_host)


@pytest.mark.parametrize("target", ["entity", "decision_subject"])
def test_passport_capture_rejects_mismatched_object_type(capture_host, target):
    host = capture_host
    if target == "entity":
        host.call.subject.type = "WorkOrder"
    else:
        host.subject.type = "Pump"
    with pytest.raises(ValueError, match="mismatch"):
        capture(host)
    assert_clean(host)


def test_passport_capture_cannot_bind_old_entity_revision_to_current_skill(capture_host):
    host = capture_host
    selected = host.runtime.object_history("P-101")[0].valid_from
    old = host.runtime.get_object("P-101")
    host.runtime.upsert_object(old.model_copy(update={"name": "A later revision"}))
    with pytest.raises(ValueError, match="selected entity revision"):
        capture(host, valid_at=selected)
    assert_clean(host)


def test_nested_passport_capture_cannot_replace_active_guard(capture_host):
    host = capture_host

    def existing_guard(_):
        pytest.fail("Nested capture reached the existing guard")

    host.repo._passport_capture_guard = existing_guard
    try:
        with pytest.raises(RuntimeError, match="Capture already active"):
            capture(host)
        assert host.repo._passport_capture_guard is existing_guard
        assert host.repo.list_decisions() == []
    finally:
        host.repo._passport_capture_guard = None
    assert_clean(host)
    result, _ = capture(host)
    assert result.decision is not None
    assert_clean(host, (1, 1, 1))


def test_invocation_repository_rejects_unbound_direct_save(governed_host):
    repo, _ = governed_host
    with pytest.raises(RuntimeError, match="No active decision invocation"):
        repo.save_decision(decision("bypass"))
    assert repo.list_decisions() == []
    assert repo._conn.execute("SELECT count(*) FROM decision_input_sets").fetchone()[0] == 0


def test_governed_method_cannot_change_subject_type(governed_host):
    repo, service = governed_host
    with pytest.raises(ValueError, match="Subject mismatch"):
        governed_decision_capture.propose_from_method(
            ExecutionContext(tenant_id="A", actor_id="operator", actor_roles={"reader"}),
            ObjectRef(id="serial", type="OtherType"),
            "inspect",
            service_for=lambda _: service,
            method=lambda _: pytest.fail("Wrong subject reached method"),
            resolve=lambda *_: pytest.fail("Wrong subject resolved evidence"),
        )
    assert repo.list_decisions() == []


def test_retained_method_reader_expires_after_capture(governed_host):
    repo, service = governed_host
    retained = []
    subject = ObjectRef(id="serial", type="Asset")

    def method(read):
        retained.append(read)
        return DecisionProposal(
            subject=subject, decision_type="inspect", problem="Inspect?", recommendation="Inspect"
        )

    stored = governed_decision_capture.propose_from_method(
        ExecutionContext(tenant_id="A", actor_id="operator", actor_roles={"reader"}),
        subject,
        "inspect",
        service_for=lambda _: service,
        method=method,
        resolve=lambda *_: pytest.fail("Expired reader resolved evidence"),
    )
    with pytest.raises(RuntimeError, match="invocation ended"):
        retained[0](envelope("late").reference)
    assert repo.get_initial_decision(stored.id) == stored
    assert len(repo.list_decisions()) == 1


@pytest.mark.parametrize("invalid", [None, "different-reference"])
def test_capture_inputs_refuses_partial_or_substituted_evidence(tmp_path, invalid):
    expected = envelope("expected")
    replacement = None if invalid is None else envelope("substitute")
    with closing(atomic_decision_replay.DecisionHost(tmp_path / "tenant.db")) as repo:
        repo.initialize_manifest()
        with pytest.raises(LookupError, match="Evidence unavailable"):
            repo.capture_inputs(
                decision("test"),
                [expected.reference, envelope("second").reference],
                lambda ref: expected if ref == expected.reference else replacement,
            )
        assert repo.list_decisions() == []
        for table in ("decision_origins", "decision_input_sets"):
            assert repo._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_initial_decision_without_capture_manifest_cannot_be_replayed(tmp_path):
    with closing(atomic_decision_replay.DecisionHost(tmp_path / "tenant.db")) as repo:
        repo.initialize_manifest()
        stored = repo.save_decision(decision("legacy origin"))
        with pytest.raises(LookupError, match="Decision unavailable"):
            repo.read_inputs(
                stored.id,
                lambda _: True,
                lambda _: pytest.fail("Uncaptured origin resolved current evidence"),
            )
        assert repo.get_initial_decision(stored.id) == stored
        assert repo._conn.execute("SELECT count(*) FROM decision_input_sets").fetchone()[0] == 0


def test_tenant_reader_requires_identity_before_routing_storage():
    with pytest.raises(PermissionError, match="Authenticated tenant"):
        atomic_decision_replay.read_for_tenant(
            ExecutionContext(actor_id="reader"),
            "d",
            database_for=lambda _: pytest.fail("Anonymous tenant was routed"),
            authorize=lambda *_: pytest.fail("Anonymous tenant reached authorization"),
            resolve=lambda *_: pytest.fail("Anonymous tenant resolved evidence"),
        )


@pytest.mark.parametrize("invalid", ["decision-id", "evidence-revision"])
def test_evidence_pin_requires_decision_and_exact_revision(invalid):
    item = envelope("sample")
    identity = " " if invalid == "decision-id" else "d"
    if invalid == "evidence-revision":
        item.reference = item.reference.model_copy(update={"record_version": None})
    now = datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="Decision identity and exact evidence revision"):
        decision_evidence.capture(identity, item, available_at=now, known_at=now)


def test_outcome_projection_withholds_undisclosed_chain():
    with pytest.raises(LookupError, match="Outcome unavailable"):
        decision_record.linked_outcome("d", read_authorized_link=lambda _: None)


def test_entity_reader_withholds_inconsistent_historical_type(entity_fixture, monkeypatch):
    runtime, read, _, _ = entity_fixture
    original = runtime.get_object_valid_at

    def inconsistent(identity, *args, **kwargs):
        obj = original(identity, *args, **kwargs)
        return obj.model_copy(update={"type": "Location"}) if identity == "serial" else obj

    monkeypatch.setattr(runtime, "get_object_valid_at", inconsistent)
    with pytest.raises(LookupError, match="Entity unavailable"):
        read()


@pytest.mark.parametrize("endpoint", ["source", "target"])
def test_entity_reader_withholds_inconsistent_relationship_type(
    entity_fixture, monkeypatch, endpoint
):
    runtime, read, _, _ = entity_fixture
    original = runtime.relationships_at

    def inconsistent(*args, **kwargs):
        return [
            edge.model_copy(
                update={endpoint: getattr(edge, endpoint).model_copy(update={"type": "WrongType"})}
            )
            for edge in original(*args, **kwargs)
        ]

    monkeypatch.setattr(runtime, "relationships_at", inconsistent)
    with pytest.raises(ValueError, match="Inconsistent"):
        read()


@pytest.fixture
def lineage_host(tmp_path):
    with source_host(tmp_path / "source.sqlite") as runtime:
        runtime.upsert_object(OntologyObject(id="risk", type="Risk", name="Risk"))
        yield runtime


def lineage_state(runtime):
    return (
        runtime.get_object("risk"),
        runtime.object_history("risk"),
        tuple(
            runtime.provenance_repository.connection.execute(
                f"SELECT count(*) FROM {table}"
            ).fetchone()[0]
            for table in ("cepio_property_provenance", "cepio_transformation_runs")
        ),
    )


def ingest(runtime, **overrides):
    item = source("1")
    options = dict(
        resolve=lambda _: item,
        expected_version=1,
        expected_envelope_sha256=decision_evidence._digest(item),
    )
    options.update(overrides)
    return decision_source_lineage.ingest_field(
        runtime, "risk", "currentRiskScore", "score", item.reference, **options
    )


def reconcile(runtime):
    item = source("1")
    return decision_source_lineage.reconcile_ingestion(
        runtime,
        "risk",
        "currentRiskScore",
        "score",
        item.reference,
        expected_version=1,
        expected_envelope_sha256=decision_evidence._digest(item),
        principal="worker",
        request_id="request-1",
    )


@pytest.mark.parametrize("principal,request_id", [(" ", "1"), ("worker", " "), (None, "1")])
def test_keyed_ingestion_rejects_missing_operation_identity(lineage_host, principal, request_id):
    before = lineage_state(lineage_host)
    with pytest.raises(ValueError, match="principal|principal and request ID"):
        ingest(lineage_host, principal=principal, request_id=request_id)
    assert lineage_state(lineage_host) == before


def test_keyed_ingestion_and_reconciliation_reject_repository_lookalike(lineage_host, monkeypatch):
    runtime = lineage_host
    before = lineage_state(runtime)
    repository = runtime.object_repository
    lookalike = SimpleNamespace(
        path=repository.path,
        get_object=repository.get_object,
        upsert_object=repository.upsert_object,
        bind_receipt=repository.bind_receipt,
    )
    with monkeypatch.context() as mutation:
        mutation.setattr(runtime, "object_repository", lookalike)
        with pytest.raises(ValueError, match="atomic host"):
            ingest(runtime, principal="worker", request_id="1")
        with pytest.raises(ValueError, match="original tenant SQLite store"):
            reconcile(runtime)
    assert lineage_state(runtime) == before


@pytest.mark.parametrize("ledger_kind", ["other-sqlite-file", "in-memory-adapter"])
def test_atomic_source_operations_require_original_sqlite_ledger(
    lineage_host, tmp_path, monkeypatch, ledger_kind
):
    runtime = lineage_host
    before = lineage_state(runtime)
    ledger = (
        SQLiteProvenanceRepository(tmp_path / "other.sqlite")
        if ledger_kind == "other-sqlite-file"
        else InMemoryProvenanceRepository()
    )
    try:
        with monkeypatch.context() as mutation:
            mutation.setattr(runtime, "provenance_repository", ledger)
            with pytest.raises(ValueError, match="one tenant SQLite file"):
                ingest(runtime)
            with pytest.raises(ValueError, match="original tenant SQLite store"):
                reconcile(runtime)
    finally:
        if isinstance(ledger, SQLiteProvenanceRepository):
            ledger.close()
    assert lineage_state(runtime) == before


def test_atomic_source_operations_reject_disconnected_memory_stores():
    with source_host(":memory:") as runtime:
        runtime.upsert_object(OntologyObject(id="risk", type="Risk", name="Risk"))
        before = lineage_state(runtime)
        with pytest.raises(ValueError, match="one tenant SQLite file"):
            ingest(runtime)
        with pytest.raises(ValueError, match="original tenant SQLite store"):
            reconcile(runtime)
        assert lineage_state(runtime) == before


@pytest.mark.parametrize("replacement", [None, "different-revision"])
def test_ingestion_withholds_unavailable_or_substituted_source(lineage_host, replacement):
    before = lineage_state(lineage_host)
    result = None if replacement is None else source("2")
    with pytest.raises(LookupError, match="Exact source revision unavailable"):
        ingest(lineage_host, resolve=lambda _: result)
    assert lineage_state(lineage_host) == before


def test_ingestion_requires_field_identity(lineage_host):
    before = lineage_state(lineage_host)
    item = source("1")
    with pytest.raises(ValueError, match="Versioned field identity"):
        decision_source_lineage.ingest_field(
            lineage_host, "risk", "currentRiskScore", " ", item.reference, resolve=lambda _: item
        )
    assert lineage_state(lineage_host) == before


def test_atomic_ingestion_requires_original_expected_version(lineage_host):
    before = lineage_state(lineage_host)
    with pytest.raises(ValueError, match="original expected version"):
        ingest(lineage_host, expected_version=None)
    assert lineage_state(lineage_host) == before


def test_exact_source_reader_honors_resolver_denial(lineage_host):
    stored = ingest(lineage_host)
    before = lineage_state(lineage_host)
    with pytest.raises(KeyError, match="Source unavailable"):
        decision_source_lineage.source_for_field(
            lineage_host, stored, "currentRiskScore", resolve=lambda _: None
        )
    assert lineage_state(lineage_host) == before


def receipt(runtime, *, object_id="risk"):
    item = source("1")
    run = TransformationRun(
        mapping_id="direct-field",
        mapping_version="1",
        inputs={
            "reference": item.reference.model_dump(mode="json"),
            "envelope_sha256": decision_evidence._digest(item),
        },
    )
    prop = PropertyProvenance.create(
        object_id=object_id,
        property_name="currentRiskScore",
        property_registry=runtime.property_registry,
        mapping_kind="direct-field",
        mapping_version="1",
        transformation_id=run.id,
        source_value=0.38,
        source=SourceReference(
            source_system="assessment",
            source_entity="risk",
            source_field="score",
            source_record_id="r",
        ),
    )
    return prop, run


def test_nested_receipt_cannot_replace_outer_atomic_ingestion(lineage_host):
    runtime = lineage_host
    repository = runtime.object_repository
    outer = receipt(runtime)
    other = receipt(runtime)
    with repository.bind_receipt(*outer):
        with pytest.raises(RuntimeError, match="Nested ingestion"):
            with repository.bind_receipt(*other):
                pytest.fail("Nested receipt was installed")
        stored = runtime.set_property("risk", "currentRiskScore", 0.38, expected_version=1)
    assert repository._receipt is None
    assert runtime.provenance_repository.get_transformation(outer[1].id) is not None
    assert runtime.provenance_repository.get_transformation(other[1].id) is None
    assert decision_source_lineage.source_for_field(
        runtime, stored, "currentRiskScore", resolve=lambda _: source("1")
    ) == source("1")


def test_wrong_receipt_target_rolls_back_object_history_and_lineage(lineage_host):
    runtime = lineage_host
    before = lineage_state(runtime)
    with pytest.raises(ValueError, match="Inconsistent ingestion target"):
        with runtime.object_repository.bind_receipt(*receipt(runtime, object_id="other")):
            runtime.set_property("risk", "currentRiskScore", 0.38, expected_version=1)
    assert lineage_state(runtime) == before
    assert runtime.object_repository._receipt is None
    assert not runtime.object_repository._conn.in_transaction
