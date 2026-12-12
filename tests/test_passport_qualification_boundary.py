"""Adversarial composition tests; transport/real-storage tests are separate."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace

import pytest

from cepio.application_contract import ExecutionContext
from cepio.passport_qualification import (
    PassportQualificationBoundary,
    PassportReadRequest,
    PassportUnavailable,
    passport_binding_digest,
)


@pytest.fixture
def composition():
    capability = {
        "registry": "fixture",
        "registry_version": "1",
        "capability": "capability-a",
        "version": "1",
        "registry_maturity": "PREVIEW",
        "declared_skills": ["skill-a"],
        "runtime_applicability": "NOT_ASSESSED",
        "method_version_verification": "NOT_ASSESSED",
        "execution_authority": "NONE",
        "assurance_evidence_ids": ["evidence-a"],
    }
    binding = {
        "schema_version": "0.1",
        "tenant_id": "tenant-a",
        "entity": {"id": "asset-a", "type": "Asset", "version": 2},
        "decision_subject": {"id": "workorder-a", "type": "WorkOrder"},
        "capability_id": "capability-a",
        "capability_version": "1",
        "capability_sha256": passport_binding_digest(capability),
        "skill_id": "skill-a",
        "valid_at": "2026-01-01T00:00:00+00:00",
    }
    reference = {
        "source_system": "CEPIO",
        "record_kind": "passport-binding",
        "record_id": "skill-a",
        "partition": "tenant-a",
        "record_version": passport_binding_digest(binding),
    }
    record = {
        "origin": {"id": "decision-a", "subject": binding["decision_subject"]},
        "knowledge_cutoff": "2026-01-02T00:00:00+00:00",
        "evidence": [{"reference": reference, "evidence": binding}],
    }
    entity = {
        "valid_at": binding["valid_at"],
        "known_at": record["knowledge_cutoff"],
        "subject": {**binding["entity"], "properties": {"pressure": 3.4}},
        "links": [],
    }
    state = SimpleNamespace(
        record=record,
        entity=entity,
        capability=capability,
        revision="1",
        calls=0,
        reads=0,
        contexts=[],
    )

    class Session:
        def revision(self):
            return state.revision

        def read_decision(self, identity):
            state.reads += 1
            assert identity == "decision-a"
            return state.record

        def read_entity(self, identity, valid_at, known_at):
            assert identity == "asset-a"
            assert valid_at == datetime(2026, 1, 1, tzinfo=timezone.utc)
            assert known_at == datetime(2026, 1, 2, tzinfo=timezone.utc)
            return state.entity

        def read_capability(self, identity, version):
            assert (identity, version) == ("capability-a", "1")
            return state.capability

    @contextmanager
    def open_session(context, identity):
        state.calls += 1
        state.contexts.append(context)
        assert identity == "decision-a"
        yield state.session

    state.session = Session()
    state.open_session = open_session
    state.boundary = PassportQualificationBoundary(open_session)
    state.context = ExecutionContext(
        actor_id="user-a", actor_roles=frozenset({"reader"}), tenant_id="tenant-a"
    )
    state.read = lambda: state.boundary.read({"decision_id": "decision-a"}, state.context)
    state.repin = lambda: reference.update(record_version=passport_binding_digest(binding))
    return state


def test_linked_workorder_asset_view_is_detached_and_does_not_grant_authority(composition):
    c = composition
    result = c.read()
    assert result["scope"] == "REFERENCE_HOST_ONLY"
    assert result["entity_passport"]["subject"]["id"] == "asset-a"
    assert result["decision_record"]["origin"]["subject"]["id"] == "workorder-a"
    assert result["execution_authority"] == "NONE"
    assert c.calls == 1 and c.reads == 2 and c.contexts[0] == c.context
    assert c.contexts[0] is not c.context
    c.entity["subject"]["properties"]["pressure"] = 999
    assert result["entity_passport"]["subject"]["properties"]["pressure"] == 3.4


@pytest.mark.parametrize("extra", ["tenant_id", "actor_id", "roles", "qualified", "source_rights"])
def test_identity_and_authority_in_request_rejected_before_session(composition, extra):
    c = composition
    with pytest.raises(PassportUnavailable, match="^passport_unavailable$"):
        c.boundary.read({"decision_id": "decision-a", extra: "private-value"}, c.context)
    assert c.calls == 0


@pytest.mark.parametrize("value", ["", " ", "a\nb", "x" * 513, 8, True, None])
def test_bad_identity_and_forged_model_revalidated(composition, value):
    c = composition
    forged = PassportReadRequest.model_construct(decision_id=value)
    with pytest.raises(PassportUnavailable):
        c.boundary.read(forged, c.context)
    assert c.calls == 0


@pytest.mark.parametrize(
    "mutation",
    [
        "tenant",
        "hash",
        "subject",
        "duplicate",
        "missing",
        "entity_version",
        "entity_time",
        "binding_extra",
    ],
)
def test_incoherent_or_unbound_artifacts_fail_closed(composition, mutation):
    c = composition
    envelope = c.record["evidence"][0]
    if mutation == "tenant":
        envelope["reference"]["partition"] = "tenant-b"
    elif mutation == "hash":
        envelope["reference"]["record_version"] = "0" * 64
    elif mutation == "subject":
        c.record["origin"]["subject"] = {"id": "unrelated", "type": "WorkOrder"}
    elif mutation == "duplicate":
        c.record["evidence"].append(deepcopy(envelope))
    elif mutation == "missing":
        c.record["evidence"].clear()
    elif mutation == "entity_version":
        c.entity["subject"]["version"] = 3
    elif mutation == "entity_time":
        c.entity["known_at"] = "2026-02-02T00:00:00+00:00"
    else:
        envelope["evidence"]["qualified"] = True
        c.repin()
    with pytest.raises(PassportUnavailable):
        c.read()


@pytest.mark.parametrize(
    "field,value",
    [
        ("registry_maturity", "QUALIFIED"),
        ("assurance_evidence_ids", ["replacement"]),
        ("execution_authority", "ACT"),
    ],
)
def test_same_version_capability_drift_since_capture_is_rejected(composition, field, value):
    c = composition
    c.capability[field] = value
    with pytest.raises(PassportUnavailable):
        c.read()


def test_revision_change_rejects_otherwise_identical_projection(composition):
    c = composition
    revisions = iter(["1", "2"])
    c.session.revision = lambda: next(revisions)
    with pytest.raises(PassportUnavailable):
        c.read()


def test_projection_drift_detected_even_with_broken_host_revision(composition):
    c = composition
    original = c.session.read_entity
    calls = 0

    def changed(*args):
        nonlocal calls
        result = deepcopy(original(*args))
        calls += 1
        result["subject"]["properties"]["pressure"] = calls
        return result

    c.session.read_entity = changed
    with pytest.raises(PassportUnavailable):
        c.read()


def test_oversize_and_nonfinite_values_withheld(composition):
    c = composition
    c.entity["subject"]["properties"]["pressure"] = float("nan")
    with pytest.raises(PassportUnavailable):
        c.read()
    c.entity["subject"]["properties"]["pressure"] = "x" * 262_145
    with pytest.raises(PassportUnavailable):
        c.read()


def test_host_failure_is_uniform_and_releases_slot(composition):
    c = composition
    original = c.session.read_decision
    c.session.read_decision = lambda _: (_ for _ in ()).throw(RuntimeError("secret-source"))
    for _ in range(5):
        with pytest.raises(PassportUnavailable) as raised:
            c.read()
        assert str(raised.value) == "passport_unavailable"
    c.session.read_decision = original
    assert c.read()["execution_authority"] == "NONE"


def test_actor_limit_denies_before_opening_session(composition):
    c = composition
    c.boundary = PassportQualificationBoundary(c.open_session, max_requests_per_actor=1)
    c.read()
    with pytest.raises(PassportUnavailable):
        c.read()
    assert c.calls == 1


@pytest.mark.parametrize(
    "options",
    [
        {"max_concurrent": 0},
        {"max_response_bytes": -1},
        {"max_requests_per_actor": True},
        {"max_requests_total": 1.5},
    ],
)
def test_invalid_host_admission_configuration_fails_at_construction(composition, options):
    with pytest.raises(ValueError, match="Positive host-bound limits"):
        PassportQualificationBoundary(composition.open_session, **options)
    assert composition.calls == 0


def test_missing_session_factory_cannot_construct_boundary():
    with pytest.raises(ValueError, match="session factory required"):
        PassportQualificationBoundary(None)


@pytest.mark.parametrize(
    "changes",
    [
        {"actor_id": " "},
        {"tenant_id": None},
        {"actor_roles": frozenset()},
        {"actor_roles": frozenset({" "})},
    ],
)
def test_incomplete_authenticated_host_context_never_opens_session(composition, changes):
    c = composition
    with pytest.raises(PassportUnavailable):
        c.boundary.read({"decision_id": "decision-a"}, c.context.model_copy(update=changes))
    assert c.calls == 0


@pytest.mark.parametrize("revision", [None, 1, "", " ", "x" * 513])
def test_missing_or_unbounded_revision_blocks_before_any_artifact_read(composition, revision):
    c = composition
    c.revision = revision
    with pytest.raises(PassportUnavailable):
        c.read()
    assert c.calls == 1 and c.reads == 0


@pytest.mark.parametrize(
    "mutation",
    [
        "record_not_object",
        "record_missing_cutoff",
        "origin_not_object",
        "origin_wrong_identity",
        "envelope_not_object",
        "envelope_missing_reference",
        "reference_not_object",
        "payload_not_object",
    ],
)
def test_malformed_trusted_reader_output_is_withheld(composition, mutation):
    c = composition
    if mutation == "record_not_object":
        c.record = []
    elif mutation == "record_missing_cutoff":
        c.record.pop("knowledge_cutoff")
    elif mutation == "origin_not_object":
        c.record["origin"] = "private-origin"
    elif mutation == "origin_wrong_identity":
        c.record["origin"]["id"] = "another-decision"
    elif mutation == "envelope_not_object":
        c.record["evidence"] = ["private-source"]
    elif mutation == "envelope_missing_reference":
        c.record["evidence"][0].pop("reference")
    elif mutation == "reference_not_object":
        c.record["evidence"][0]["reference"] = "private-source"
    else:
        c.record["evidence"][0]["evidence"] = []
    with pytest.raises(PassportUnavailable, match="^passport_unavailable$"):
        c.read()


@pytest.mark.parametrize("cutoff", [None, 7, "x" * 65, "2026-01-02T00:00:00"])
def test_missing_naive_or_unbounded_knowledge_cutoff_is_not_interpreted(composition, cutoff):
    c = composition
    c.record["knowledge_cutoff"] = cutoff
    with pytest.raises(PassportUnavailable):
        c.read()


def test_future_knowledge_cannot_enter_historical_decision_projection(composition):
    c = composition
    c.record["knowledge_cutoff"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    with pytest.raises(PassportUnavailable):
        c.read()


@pytest.mark.parametrize("valid_at", ["2026-01-01T00:00:00", "2026-01-01T00:00:00+03:00"])
def test_binding_requires_unambiguous_utc_valid_time_even_with_matching_digest(
    composition, valid_at
):
    c = composition
    c.record["evidence"][0]["evidence"]["valid_at"] = valid_at
    c.repin()
    with pytest.raises(PassportUnavailable):
        c.read()


def test_global_and_actor_admission_budgets_reset_after_window(composition, monkeypatch):
    import cepio.passport_qualification as module

    c = composition
    now = [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    c.boundary = PassportQualificationBoundary(
        c.open_session, max_requests_per_actor=1, max_requests_total=2
    )
    c.read()
    with pytest.raises(PassportUnavailable):
        c.read()
    c.boundary.read({"decision_id": "decision-a"}, c.context.model_copy(update={"actor_id": "b"}))
    with pytest.raises(PassportUnavailable):
        c.boundary.read(
            {"decision_id": "decision-a"}, c.context.model_copy(update={"actor_id": "c"})
        )
    assert c.calls == 2
    now[0] += 60.0
    assert c.read()["execution_authority"] == "NONE"
    assert c.calls == 3


def test_concurrency_saturation_fails_without_second_session_then_recovers(composition):
    c = composition
    entered, release = Event(), Event()

    @contextmanager
    def held_session(context, identity):
        with c.open_session(context, identity) as session:
            entered.set()
            if not release.wait(timeout=5):
                pytest.fail("Host test session was not released")
            yield session

    c.boundary = PassportQualificationBoundary(held_session, max_concurrent=1)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(c.read)
        try:
            assert entered.wait(timeout=5)
            with pytest.raises(PassportUnavailable):
                c.read()
            assert c.calls == 1
        finally:
            release.set()
        assert first.result(timeout=5)["execution_authority"] == "NONE"
    assert c.read()["execution_authority"] == "NONE"
    assert c.calls == 2
