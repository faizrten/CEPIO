"""Outcome addenda cannot turn forecasts or notes into an approved Decision."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from cepio.passports.decision_outcome_addendum import (
    DecisionOutcomeAnchor,
    DecisionOutcomeClaim,
    DecisionOutcomeLedger,
    StatedMeasure,
    append_outcome_claim,
    new_outcome_ledger,
)

NOW = datetime(2026, 12, 13, 5, 0, tzinfo=UTC)
OWNER = "user-1"
TENANT = "tenant-1"


def origin(**updates):
    values = {
        "passport_id": str(uuid4()),
        "tenant_id": TENANT,
        "owner_id": OWNER,
        "work_id": "synthetic-work-1",
        "work_revision": 3,
        "objective_plan_id": "registered-plan-1",
        "objective_plan_revision": 2,
        "objective_projection_sha256": "a" * 64,
        "performance_contract_id": "contract",
        "performance_contract_version": "v1",
        "objective_id": "availability",
        "kpi_id": "utilization",
        "created_at": NOW,
    }
    values.update(updates)
    return DecisionOutcomeAnchor(**values)


def measure(kind, value):
    return StatedMeasure(
        kind=kind,
        dimension="financial",
        metric_id="synthetic-margin",
        value=value,
        unit="SAR",
        period_start=NOW,
        period_end=NOW + timedelta(days=30),
        stated_reference="USER_INPUT:statement",
    )


def claim(kind="assumption_noted", **values):
    return DecisionOutcomeClaim(
        kind=kind,
        note="Synthetic management review note, not an approval",
        **values,
    )


def add(journal, item, at=NOW + timedelta(minutes=1), **kw):
    return append_outcome_claim(
        journal,
        claim=item,
        request_id=kw.get("request_id", str(uuid4())),
        actor_id=kw.get("actor_id", OWNER),
        expected_revision=kw.get("expected_revision", journal.revision),
        recorded_at=at,
    )


def test_baseline_forecast_observation_and_human_note_are_separate():
    journal = new_outcome_ledger(origin())
    assert journal.revision == 0
    baseline = add(journal, claim(measurement=measure("baseline_stated", 100)))
    forecast = add(
        baseline,
        claim(kind="alternative_compared", measurement=measure("forecast_stated", 110)),
        at=NOW + timedelta(minutes=2),
    )
    human = add(
        forecast,
        claim("human_intent_noted"),
        at=NOW + timedelta(minutes=3),
    )
    observed = add(
        human,
        claim("outcome_observed_unverified", measurement=measure("observed_stated", 105)),
        at=NOW + timedelta(minutes=4),
    )
    assert observed.revision == 4
    assert [event.claim.kind for event in observed.events] == [
        "assumption_noted",
        "alternative_compared",
        "human_intent_noted",
        "outcome_observed_unverified",
    ]
    assert observed.head_sha256 != forecast.head_sha256
    assert observed.outcome_verified is False
    assert observed.operational_authority is False
    assert observed.external_action_executed is False
    assert observed.decision_approval == "not_established"
    assert observed.source_attestation == "not_established"
    assert DecisionOutcomeLedger.model_validate_json(observed.model_dump_json()) == observed


def test_stable_request_id_replays_same_entry_without_a_second_append():
    journal = new_outcome_ledger(origin())
    item = claim()
    key = str(uuid4())
    saved = add(journal, item, request_id=key)
    replay = add(saved, item, request_id=key, expected_revision=0)
    assert replay == saved
    with pytest.raises(ValueError, match="another claim"):
        add(saved, claim("alternative_compared"), request_id=key)
    with pytest.raises(ValueError, match="revision conflict"):
        add(saved, item, expected_revision=0)


def test_chain_detects_record_or_origin_edits():
    saved = add(new_outcome_ledger(origin()), claim())
    wrong_entry = saved.events[0].model_copy(update={"claim": claim("alternative_compared")})
    altered = saved.model_copy(update={"events": (wrong_entry,)})
    with pytest.raises(ValidationError, match="integrity"):
        DecisionOutcomeLedger.model_validate_json(altered.model_dump_json())
    altered_origin = saved.model_copy(
        update={"anchor": saved.anchor.model_copy(update={"kpi_id": "revised"})}
    )
    with pytest.raises(ValidationError, match="integrity"):
        DecisionOutcomeLedger.model_validate_json(altered_origin.model_dump_json())


def test_actor_scope_and_revision_cannot_be_retroactively_changed():
    saved = new_outcome_ledger(origin())
    with pytest.raises(PermissionError):
        add(saved, claim(), actor_id="different-owner")
    with pytest.raises(ValueError, match="canonical"):
        add(saved, claim(), request_id="not-a-uuid")
    with pytest.raises(ValueError, match="passport time"):
        add(saved, claim(), at=NOW - timedelta(seconds=1))
    with pytest.raises(ValueError, match="revision"):
        add(saved, claim(), expected_revision=1)


def test_correction_is_additive_and_points_to_an_existing_event():
    first = add(new_outcome_ledger(origin()), claim())
    correction = claim(
        "correction_noted",
        related_sequence=1,
    )
    corrected = add(first, correction, at=NOW + timedelta(minutes=2))
    assert corrected.events[0] == first.events[0]
    assert corrected.events[1].claim.related_sequence == 1
    with pytest.raises(ValueError, match="correction target"):
        add(
            corrected,
            claim("correction_noted", related_sequence=10),
            at=NOW + timedelta(minutes=3),
        )


def test_rejects_approval_forgery_and_fake_verified_realization():
    with pytest.raises(ValidationError):
        DecisionOutcomeClaim(
            kind="outcome_observed_unverified",
            note="No model can verify its own outcome",
            verified_outcome=True,
            measurement=measure("observed_stated", 300),
        )
    with pytest.raises(ValidationError):
        DecisionOutcomeClaim(
            kind="human_intent_noted",
            note="Approval asserted by an AI agent",
            approved_decision=True,
        )
    with pytest.raises(ValidationError):
        DecisionOutcomeLedger.model_validate(
            {
                **new_outcome_ledger(origin()).model_dump(),
                "operational_authority": True,
            }
        )
    with pytest.raises(ValidationError):
        DecisionOutcomeClaim(
            kind="human_intent_noted",
            note="An invented industrial action",
            external_action_executed=True,
        )


def test_claim_types_cannot_launder_observed_values_as_forecasts():
    with pytest.raises(ValidationError, match="observed"):
        claim(
            "outcome_observed_unverified",
            measurement=measure("forecast_stated", 999),
        )
    with pytest.raises(ValidationError, match="distinct"):
        claim(
            "alternative_compared",
            measurement=measure("observed_stated", 999),
        )
    with pytest.raises(ValidationError):
        measure("forecast_stated", float("nan"))


def test_unpaired_original_decision_and_case_assessment_are_invalid():
    with pytest.raises(ValidationError, match="paired"):
        origin(original_decision_id="claimed-decision")
    with pytest.raises(ValidationError, match="exact pair"):
        origin(source_case_ref="case-only")
    valid = origin(
        source_case_ref="synthetic:case",
        source_assessment_ref="synthetic:revision",
        original_decision_id="original-decision",
        original_decision_origin_sha256="b" * 64,
    )
    assert valid.original_decision_id == "original-decision"
    assert new_outcome_ledger(valid).source_attestation == "not_established"


@pytest.mark.parametrize("factory", ["copy", "construct"])
@pytest.mark.parametrize(
    "updates",
    [
        {"approved_decision": True},
        {"action_authority": True},
        {"verified_outcome": True},
        {"origin": "SOURCE_ATTESTED"},
        {"kind": "approved_decision"},
        {"note": " "},
        {"related_sequence": 1},
    ],
)
def test_append_revalidates_programmatically_created_claims(factory, updates):
    valid = claim()
    if factory == "copy":
        candidate = valid.model_copy(update=updates)
    else:
        candidate = DecisionOutcomeClaim.model_construct(**(valid.model_dump() | updates))
    original = new_outcome_ledger(origin())
    with pytest.raises(ValidationError):
        add(original, candidate)
    assert original.revision == 0


@pytest.mark.parametrize("factory", ["copy", "construct"])
@pytest.mark.parametrize(
    "updates",
    [
        {"schema_version": "other"},
        {"work_revision": 0},
        {"objective_plan_revision": True},
        {"tenant_id": ""},
        {"objective_projection_sha256": "invalid"},
        {"created_at": NOW.replace(tzinfo=None)},
        {"passport_id": "not-a-uuid"},
        {"source_case_ref": "unpaired"},
    ],
)
def test_creation_revalidates_programmatically_created_anchors(factory, updates):
    valid = origin()
    if factory == "copy":
        candidate = valid.model_copy(update=updates)
    else:
        candidate = DecisionOutcomeAnchor.model_construct(**(valid.model_dump() | updates))
    with pytest.raises(ValidationError):
        new_outcome_ledger(candidate)


@pytest.mark.parametrize(
    "updates",
    [
        {"value": float("inf")},
        {"period_end": NOW},
        {"kind": "verified_actual"},
        {"unit": ""},
    ],
)
def test_nested_measure_is_revalidated_before_append(updates):
    invalid = measure("forecast_stated", 100).model_copy(update=updates)
    candidate = claim("alternative_compared").model_copy(update={"measurement": invalid})
    with pytest.raises(ValidationError):
        add(new_outcome_ledger(origin()), candidate)


@pytest.mark.parametrize(
    "updates",
    [
        {"outcome_verified": True},
        {"operational_authority": True},
        {"external_action_executed": True},
        {"decision_approval": "approved"},
        {"source_attestation": "verified"},
        {"revision": 1},
        {"head_sha256": "0" * 64},
    ],
)
def test_append_revalidates_saved_ledger_and_preserves_claim_boundaries(updates):
    candidate = new_outcome_ledger(origin()).model_copy(update=updates)
    with pytest.raises(ValidationError):
        add(candidate, claim())


def test_direct_validation_rechecks_nested_instances_and_retry_claims():
    valid = claim()
    invalid = valid.model_copy(update={"approved_decision": True})
    with pytest.raises(ValidationError):
        DecisionOutcomeClaim.model_validate(invalid)
    key = str(uuid4())
    saved = add(new_outcome_ledger(origin()), valid, request_id=key)
    with pytest.raises(ValidationError):
        add(saved, invalid, request_id=key, expected_revision=0)
    assert saved.events[0].claim.approved_decision is False


@pytest.mark.parametrize(
    "updates",
    [
        {"note": "\t "},
        {"unverified_evidence_refs": ("same", "same")},
        {"unverified_evidence_refs": (" ",)},
        {"unverified_evidence_refs": ("x" * 257,)},
        {"kind": "correction_noted"},
        {"kind": "outcome_observed_unverified"},
    ],
)
def test_invalid_notes_references_and_missing_observation_are_rejected(updates):
    with pytest.raises(ValidationError):
        DecisionOutcomeClaim.model_validate(claim().model_dump() | updates)


def test_unvalidated_containers_and_host_timestamp_are_rejected():
    valid = new_outcome_ledger(origin())
    with pytest.raises(TypeError, match="anchor"):
        new_outcome_ledger(valid.anchor.model_dump())
    with pytest.raises(TypeError, match="Ledger"):
        append_outcome_claim(
            valid.model_dump(),
            claim=claim(),
            request_id=str(uuid4()),
            actor_id=OWNER,
            expected_revision=0,
            recorded_at=NOW,
        )
    with pytest.raises(TypeError, match="claim"):
        add(valid, claim().model_dump())
    with pytest.raises(ValueError, match="timezone aware"):
        add(valid, claim(), at=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="timezone aware"):
        add(valid, claim(), at="2026-12-13")
    with pytest.raises(ValueError, match="revision"):
        add(valid, claim(), expected_revision=False)


@pytest.mark.parametrize("value", ["not-a-uuid", "123456781234123412341234567890ab", 123])
def test_request_identifiers_have_a_stable_canonical_error(value):
    with pytest.raises(ValueError, match="canonical idempotency UUID"):
        add(new_outcome_ledger(origin()), claim(), request_id=value)


def test_passport_identifier_must_use_canonical_form():
    with pytest.raises(ValidationError, match="canonical passport UUID"):
        origin(passport_id="12345678-1234-1234-1234-1234567890AB")


def test_journal_capacity_rejects_new_entries_but_allows_exact_replay():
    saved = new_outcome_ledger(origin())
    first_request = str(uuid4())
    item = claim()
    for sequence in range(100):
        saved = add(
            saved,
            item,
            at=NOW + timedelta(minutes=sequence + 1),
            request_id=first_request if sequence == 0 else str(uuid4()),
        )
    with pytest.raises(ValueError, match="capacity"):
        add(saved, item, at=NOW + timedelta(minutes=101))
    assert add(saved, item, request_id=first_request, expected_revision=0) == saved
    assert saved.revision == 100
