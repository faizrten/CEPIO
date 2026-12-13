"""Read-only objective-integrity screening over an existing Performance Contract.

A trusted host resolves the contract, source rights and evidence. This module
does not attest a source, qualify a Decision, or grant operational authority.
No projected KPI gain compensates for violating a mandatory requirement.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .performance_contract import (
    ContributionRelation,
    PerformanceContract,
    PerformanceNodeKind,
)

SCHEMA_VERSION: Literal["cepio.objective-integrity/0.1"] = "cepio.objective-integrity/0.1"

# Conservative, cross-domain disclosure baseline. An industrial host may
# provide stronger requirements, but cannot hide a baseline impact simply by
# omitting it from a request. Explicit non-applicability needs a reviewed basis.
REQUIRED_IMPACT_DIMENSIONS: tuple[str, ...] = (
    "safety",
    "asset_integrity",
    "environment",
    "workforce",
    "customers",
    "financial",
    "resilience",
)


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


class RequirementFinding(_Contract):
    node_id: str = Field(min_length=1)
    status: Literal["satisfied", "violated", "unknown"]
    evidence_refs: tuple[str, ...] = ()

    @model_validator(mode="after")
    def check_refs(self) -> "RequirementFinding":
        if len(set(self.evidence_refs)) != len(self.evidence_refs):
            raise ValueError("evidence references must be distinct")
        if any(not ref.strip() for ref in self.evidence_refs):
            raise ValueError("evidence references must be nonblank")
        return self


class ImpactFinding(_Contract):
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
    direction: Literal["improved", "unchanged", "worsened", "unknown", "not_applicable"]
    evidence_refs: tuple[str, ...] = ()
    rationale: str | None = None

    @model_validator(mode="after")
    def validate_evidence(self) -> "ImpactFinding":
        if len(set(self.evidence_refs)) != len(self.evidence_refs):
            raise ValueError("impact evidence references must be distinct")
        if any(not reference.strip() for reference in self.evidence_refs):
            raise ValueError("impact evidence references must be nonblank")
        if self.direction == "not_applicable" and (
            not self.rationale or not self.rationale.strip()
        ):
            raise ValueError("non-applicable impact needs a recorded rationale")
        return self


class ProjectedOption(_Contract):
    option_id: str = Field(min_length=1)
    forecast_kpi_value: float | None = None
    metric_comparability: Literal["comparable", "changed_definition", "unknown"]
    requirement_findings: tuple[RequirementFinding, ...] = ()
    impacts: tuple[ImpactFinding, ...] = ()

    @model_validator(mode="after")
    def unique_findings(self) -> "ProjectedOption":
        for ids in (
            [finding.node_id for finding in self.requirement_findings],
            [impact.dimension for impact in self.impacts],
        ):
            if len(ids) != len(set(ids)):
                raise ValueError("duplicate requirement or impact finding")
        return self


class IntegrityOptionReview(_Contract):
    option_id: str
    disposition: Literal["excluded", "unresolved", "tradeoff_review", "review_candidate"]
    reasons: tuple[str, ...]
    missing_requirements: tuple[str, ...]
    adverse_dimensions: tuple[str, ...]
    missing_impact_dimensions: tuple[str, ...] = ()
    qualified_decision: Literal[False] = False
    operational_authority: Literal[False] = False
    verified_outcome: Literal[False] = False


class ObjectiveIntegrityReview(_Contract):
    schema_version: Literal["cepio.objective-integrity/0.1"] = SCHEMA_VERSION
    contract_id: str
    contract_version: str
    objective_id: str
    kpi_id: str
    requirement_node_ids: tuple[str, ...]
    required_impact_dimensions: tuple[str, ...] = REQUIRED_IMPACT_DIMENSIONS
    purpose_reference: str | None
    evidence_assurance: Literal["HOST_PROJECTION_NOT_SOURCE_ATTESTED"] = (
        "HOST_PROJECTION_NOT_SOURCE_ATTESTED"
    )
    options: tuple[IntegrityOptionReview, ...]
    qualified_decision: Literal[False] = False
    operational_authority: Literal[False] = False


def _applicable_guardrails(contract: PerformanceContract, subject_id: str) -> tuple[str, ...]:
    """Apply guardrails on the objective's scope and its ancestor scopes."""
    parents = {subject.id: subject.parent_id for subject in contract.subjects}
    scopes: set[str] = set()
    cursor: str | None = subject_id
    while cursor is not None:
        scopes.add(cursor)
        cursor = parents[cursor]
    return tuple(
        sorted(
            node.id
            for node in contract.nodes
            if node.kind == PerformanceNodeKind.guardrail and node.scope_subject_id in scopes
        )
    )


def assess_objective_integrity(
    contract: PerformanceContract,
    *,
    objective_id: str,
    kpi_id: str,
    purpose_reference: str | None,
    options: tuple[ProjectedOption, ...],
) -> ObjectiveIntegrityReview:
    """Screen projections without choosing, authorizing, or executing decisions.

    The caller must be a trusted host that selects an actor-authorized contract
    and independently validates findings against permitted source evidence.
    Arbitrary user input is not an attestation. Even review_candidate remains
    only a preflight result, not a qualified industrial decision.
    """
    if not isinstance(contract, PerformanceContract):
        raise TypeError("a validated Performance Contract is required")
    nodes = {node.id: node for node in contract.nodes}
    if (
        objective_id not in nodes
        or nodes[objective_id].kind != PerformanceNodeKind.objective
        or kpi_id not in nodes
        or nodes[kpi_id].kind != PerformanceNodeKind.kpi
    ):
        raise ValueError("objective and KPI must resolve to contract nodes")
    if not any(
        edge.source_node_id == kpi_id
        and edge.target_node_id == objective_id
        and edge.relation
        in (
            ContributionRelation.contributes_to,
            ContributionRelation.influences,
        )
        for edge in contract.contributions
    ):
        raise ValueError("KPI must contribute directly to the declared objective")
    if nodes[objective_id].scope_subject_id != nodes[kpi_id].scope_subject_id:
        raise ValueError("objective and KPI must share the evaluated scope")
    if not options or len({option.option_id for option in options}) != len(options):
        raise ValueError("distinct option projections are required")

    requirement_ids = _applicable_guardrails(contract, nodes[objective_id].scope_subject_id)
    result: list[IntegrityOptionReview] = []
    for option in options:
        findings = {finding.node_id: finding for finding in option.requirement_findings}
        if set(findings) - set(requirement_ids):
            raise ValueError("option has an unregistered or out-of-scope requirement")
        reasons: list[str] = []
        missing = tuple(
            sorted(
                node_id
                for node_id in requirement_ids
                if node_id not in findings
                or findings[node_id].status == "unknown"
                or (findings[node_id].status == "satisfied" and not findings[node_id].evidence_refs)
            )
        )
        violated = tuple(
            sorted(
                node_id
                for node_id in requirement_ids
                if node_id in findings and findings[node_id].status == "violated"
            )
        )
        if not requirement_ids:
            reasons.append("NO_REGISTERED_GUARDRAILS")
        if violated:
            reasons.append("MANDATORY_REQUIREMENT_VIOLATED")
        if missing:
            reasons.append("MANDATORY_REQUIREMENT_UNRESOLVED")
        if not purpose_reference or not purpose_reference.strip():
            reasons.append("PURPOSE_NOT_ESTABLISHED")
        if option.metric_comparability != "comparable":
            reasons.append("KPI_DEFINITION_NOT_COMPARABLE")
        if option.forecast_kpi_value is None:
            reasons.append("KPI_PROJECTION_MISSING")
        impacts = {impact.dimension: impact for impact in option.impacts}
        missing_impacts = tuple(
            dimension
            for dimension in REQUIRED_IMPACT_DIMENSIONS
            if dimension not in impacts
            or impacts[dimension].direction == "unknown"
            or not impacts[dimension].evidence_refs
        )
        if not option.impacts:
            reasons.append("STAKEHOLDER_IMPACTS_NOT_ASSESSED")
        if missing_impacts:
            reasons.append("IMPACT_COVERAGE_INCOMPLETE")
        adverse = tuple(
            sorted(impact.dimension for impact in option.impacts if impact.direction == "worsened")
        )
        disposition: Literal["excluded", "unresolved", "tradeoff_review", "review_candidate"]
        if violated:
            disposition = "excluded"
        elif reasons:
            disposition = "unresolved"
        elif adverse:
            disposition = "tradeoff_review"
        else:
            disposition = "review_candidate"
        result.append(
            IntegrityOptionReview(
                option_id=option.option_id,
                disposition=disposition,
                reasons=tuple(reasons),
                missing_requirements=missing,
                adverse_dimensions=adverse,
                missing_impact_dimensions=missing_impacts,
            )
        )
    return ObjectiveIntegrityReview(
        contract_id=contract.id,
        contract_version=contract.version,
        objective_id=objective_id,
        kpi_id=kpi_id,
        requirement_node_ids=requirement_ids,
        purpose_reference=purpose_reference,
        options=tuple(result),
    )
