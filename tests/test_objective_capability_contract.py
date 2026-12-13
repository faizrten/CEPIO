"""Exact, source-rechecked objective-to-capability contracts; no action grants."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from cepio.accc_host_admission import HostPrincipal
from cepio.objective_capability_contract import (
    CapabilityCandidate,
    GuardrailBinding,
    MaterialityBinding,
    ObjectiveCapabilityPlan,
    SourceReceipt,
    read_objective_capability,
)
from cepio.objective_integrity import REQUIRED_IMPACT_DIMENSIONS
from cepio.performance_contract import (
    PerformanceContract,
    PerformanceContribution,
    PerformanceNode,
    PerformanceSubject,
)

NOW = datetime(2026, 12, 13, 6, 0, tzinfo=UTC)


def source(kind, *, company="tenant-company", tenant="tenant-1"):
    return SourceReceipt(
        tenant_id=tenant,
        organization_id=company,
        kind=kind,
        source_id="synthetic:" + kind,
        clause_id="exact-clause-1",
        source_version="v1",
        digest_sha256="a" * 64,
        rights_receipt_id="synthetic:grant:" + kind,
        observed_at=NOW - timedelta(days=1),
        valid_until=NOW + timedelta(days=1),
    )


def performance():
    return PerformanceContract(
        id="performance-1",
        version="v1",
        name="Synthetic company objectives",
        layer="organization",
        organization_id="tenant-company",
        subjects=(
            PerformanceSubject(id="corporate", kind="enterprise", name="Company"),
            PerformanceSubject(
                id="fleet", kind="business_unit", name="Fleet", parent_id="corporate"
            ),
        ),
        nodes=(
            PerformanceNode(
                id="availability",
                kind="objective",
                name="Availability",
                scope_subject_id="fleet",
            ),
            PerformanceNode(
                id="utilization",
                kind="kpi",
                name="Fleet utilization",
                scope_subject_id="fleet",
            ),
            PerformanceNode(
                id="integrity",
                kind="guardrail",
                name="Asset integrity",
                scope_subject_id="corporate",
            ),
        ),
        contributions=(
            PerformanceContribution(
                source_node_id="utilization",
                target_node_id="availability",
                relation="contributes_to",
            ),
        ),
    )


def plan():
    return ObjectiveCapabilityPlan(
        plan_id="registered-plan",
        work_id="owned-work",
        revision=1,
        tenant_id="tenant-1",
        owner_id="user-1",
        organization_id="tenant-company",
        performance_contract_id="performance-1",
        performance_contract_version="v1",
        subject_id="fleet",
        objective_id="availability",
        kpi_id="utilization",
        mission=source("mission"),
        strategy=source("strategy"),
        kpi_definition=source("kpi_definition"),
        guardrails=(GuardrailBinding(node_id="integrity", source=source("policy")),),
        materiality=tuple(
            MaterialityBinding(
                dimension=dimension,
                status="material",
                rationale="Synthetic impact evaluation scope",
                source=source("materiality"),
            )
            for dimension in REQUIRED_IMPACT_DIMENSIONS
        ),
        capabilities=(
            CapabilityCandidate(
                capability_id="rig-schedule",
                capability_version="v1",
                skill_id="candidate-scheduling-skill",
            ),
        ),
    )


class Host:
    def __init__(self, *, proposed=None, contract=None):
        self.proposed = proposed or plan()
        self.contract = contract or performance()
        self.principal = HostPrincipal(
            actor_id="user-1",
            tenant_id="tenant-1",
            roles=frozenset({"cepio_labs_reader"}),
        )
        self.revoked = set()
        self.checked = []

    def authenticated_principal(self):
        return self.principal

    def trusted_now(self):
        return NOW

    def load_authorized_plan(self, plan_id, principal):
        assert plan_id == "registered-plan"
        assert principal == self.principal
        return self.proposed

    def load_authorized_contract(self, proposed, principal):
        assert proposed == self.proposed
        assert principal == self.principal
        return self.contract

    def reauthorize_source(self, receipt, principal):
        assert principal == self.principal
        self.checked.append((receipt.source_id, receipt.source_version))
        if receipt.source_id in self.revoked:
            raise PermissionError("source grant revoked")
        return receipt


def test_reauthenticates_every_source_and_never_grants_qualification():
    host = Host()
    result = read_objective_capability("registered-plan", host)
    assert len(host.checked) == 11  # mission, strategy, KPI, policy, 7 materiality clauses
    assert result.guardrail_ids == ("integrity",)
    assert len(result.material_dimensions) == len(REQUIRED_IMPACT_DIMENSIONS)
    assert result.candidate_skill_ids == ("candidate-scheduling-skill",)
    assert result.qualification == "not_established"
    assert result.decision_status == "not_evaluated"
    assert not result.operational_authority
    assert not result.external_action_executed
    assert result.source_verification == "host_checked_not_source_attested"


def test_revoking_one_source_blocks_the_entire_projection_on_next_read():
    host = Host()
    assert read_objective_capability("registered-plan", host)
    host.revoked.add("synthetic:policy")
    with pytest.raises(PermissionError, match="revoked"):
        read_objective_capability("registered-plan", host)


@pytest.mark.parametrize(
    "edit",
    [
        {"tenant_id": "other-tenant"},
        {"owner_id": "other-actor"},
        {"performance_contract_version": "other-version"},
        {"organization_id": "other-company"},
        {"subject_id": "corporate"},
        {"objective_id": "not-an-objective"},
        {"kpi_id": "not-a-kpi"},
    ],
)
def test_cross_owner_tenant_scope_and_contract_drift_fail_closed(edit):
    host = Host(proposed=plan().model_copy(update=edit))
    with pytest.raises((ValueError, PermissionError)):
        read_objective_capability("registered-plan", host)


def test_missing_or_wrong_guardrail_and_materiality_binding_fail_closed():
    for changed in (
        {"guardrails": ()},
        {"guardrails": (GuardrailBinding(node_id="wrong", source=source("policy")),)},
        {"materiality": plan().materiality[:-1]},
    ):
        with pytest.raises(ValueError):
            read_objective_capability(
                "registered-plan", Host(proposed=plan().model_copy(update=changed))
            )


def test_invalid_and_cross_tenant_sources_fail_closed_even_when_host_is_available():
    broken = plan().model_copy(update={"mission": source("mission", tenant="other-tenant")})
    with pytest.raises(PermissionError, match="source scope"):
        read_objective_capability("registered-plan", Host(proposed=broken))
    expired = source("policy").model_copy(update={"valid_until": NOW - timedelta(minutes=1)})
    wrong = plan().model_copy(
        update={"guardrails": (GuardrailBinding(node_id="integrity", source=expired),)}
    )
    with pytest.raises(PermissionError, match="validity"):
        read_objective_capability("registered-plan", Host(proposed=wrong))


def test_bogus_receipt_versions_and_claimed_authority_are_rejected():
    with pytest.raises(ValidationError):
        SourceReceipt(**{**source("mission").model_dump(), "digest_sha256": "not-a-digest"})
    with pytest.raises(ValidationError):
        CapabilityCandidate(
            capability_id="scheduling",
            capability_version="v1",
            skill_id="scheduling",
            qualification="ready",
        )
    with pytest.raises(ValidationError):
        ObjectiveCapabilityPlan(**{**plan().model_dump(), "operational_authority": True})


def test_host_cannot_substitute_a_different_source_version():
    class ChangedHost(Host):
        def reauthorize_source(self, receipt, principal):
            return receipt.model_copy(update={"source_version": "new-version"})

    with pytest.raises(PermissionError, match="source rights/version"):
        read_objective_capability("registered-plan", ChangedHost())


@pytest.mark.parametrize("duration", (timedelta(0), timedelta(seconds=-1)))
def test_source_receipt_requires_a_positive_validity_window(duration):
    receipt = source("mission")
    with pytest.raises(ValidationError, match="validity interval"):
        SourceReceipt(**{**receipt.model_dump(), "valid_until": receipt.observed_at + duration})


@pytest.mark.parametrize("field", ("guardrails", "materiality", "capabilities"))
def test_duplicate_bindings_cannot_be_admitted_to_a_plan(field):
    proposed = plan()
    existing = getattr(proposed, field)
    with pytest.raises(ValidationError, match="duplicate"):
        ObjectiveCapabilityPlan(**{**proposed.model_dump(), field: (*existing, existing[0])})


@pytest.mark.parametrize("plan_id", ("", "x" * 129))
def test_invalid_plan_identifier_is_rejected_before_source_access(plan_id):
    host = Host()
    with pytest.raises(ValueError, match="registered plan ID"):
        read_objective_capability(plan_id, host)
    assert not host.checked


@pytest.mark.parametrize(
    "principal",
    (
        None,
        {"actor_id": "user-1", "tenant_id": "tenant-1", "roles": ("cepio_labs_reader",)},
        HostPrincipal(actor_id="", tenant_id="tenant-1", roles=frozenset({"cepio_labs_reader"})),
        HostPrincipal(actor_id="user-1", tenant_id="", roles=frozenset({"cepio_labs_reader"})),
        HostPrincipal(actor_id="user-1", tenant_id="tenant-1", roles=frozenset()),
    ),
)
def test_missing_identity_or_roles_cannot_reach_source_reauthorization(principal):
    host = Host()
    host.principal = principal
    with pytest.raises(PermissionError, match="authenticated host principal"):
        read_objective_capability("registered-plan", host)
    assert not host.checked


def test_naive_host_clock_cannot_support_source_validity_checks():
    class NaiveClockHost(Host):
        def trusted_now(self):
            return NOW.replace(tzinfo=None)

    host = NaiveClockHost()
    with pytest.raises(ValueError, match="timezone aware"):
        read_objective_capability("registered-plan", host)
    assert not host.checked


@pytest.mark.parametrize("field", ("mission", "strategy", "kpi_definition"))
def test_policy_receipt_cannot_substitute_for_purpose_or_kpi_provenance(field):
    proposed = ObjectiveCapabilityPlan(**{**plan().model_dump(), field: source("policy")})
    host = Host(proposed=proposed)
    with pytest.raises(ValueError, match="purpose and KPI provenance must be typed"):
        read_objective_capability("registered-plan", host)
    assert not host.checked


def test_mission_receipt_cannot_substitute_for_a_mandatory_policy_source():
    proposed = ObjectiveCapabilityPlan(
        **{
            **plan().model_dump(),
            "guardrails": (GuardrailBinding(node_id="integrity", source=source("mission")),),
        }
    )
    host = Host(proposed=proposed)
    with pytest.raises(ValueError, match="actual policy-source"):
        read_objective_capability("registered-plan", host)
    assert not host.checked


def test_policy_receipt_cannot_substitute_for_materiality_review():
    original = plan()
    first = MaterialityBinding(
        **{**original.materiality[0].model_dump(), "source": source("policy")}
    )
    proposed = ObjectiveCapabilityPlan(
        **{**original.model_dump(), "materiality": (first, *original.materiality[1:])}
    )
    host = Host(proposed=proposed)
    with pytest.raises(ValueError, match="separate host-reviewed basis"):
        read_objective_capability("registered-plan", host)
    assert not host.checked
