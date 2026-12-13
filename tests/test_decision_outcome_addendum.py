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
    assert DecisionOutcomeLedger.model_validate_json(
        observed.model_dump_json()
    ) == observed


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
    wrong_entry = saved.events[0].model_copy(
        update={"claim": claim("alternative_compared")}
    )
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
        add(corrected, claim("correction_noted", related_sequence=10))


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
