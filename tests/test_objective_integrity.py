"""KPI optimization cannot override purpose, scope, and mandatory requirements."""

import pytest
from pydantic import ValidationError

from cepio.objective_integrity import (
    ImpactFinding,
    ProjectedOption,
    REQUIRED_IMPACT_DIMENSIONS,
    RequirementFinding,
    assess_objective_integrity,
)
from cepio.performance_contract import (
    PerformanceContract,
    PerformanceContribution,
    PerformanceNode,
    PerformanceSubject,
)


def contract():
    return PerformanceContract(
        id="synthetic-drilling-purpose",
        version="0.1",
        name="Reference only",
        layer="organization",
        organization_id="synthetic",
        subjects=[
            PerformanceSubject(id="company", kind="enterprise", name="Contractor"),
            PerformanceSubject(id="fleet", kind="business_unit", name="Fleet", parent_id="company"),
            PerformanceSubject(id="other", kind="business_unit", name="Other", parent_id="company"),
        ],
        nodes=[
            PerformanceNode(
                id="availability-objective",
                kind="objective",
                name="Availability",
                scope_subject_id="fleet",
            ),
            PerformanceNode(
                id="availability-kpi",
                kind="kpi",
                name="Fleet availability",
                scope_subject_id="fleet",
                unit="percent",
                definition="Same window and exclusion rules",
            ),
            PerformanceNode(id="safety", kind="guardrail", name="HSE", scope_subject_id="company"),
            PerformanceNode(
                id="integrity",
                kind="guardrail",
                name="Asset integrity",
                scope_subject_id="fleet",
            ),
            PerformanceNode(
                id="other-guardrail",
                kind="guardrail",
                name="Different division",
                scope_subject_id="other",
            ),
        ],
        contributions=[
            PerformanceContribution(
                source_node_id="availability-kpi",
                target_node_id="availability-objective",
                relation="contributes_to",
            )
        ],
    )


def full_impacts(*, missing=(), without_evidence=(), **changes):
    return tuple(
        ImpactFinding(
            dimension=dimension,
            direction=changes.get(dimension, "unchanged"),
            evidence_refs=()
            if dimension in without_evidence
            else ("synthetic:impact:" + dimension + ":v1",),
        )
        for dimension in REQUIRED_IMPACT_DIMENSIONS
        if dimension not in missing
    )


def option(
    option_id="planning",
    *,
    forecast=87.0,
    safety="satisfied",
    integrity="satisfied",
    metric="comparable",
    impacts=None,
):
    return ProjectedOption(
        option_id=option_id,
        forecast_kpi_value=forecast,
        metric_comparability=metric,
        requirement_findings=(
            RequirementFinding(
                node_id="safety",
                status=safety,
                evidence_refs=("policy:safety:v1",) if safety != "unknown" else (),
            ),
            RequirementFinding(
                node_id="integrity",
                status=integrity,
                evidence_refs=("maintenance:review:v2",) if integrity != "unknown" else (),
            ),
        ),
        impacts=impacts if impacts is not None else full_impacts(),
    )


def assess(*options, purpose="strategy:synthetic:v1", basis=None):
    return assess_objective_integrity(
        contract() if basis is None else basis,
        objective_id="availability-objective",
        kpi_id="availability-kpi",
        purpose_reference=purpose,
        options=tuple(options),
    )


def test_mandatory_violation_excludes_highest_forecast():
    result = assess(
        option("maintenance-deferral", forecast=95, integrity="violated"),
        option("planning", forecast=87),
    )
    assert result.requirement_node_ids == ("integrity", "safety")
    assert [review.disposition for review in result.options] == [
        "excluded",
        "review_candidate",
    ]
    assert "MANDATORY_REQUIREMENT_VIOLATED" in result.options[0].reasons
    assert result.options[0].operational_authority is False
    assert result.options[1].qualified_decision is False
    assert result.evidence_assurance == "HOST_PROJECTION_NOT_SOURCE_ATTESTED"


def test_unknown_missing_and_unreferenced_mandatory_evidence_fail_closed():
    unknown = option(integrity="unknown")
    missing = option().model_copy(
        update={
            "requirement_findings": (
                RequirementFinding(node_id="safety", status="satisfied", evidence_refs=("ref",)),
            )
        }
    )
    unproven = option().model_copy(
        update={
            "requirement_findings": (
                RequirementFinding(node_id="safety", status="satisfied"),
                RequirementFinding(node_id="integrity", status="satisfied", evidence_refs=("ref",)),
            )
        }
    )
    for candidate in (unknown, missing, unproven):
        result = assess(candidate).options[0]
        assert result.disposition == "unresolved"
        assert result.missing_requirements


def test_missing_purpose_changed_measure_and_unexamined_impacts():
    assert assess(option(), purpose=None).options[0].disposition == "unresolved"
    result = assess(option(metric="changed_definition")).options[0]
    assert "KPI_DEFINITION_NOT_COMPARABLE" in result.reasons
    assert assess(option(forecast=None)).options[0].disposition == "unresolved"
    assert assess(option(impacts=())).options[0].disposition == "unresolved"
    unknown = ImpactFinding(dimension="financial", direction="unknown")
    assert assess(option(impacts=(unknown,))).options[0].disposition == "unresolved"


def test_adverse_tradeoff_never_disappears_into_single_weighted_kpi():
    review = assess(
        option(impacts=full_impacts(resilience="worsened", financial="improved"))
    ).options[0]
    assert review.disposition == "tradeoff_review"
    assert review.adverse_dimensions == ("resilience",)
    assert review.missing_impact_dimensions == ()


def test_out_of_scope_requirement_and_unrelated_kpi_are_rejected():
    foreign = option().model_copy(
        update={
            "requirement_findings": (
                RequirementFinding(
                    node_id="other-guardrail",
                    status="satisfied",
                    evidence_refs=("unrelated",),
                ),
            )
        }
    )
    with pytest.raises(ValueError, match="out-of-scope"):
        assess(foreign)
    invalid = contract().model_copy(update={"contributions": ()})
    with pytest.raises(ValueError, match="directly"):
        assess(option(), basis=invalid)


def test_absent_corporate_guardrails_never_means_unconstrained_optimization():
    basis = contract().model_copy(
        update={"nodes": tuple(node for node in contract().nodes if node.kind != "guardrail")}
    )
    candidate = ProjectedOption(
        option_id="cheap",
        forecast_kpi_value=99,
        metric_comparability="comparable",
        impacts=(ImpactFinding(dimension="financial", direction="improved"),),
    )
    review = assess(candidate, basis=basis).options[0]
    assert review.disposition == "unresolved"
    assert "NO_REGISTERED_GUARDRAILS" in review.reasons


def test_contract_refuses_duplicates_nan_and_caller_authority_injection():
    with pytest.raises(ValidationError):
        ProjectedOption(
            option_id="invalid",
            forecast_kpi_value=float("nan"),
            metric_comparability="comparable",
        )
    with pytest.raises(ValidationError):
        ProjectedOption(
            option_id="invalid",
            metric_comparability="comparable",
            operational_authority=True,
        )
    with pytest.raises(ValueError, match="distinct"):
        assess(option("same"), option("same"))
    with pytest.raises(ValidationError):
        ProjectedOption(
            option_id="invalid",
            metric_comparability="comparable",
            requirement_findings=(
                RequirementFinding(node_id="safety", status="satisfied"),
                RequirementFinding(node_id="safety", status="unknown"),
            ),
        )


def test_financial_only_cannot_mask_unexamined_safety_and_other_impacts():
    review = assess(
        option(
            impacts=(
                ImpactFinding(
                    dimension="financial",
                    direction="improved",
                    evidence_refs=("synthetic:financial-assessment:v1",),
                ),
            )
        )
    ).options[0]
    assert review.disposition == "unresolved"
    assert "IMPACT_COVERAGE_INCOMPLETE" in review.reasons
    assert "safety" in review.missing_impact_dimensions
    assert "asset_integrity" in review.missing_impact_dimensions
    assert "environment" in review.missing_impact_dimensions
    assert "workforce" in review.missing_impact_dimensions
    assert "resilience" in review.missing_impact_dimensions
    assert not review.qualified_decision


def test_assessed_impact_without_source_reference_remains_unresolved():
    review = assess(option(impacts=full_impacts(without_evidence=("safety",)))).options[0]
    assert review.disposition == "unresolved"
    assert review.missing_impact_dimensions == ("safety",)


def test_non_applicable_must_have_a_recorded_rationale_and_evidence():
    with pytest.raises(ValidationError, match="rationale"):
        ImpactFinding(
            dimension="workforce",
            direction="not_applicable",
            evidence_refs=("synthetic:materiality:v1",),
        )
    review = assess(
        option(
            impacts=tuple(
                ImpactFinding(
                    dimension=dimension,
                    direction="not_applicable" if dimension == "workforce" else "unchanged",
                    evidence_refs=("synthetic:review:" + dimension + ":v1",),
                    rationale="Documented non-applicability in synthetic materiality review"
                    if dimension == "workforce"
                    else None,
                )
                for dimension in REQUIRED_IMPACT_DIMENSIONS
            )
        )
    ).options[0]
    assert review.disposition == "review_candidate"
    assert not review.missing_impact_dimensions
    assert not review.operational_authority


def test_unknown_impacts_do_not_become_unexamined_pass():
    review = assess(option(impacts=full_impacts(workforce="unknown"))).options[0]
    assert review.disposition == "unresolved"
    assert review.missing_impact_dimensions == ("workforce",)


@pytest.mark.parametrize(
    "references, message",
    [(("policy:safety:v1", "policy:safety:v1"), "distinct"), ((" \t",), "nonblank")],
)
def test_requirement_evidence_rejects_duplicate_and_blank_references(references, message):
    with pytest.raises(ValidationError, match=message):
        RequirementFinding(node_id="safety", status="satisfied", evidence_refs=references)


@pytest.mark.parametrize(
    "references, message",
    [(("review:impact:v1", "review:impact:v1"), "distinct"), ((" \t",), "nonblank")],
)
def test_impact_evidence_rejects_duplicate_and_blank_references(references, message):
    with pytest.raises(ValidationError, match=message):
        ImpactFinding(dimension="safety", direction="unchanged", evidence_refs=references)


def test_unvalidated_contract_cannot_produce_a_review():
    with pytest.raises(TypeError, match="validated Performance Contract"):
        assess(option(), basis=contract().model_dump())


@pytest.mark.parametrize(
    "objective_id, kpi_id",
    [
        ("missing-objective", "availability-kpi"),
        ("availability-objective", "missing-kpi"),
        ("safety", "availability-kpi"),
        ("availability-objective", "integrity"),
    ],
)
def test_declared_objective_and_kpi_must_resolve_to_their_node_kinds(objective_id, kpi_id):
    with pytest.raises(ValueError, match="resolve to contract nodes"):
        assess_objective_integrity(
            contract(),
            objective_id=objective_id,
            kpi_id=kpi_id,
            purpose_reference="strategy:synthetic:v1",
            options=(option(),),
        )


def test_direct_contribution_does_not_allow_cross_scope_kpi_comparison():
    data = contract().model_dump()
    for node in data["nodes"]:
        if node["id"] == "availability-kpi":
            node["scope_subject_id"] = "other"
    cross_scope = PerformanceContract.model_validate(data)
    with pytest.raises(ValueError, match="share the evaluated scope"):
        assess(option(), basis=cross_scope)
