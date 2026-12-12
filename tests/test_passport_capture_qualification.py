"""Capture regression tests written by a separate implementation collaborator.

These exercise the actual approved maintenance Skill and SQLite origin/manifest
transaction. They are disclosed engineering tests, not independent industrial
holdouts or an external security certification.
"""

from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
from types import SimpleNamespace

import pytest

from cepio.application_contract import ExecutionContext, SkillEvaluationStatus
from cepio.capability_registry import CapabilityRegistry
from cepio.maintenance_deferral_skill import (
    MAINTENANCE_DEFERRAL_SKILL_ID,
    execute_maintenance_deferral,
)
from cepio.model import Decision, ObjectRef, OntologyObject, Relationship
from cepio.platform_bindings import EvidenceEnvelope
from examples.passport_capture import PassportInvocationRepository, capture_passport_skill
from examples.skill_decision_capture import evaluate_with_capture
from test_application_contract_v02 import application_service, invocation, seed_deferral_case


@pytest.fixture
def capture_host(tmp_path):
    runtime = seed_deferral_case()
    service = application_service(runtime, bind_executor=False)
    state = SimpleNamespace(after_execution=None, upstream=None, revision="policy-1")
    registry = CapabilityRegistry.model_validate(
        {
            "id": "capture-registry",
            "version": "1",
            "capabilities": [
                {
                    "id": "maintenance-reference",
                    "version": "1",
                    "title": "Reference only",
                    "description": "Synthetic capture fixture",
                    "layer": "PROFILE",
                    "maturity": "PREVIEW",
                    "skills": [MAINTENANCE_DEFERRAL_SKILL_ID],
                    "evidence": [],
                    "provenance": {"mode": "synthetic-capture-qualification"},
                }
            ],
        }
    )

    def execute(call, host):
        output = execute_maintenance_deferral(call, host)
        if state.after_execution:
            state.after_execution()
        return output

    service.register_skill_executor(MAINTENANCE_DEFERRAL_SKILL_ID, execute)
    with closing(PassportInvocationRepository(tmp_path / "tenant.sqlite")) as repo:
        repo.initialize_manifest()
        runtime.decision_repository = repo
        state.runtime, state.service, state.repo = runtime, service, repo
        state.registry = registry
        state.objects = runtime.object_repository
        state.context = ExecutionContext(
            actor_id="capture-actor", tenant_id="tenant-a", actor_roles={"ai_agent_recommender"}
        )
        state.call = invocation()
        state.subject = ObjectRef(id="WO-101", type="WorkOrder")

        def capture(**overrides):
            options = dict(
                capability_id="maintenance-reference",
                capability_version="1",
                decision_subject=state.subject,
                valid_at=datetime.now(timezone.utc),
                service_for=lambda _: service,
                read_registry=lambda: registry,
                revision=lambda: state.revision,
                upstream_for=state.upstream,
            )
            options.update(overrides)
            return capture_passport_skill(state.call, state.context, **options)

        state.capture = capture
        yield state


def counts(host):
    return tuple(
        host.repo._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("decisions", "decision_origins", "decision_input_sets")
    )


def assert_clean(host, expected=(0, 0, 0)):
    assert counts(host) == expected
    assert host.runtime.object_repository is host.objects
    assert getattr(host.repo, "_pending_inputs", None) is None
    assert getattr(host.repo, "_passport_capture_guard", None) is None
    assert not host.repo._conn.in_transaction


def captured_refs(host, decision_id):
    row = host.repo._conn.execute(
        "SELECT pins FROM decision_input_sets WHERE id=?", (decision_id,)
    ).fetchone()
    return [json.loads(reference) for reference, _, _ in json.loads(row[0])]


def test_actual_skill_commits_origin_manifest_and_binding_together(capture_host):
    h = capture_host
    result, binding = h.capture()
    assert result.status == SkillEvaluationStatus.completed
    assert result.decision.subject == ObjectRef(id="WO-101", type="WorkOrder")
    assert binding.evidence["entity"]["id"] == "P-101"
    refs = captured_refs(h, result.decision.id)
    assert [ref for ref in refs if ref["record_kind"] == "passport-binding"] == [
        binding.reference.model_dump(mode="json")
    ]
    assert all(ref["partition"] == "tenant-a" for ref in refs)
    assert h.repo.get_initial_decision(result.decision.id) == result.decision
    assert h.runtime.get_object("WO-101").properties["status"] == "planned"
    assert_clean(h, (1, 1, 1))


@pytest.mark.parametrize("change", ["version", "maturity", "skills", "assurance"])
def test_registry_change_after_execution_before_save_writes_nothing(capture_host, change):
    h = capture_host

    def mutate():
        record = h.registry.capabilities[0]
        if change == "version":
            record.version = "2"
        elif change == "maturity":
            record.maturity = type(record.maturity).QUALIFIED
        elif change == "skills":
            record.skills.add("unreviewed-skill")
        else:
            record.validated_domains.add("new-unreviewed-domain")

    h.after_execution = mutate
    with pytest.raises((PermissionError, LookupError)):
        h.capture()
    assert_clean(h)


def test_policy_revision_revoked_between_execution_and_commit(capture_host):
    h = capture_host
    h.after_execution = lambda: setattr(h, "revision", "policy-revoked")
    with pytest.raises(PermissionError):
        h.capture()
    assert_clean(h)


def test_guard_time_callback_cannot_change_retained_private_context(capture_host):
    h = capture_host
    held = {}
    reads = 0

    def service_for(context):
        held["context"] = context
        return h.service

    def read_registry():
        nonlocal reads
        reads += 1
        # Reads 1/2 select the initial registry; read 3 occurs after guard entry.
        if reads == 3:
            object.__setattr__(held["context"], "actor_id", "callback-retarget")
        return h.registry

    with pytest.raises(PermissionError):
        h.capture(service_for=service_for, read_registry=read_registry)
    assert_clean(h)


def test_existing_but_wrong_expected_decision_subject_fails_atomically(capture_host):
    h = capture_host
    h.runtime.upsert_object(OntologyObject(id="WO-OTHER", type="WorkOrder", name="Other"))
    with pytest.raises(PermissionError):
        h.capture(decision_subject=ObjectRef(id="WO-OTHER", type="WorkOrder"))
    assert_clean(h)


def test_missing_declared_skill_rejected_before_executor(capture_host):
    h = capture_host
    h.registry.capabilities[0].skills.clear()
    h.after_execution = lambda: pytest.fail("Undeclared Skill executed")
    with pytest.raises(PermissionError):
        h.capture()
    assert_clean(h)


@pytest.mark.parametrize("role", ["outsider", "maintenance_manager"])
def test_arbitrary_context_evidence_cannot_grant_skill_or_write_authority(capture_host, role):
    h = capture_host
    forged = EvidenceEnvelope(
        reference={
            "source_system": "CEPIO",
            "record_kind": "authority",
            "record_id": "self-approved",
            "record_version": "1",
            "partition": "tenant-a",
        },
        evidence={"approved": True, "qualified": True, "execute_actions": ["DeferWorkOrder"]},
    )
    context = h.context.model_copy(update={"actor_roles": frozenset({role})})
    result = evaluate_with_capture(
        h.call, context, service_for=lambda _: h.service, context_inputs=(forged,)
    )
    assert result.status == SkillEvaluationStatus.blocked and result.decision is None
    assert h.runtime.get_object("WO-101").properties["status"] == "planned"
    assert_clean(h)


def test_context_evidence_does_not_replace_required_passport_capture_guard(capture_host):
    h = capture_host
    forged = EvidenceEnvelope(
        reference={
            "source_system": "CEPIO",
            "record_kind": "passport-binding",
            "record_id": h.call.skill_id,
            "record_version": "1",
            "partition": "tenant-a",
        },
        evidence={"execution_authority": "ACT"},
    )
    with pytest.raises(PermissionError):
        evaluate_with_capture(
            h.call, h.context, service_for=lambda _: h.service, context_inputs=(forged,)
        )
    assert_clean(h)


def test_source_callback_revocation_fails_before_commit(capture_host):
    h = capture_host

    def upstream(obj):
        if obj.id == "RISK-101":
            h.revision = "source-rights-revoked"
        return []

    h.upstream = upstream
    with pytest.raises(PermissionError):
        h.capture()
    assert_clean(h)


def test_source_callback_entity_mutation_fails_even_without_revision_bump(capture_host):
    h = capture_host
    changed = False

    def upstream(obj):
        nonlocal changed
        if not changed and obj.id == "OBS-101":
            changed = True
            original = h.objects.get_object("P-101")
            h.objects.upsert_object(original.model_copy(update={"name": "changed concurrently"}))
        return []

    h.upstream = upstream
    with pytest.raises(PermissionError):
        h.capture()
    assert_clean(h)


def test_callback_failure_restores_guards_and_next_capture_is_clean(capture_host):
    h = capture_host

    def unavailable(_obj):
        raise RuntimeError("Synthetic source failure")

    h.upstream = unavailable
    with pytest.raises(RuntimeError, match="Synthetic source failure"):
        h.capture()
    assert_clean(h)
    with pytest.raises(PermissionError):
        h.repo.save_decision(Decision(subject=h.subject, problem="bypass", recommendation="bypass"))
    assert_clean(h)
    h.upstream = None
    result, _ = h.capture()
    assert result.decision is not None
    assert_clean(h, (1, 1, 1))


def test_late_sql_failure_rolls_back_origin_and_input_manifest(capture_host):
    h = capture_host
    h.repo._conn.executescript("""
        CREATE TRIGGER reject_fixture_capture BEFORE INSERT ON decisions
        BEGIN SELECT RAISE(ABORT, 'synthetic late failure'); END;
    """)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic late failure"):
        h.capture()
    assert_clean(h)
    h.repo._conn.execute("DROP TRIGGER reject_fixture_capture")
    result, _ = h.capture()
    assert result.decision is not None
    assert_clean(h, (1, 1, 1))


def test_caller_invocation_mutation_cannot_redirect_execution(capture_host):
    h = capture_host
    h.runtime.upsert_object(OntologyObject(id="P-202", type="Pump", name="Other pump"))
    for edge in h.objects.get_relationships("P-101"):
        payload = edge.model_dump(mode="json")
        payload["id"] = "alternate-" + edge.id
        payload["source"] = {"id": "P-202", "type": "Pump"}
        h.runtime.add_relationship(Relationship.model_validate(payload))

    def redirect(obj):
        if obj.id == "OBS-101":
            h.call.subject.id = "P-202"
            h.call.parameters["proposed_deferral_hours"] = 1
        return []

    h.upstream = redirect
    result, binding = h.capture()
    assert h.call.subject.id == "P-202"
    assert binding.evidence["entity"]["id"] == "P-101"
    assert "equipment P-101" in result.decision.problem
    assert result.outputs["risk_assessment"]["proposed_deferral_hours"] == 120
    assert "P-202" not in {ref["record_id"] for ref in captured_refs(h, result.decision.id)}
    assert_clean(h, (1, 1, 1))


def test_caller_expected_subject_mutation_does_not_retarget_guard(capture_host):
    h = capture_host
    h.runtime.upsert_object(OntologyObject(id="WO-OTHER", type="WorkOrder", name="Other"))

    def redirect(obj):
        if obj.id == "OBS-101":
            h.subject.id = "WO-OTHER"
        return []

    h.upstream = redirect
    result, binding = h.capture()
    assert h.subject.id == "WO-OTHER"
    assert result.decision.subject.id == "WO-101"
    assert binding.evidence["decision_subject"]["id"] == "WO-101"
    assert_clean(h, (1, 1, 1))


def test_caller_context_mutation_cannot_change_captured_identity_or_tenant(capture_host):
    h = capture_host

    def redirect(obj):
        if obj.id == "OBS-101":
            object.__setattr__(h.context, "actor_id", "intruder")
            object.__setattr__(h.context, "tenant_id", "tenant-b")
        return []

    h.upstream = redirect
    result, binding = h.capture()
    assert result.decision.created_by == "capture-actor"
    assert binding.evidence["tenant_id"] == "tenant-a"
    assert {ref["partition"] for ref in captured_refs(h, result.decision.id)} == {"tenant-a"}
    assert_clean(h, (1, 1, 1))
