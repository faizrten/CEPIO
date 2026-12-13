"""Owner-scoped Decision Passport outcome addendum; no new native Decision.

The original Decision and its exact evidence remain in cepio.passports. This
development-only journal records *user-authored, unverified* follow-up claims.
A digest chain detects accidental or untrusted record edits, not forgery by an
administrator controlling the SQLite store, and grants no source attestation.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

_SHA256 = r"^[0-9a-f]{64}$"
_SCHEMA = "cepio.decision-outcome-addendum/0.1"
_MAX_EVENTS = 100


class Contract(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        revalidate_instances="always",
    )


def _canonical_uuid(value: str) -> bool:
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


class DecisionOutcomeAnchor(Contract):
    """Server-selected, immutable linkage to one authorized work revision."""

    schema_version: Literal["cepio.decision-outcome-anchor/0.1"] = (
        "cepio.decision-outcome-anchor/0.1"
    )
    passport_id: str
    tenant_id: str = Field(min_length=1, max_length=128)
    owner_id: str = Field(min_length=1, max_length=128)
    work_id: str = Field(min_length=1, max_length=128)
    work_revision: int = Field(ge=1)
    objective_plan_id: str = Field(min_length=1, max_length=128)
    objective_plan_revision: int = Field(ge=1)
    objective_projection_sha256: str = Field(pattern=_SHA256)
    performance_contract_id: str = Field(min_length=1, max_length=128)
    performance_contract_version: str = Field(min_length=1, max_length=128)
    objective_id: str = Field(min_length=1, max_length=128)
    kpi_id: str = Field(min_length=1, max_length=128)
    source_case_ref: str | None = Field(default=None, max_length=256)
    source_assessment_ref: str | None = Field(default=None, max_length=128)
    original_decision_id: str | None = Field(default=None, max_length=128)
    original_decision_origin_sha256: str | None = Field(default=None, pattern=_SHA256)
    created_at: AwareDatetime

    @model_validator(mode="after")
    def reference_integrity(self) -> "DecisionOutcomeAnchor":
        if not _canonical_uuid(self.passport_id):
            raise ValueError("canonical passport UUID required")
        if (self.source_case_ref is None) != (self.source_assessment_ref is None):
            raise ValueError("case and assessment must be an exact pair")
        if (self.original_decision_id is None) != (self.original_decision_origin_sha256 is None):
            raise ValueError("original Decision ID and origin hash must be paired")
        return self


class StatedMeasure(Contract):
    """A stated value, not a source-verified actual or attributed improvement."""

    kind: Literal["baseline_stated", "forecast_stated", "observed_stated"]
    dimension: Literal[
        "safety",
        "asset_integrity",
        "environment",
        "workforce",
        "customers",
        "financial",
        "resilience",
        "other",
    ]
    metric_id: str = Field(min_length=1, max_length=128)
    value: float
    unit: str = Field(min_length=1, max_length=64)
    period_start: AwareDatetime
    period_end: AwareDatetime
    stated_reference: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def valid_period(self) -> "StatedMeasure":
        if self.period_start >= self.period_end:
            raise ValueError("measurement window must be positive")
        return self


class DecisionOutcomeClaim(Contract):
    """Only a professional's notes; recording is never approval or execution."""

    kind: Literal[
        "assumption_noted",
        "alternative_compared",
        "human_intent_noted",
        "outcome_observed_unverified",
        "correction_noted",
    ]
    note: str = Field(min_length=1, max_length=1000)
    measurement: StatedMeasure | None = None
    related_sequence: int | None = Field(default=None, ge=1)
    unverified_evidence_refs: tuple[str, ...] = Field(default=(), max_length=12)
    origin: Literal["USER_AUTHORED_UNVERIFIED"] = "USER_AUTHORED_UNVERIFIED"
    action_authority: Literal[False] = False
    approved_decision: Literal[False] = False
    verified_outcome: Literal[False] = False

    @model_validator(mode="after")
    def valid_claim(self) -> "DecisionOutcomeClaim":
        if not self.note.strip():
            raise ValueError("a meaningful note is required")
        if self.kind == "outcome_observed_unverified":
            if self.measurement is None or self.measurement.kind != "observed_stated":
                raise ValueError("an observed outcome needs an observed, unverified value")
        elif self.measurement is not None and self.measurement.kind == "observed_stated":
            raise ValueError("observations require a distinct outcome-observation entry")
        if (self.kind == "correction_noted") != (self.related_sequence is not None):
            raise ValueError("a correction must identify one existing entry")
        if any(not ref.strip() or len(ref) > 256 for ref in self.unverified_evidence_refs):
            raise ValueError("unverified reference is invalid")
        if len(set(self.unverified_evidence_refs)) != len(self.unverified_evidence_refs):
            raise ValueError("unverified references must be distinct")
        return self


class DecisionOutcomeEntry(Contract):
    sequence: int = Field(ge=1, le=_MAX_EVENTS)
    request_id: str
    actor_id: str = Field(min_length=1, max_length=128)
    recorded_at: AwareDatetime
    claim: DecisionOutcomeClaim
    previous_sha256: str = Field(pattern=_SHA256)
    entry_sha256: str = Field(pattern=_SHA256)


def _digest(payload: object) -> str:
    """Content equality only. Not a signature, attestation or audit trust root."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    return sha256(raw).hexdigest()


def _anchor_head(anchor: DecisionOutcomeAnchor) -> str:
    return _digest(
        {
            "schema": _SCHEMA,
            "origin": anchor.model_dump(mode="json"),
        }
    )


def _entry_head(entry: DecisionOutcomeEntry) -> str:
    return _digest(entry.model_dump(mode="json", exclude={"entry_sha256"}))


class DecisionOutcomeLedger(Contract):
    """Exact saved journal; an old event cannot be rewritten unnoticed."""

    schema_version: Literal["cepio.decision-outcome-addendum/0.1"] = (
        "cepio.decision-outcome-addendum/0.1"
    )
    anchor: DecisionOutcomeAnchor
    revision: int = Field(ge=0, le=_MAX_EVENTS)
    events: tuple[DecisionOutcomeEntry, ...] = Field(max_length=_MAX_EVENTS)
    head_sha256: str = Field(pattern=_SHA256)
    qualification: Literal["USER_AUTHORED_UNVERIFIED"] = "USER_AUTHORED_UNVERIFIED"
    decision_approval: Literal["not_established"] = "not_established"
    source_attestation: Literal["not_established"] = "not_established"
    operational_authority: Literal[False] = False
    external_action_executed: Literal[False] = False
    outcome_verified: Literal[False] = False

    @model_validator(mode="after")
    def exact_history(self) -> "DecisionOutcomeLedger":
        if self.revision != len(self.events):
            raise ValueError("passport revision and event count differ")
        previous = _anchor_head(self.anchor)
        observed_requests: set[str] = set()
        previous_time: datetime = self.anchor.created_at
        for sequence, event in enumerate(self.events, start=1):
            if (
                event.sequence != sequence
                or event.actor_id != self.anchor.owner_id
                or event.previous_sha256 != previous
                or not _canonical_uuid(event.request_id)
                or event.request_id in observed_requests
                or event.recorded_at < previous_time
                or event.claim.kind == "correction_noted"
                and (
                    event.claim.related_sequence is None or event.claim.related_sequence >= sequence
                )
            ):
                raise ValueError("passport event history or correction link integrity failed")
            if _entry_head(event) != event.entry_sha256:
                raise ValueError("passport event content integrity failed")
            observed_requests.add(event.request_id)
            previous_time = event.recorded_at
            previous = event.entry_sha256
        if previous != self.head_sha256:
            raise ValueError("passport journal head integrity failed")
        return self


def new_outcome_ledger(anchor: DecisionOutcomeAnchor) -> DecisionOutcomeLedger:
    if not isinstance(anchor, DecisionOutcomeAnchor):
        raise TypeError("trusted host-selected outcome anchor required")
    # Copied/constructed model instances have not necessarily passed validation.
    anchor = DecisionOutcomeAnchor.model_validate(anchor)
    return DecisionOutcomeLedger(
        anchor=anchor,
        revision=0,
        events=(),
        head_sha256=_anchor_head(anchor),
    )


def append_outcome_claim(
    ledger: DecisionOutcomeLedger,
    *,
    claim: DecisionOutcomeClaim,
    request_id: str,
    actor_id: str,
    expected_revision: int,
    recorded_at: datetime,
) -> DecisionOutcomeLedger:
    """Pure compare-and-append; caller MUST authorize before replay or write."""
    if not isinstance(ledger, DecisionOutcomeLedger):
        raise TypeError("persisted Decision Outcome Ledger required")
    # model_copy(update=...) bypasses Pydantic validators; recheck all saved bytes.
    ledger = DecisionOutcomeLedger.model_validate_json(ledger.model_dump_json())
    if not isinstance(claim, DecisionOutcomeClaim):
        raise TypeError("strict unverified claim required")
    claim = DecisionOutcomeClaim.model_validate(claim)
    if not isinstance(actor_id, str) or actor_id != ledger.anchor.owner_id:
        raise PermissionError("passport owner identity does not match")
    if not _canonical_uuid(request_id):
        raise ValueError("canonical idempotency UUID required")
    for entry in ledger.events:
        if entry.request_id == request_id:
            if entry.claim == claim:
                return ledger
            raise ValueError("request ID already used for another claim")
    if type(expected_revision) is not int or expected_revision != ledger.revision:
        raise ValueError("passport revision conflict")
    if ledger.revision >= _MAX_EVENTS:
        raise ValueError("passport journal capacity exceeded")
    if (
        not isinstance(recorded_at, datetime)
        or recorded_at.tzinfo is None
        or recorded_at.utcoffset() is None
    ):
        raise ValueError("host timestamp must be timezone aware")
    if recorded_at < (ledger.events[-1].recorded_at if ledger.events else ledger.anchor.created_at):
        raise ValueError("passport time cannot precede an existing record")
    if claim.kind == "correction_noted" and (
        claim.related_sequence is None or claim.related_sequence > ledger.revision
    ):
        raise ValueError("correction target is not in the existing journal")
    draft = DecisionOutcomeEntry(
        sequence=ledger.revision + 1,
        request_id=request_id,
        actor_id=actor_id,
        recorded_at=recorded_at,
        claim=claim,
        previous_sha256=ledger.head_sha256,
        entry_sha256="0" * 64,
    )
    entry = draft.model_copy(update={"entry_sha256": _entry_head(draft)})
    return DecisionOutcomeLedger(
        anchor=ledger.anchor,
        revision=ledger.revision + 1,
        events=(*ledger.events, entry),
        head_sha256=entry.entry_sha256,
    )
