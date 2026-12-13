"""Host-authenticated objective-to-capability mapping; never an action grant.

This module composes an existing organization Performance Contract, current
purpose/policy source receipts and candidate Skills. Its host must enforce
Entra/tenant/owner/source authorization on every read. A receipt is still not
a cryptographic attestation of the originating industrial source.
"""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .accc_host_admission import HostPrincipal
from .objective_integrity import REQUIRED_IMPACT_DIMENSIONS, _applicable_guardrails
from .performance_contract import ContributionRelation, PerformanceContract, PerformanceNodeKind


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class SourceReceipt(_Strict):
    """Exact source version and rights receipt; a trusted host must revalidate it."""

    tenant_id: str = Field(min_length=1)
    organization_id: str = Field(min_length=1)
    kind: Literal[
        "mission",
        "strategy",
        "kpi_definition",
        "policy",
        "regulation",
        "contract",
        "materiality",
    ]
    source_id: str = Field(min_length=1)
    clause_id: str = Field(min_length=1)
    source_version: str = Field(min_length=1)
    digest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    rights_receipt_id: str = Field(min_length=1)
    observed_at: AwareDatetime
    valid_until: AwareDatetime

    @model_validator(mode="after")
    def check_window(self) -> "SourceReceipt":
        if self.valid_until <= self.observed_at:
            raise ValueError("source validity interval is invalid")
        return self


class GuardrailBinding(_Strict):
    node_id: str = Field(min_length=1)
    source: SourceReceipt


class MaterialityBinding(_Strict):
    dimension: Literal[
        "safety",
        "asset_integrity",
        "environment",
        "workforce",
        "customers",
        "financial",
        "resilience",
    ]
    status: Literal["material", "not_material", "unknown"]
    rationale: str = Field(min_length=1)
    source: SourceReceipt


class CapabilityCandidate(_Strict):
    capability_id: str = Field(min_length=1)
    capability_version: str = Field(min_length=1)
    skill_id: str = Field(min_length=1)
    qualification: Literal["not_assessed"] = "not_assessed"
    execution_authority: Literal[False] = False


class ObjectiveCapabilityPlan(_Strict):
    """Host-configured mapping, not an agent- or browser-submitted contract."""

    schema_version: Literal["cepio.objective-capability/0.1"] = "cepio.objective-capability/0.1"
    plan_id: str = Field(min_length=1)
    work_id: str = Field(min_length=1)
    revision: int = Field(ge=1)
    tenant_id: str = Field(min_length=1)
    owner_id: str = Field(min_length=1)
    organization_id: str = Field(min_length=1)
    performance_contract_id: str = Field(min_length=1)
    performance_contract_version: str = Field(min_length=1)
    subject_id: str = Field(min_length=1)
    objective_id: str = Field(min_length=1)
    kpi_id: str = Field(min_length=1)
    mission: SourceReceipt
    strategy: SourceReceipt
    kpi_definition: SourceReceipt
    guardrails: tuple[GuardrailBinding, ...]
    materiality: tuple[MaterialityBinding, ...]
    capabilities: tuple[CapabilityCandidate, ...] = ()

    @model_validator(mode="after")
    def unique_bindings(self) -> "ObjectiveCapabilityPlan":
        ids = [item.node_id for item in self.guardrails]
        dims = [item.dimension for item in self.materiality]
        skills = [item.skill_id for item in self.capabilities]
        if (
            len(ids) != len(set(ids))
            or len(dims) != len(set(dims))
            or len(skills) != len(set(skills))
        ):
            raise ValueError("duplicate guardrail, materiality or Skill binding")
        return self


class ObjectiveCapabilityProjection(_Strict):
    schema_version: Literal["cepio.objective-capability-projection/0.1"] = (
        "cepio.objective-capability-projection/0.1"
    )
    plan_id: str
    work_id: str
    revision: int
    performance_contract_id: str
    performance_contract_version: str
    objective_id: str
    kpi_id: str
    guardrail_ids: tuple[str, ...]
    material_dimensions: tuple[str, ...]
    unassessed_materiality: tuple[str, ...]
    candidate_skill_ids: tuple[str, ...]
    source_verification: Literal["host_checked_not_source_attested"] = (
        "host_checked_not_source_attested"
    )
    qualification: Literal["not_established"] = "not_established"
    decision_status: Literal["not_evaluated"] = "not_evaluated"
    operational_authority: Literal[False] = False
    external_action_executed: Literal[False] = False


class ObjectiveCapabilityHost(Protocol):
    """A server-owned authorization boundary, not a public client adapter."""

    def authenticated_principal(self) -> HostPrincipal: ...
    def trusted_now(self) -> AwareDatetime: ...
    def load_authorized_plan(
        self, plan_id: str, principal: HostPrincipal
    ) -> ObjectiveCapabilityPlan: ...
    def load_authorized_contract(
        self, plan: ObjectiveCapabilityPlan, principal: HostPrincipal
    ) -> PerformanceContract: ...
    def reauthorize_source(
        self, receipt: SourceReceipt, principal: HostPrincipal
    ) -> SourceReceipt: ...


def read_objective_capability(
    plan_id: str, host: ObjectiveCapabilityHost
) -> ObjectiveCapabilityProjection:
    """Revalidate identity, source grants, versions and contract semantics.

    No source compliance claim or Skill qualification follows from this read.
    The host MUST resolve data from server-owned configuration, not a browser
    payload, and check actual access against each source every time.
    """
    if not plan_id or len(plan_id) > 128:
        raise ValueError("a registered plan ID is required")
    principal = host.authenticated_principal()
    if (
        not isinstance(principal, HostPrincipal)
        or not principal.actor_id
        or not principal.tenant_id
        or not principal.roles
    ):
        raise PermissionError("authenticated host principal required")
    now = host.trusted_now()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("trusted host clock must be timezone aware")
    plan = host.load_authorized_plan(plan_id, principal)
    if (
        not isinstance(plan, ObjectiveCapabilityPlan)
        or plan.plan_id != plan_id
        or plan.tenant_id != principal.tenant_id
        or plan.owner_id != principal.actor_id
    ):
        raise PermissionError("objective plan not authorized for actor and tenant")
    contract = host.load_authorized_contract(plan, principal)
    if (
        not isinstance(contract, PerformanceContract)
        or contract.id != plan.performance_contract_id
        or contract.version != plan.performance_contract_version
        or contract.organization_id != plan.organization_id
        or contract.layer != "organization"
    ):
        raise PermissionError("approved organization Performance Contract unavailable")

    nodes = {node.id: node for node in contract.nodes}
    if (
        plan.objective_id not in nodes
        or plan.kpi_id not in nodes
        or nodes[plan.objective_id].kind != PerformanceNodeKind.objective
        or nodes[plan.kpi_id].kind != PerformanceNodeKind.kpi
        or nodes[plan.objective_id].scope_subject_id != plan.subject_id
        or nodes[plan.kpi_id].scope_subject_id != plan.subject_id
        or not any(
            edge.source_node_id == plan.kpi_id
            and edge.target_node_id == plan.objective_id
            and edge.relation
            in (
                ContributionRelation.contributes_to,
                ContributionRelation.influences,
            )
            for edge in contract.contributions
        )
    ):
        raise ValueError("organization objective, KPI and scope are inconsistent")

    required_guardrails = _applicable_guardrails(contract, plan.subject_id)
    if tuple(sorted(item.node_id for item in plan.guardrails)) != required_guardrails:
        raise ValueError("incomplete or inaccurate mandatory guardrail mapping")
    if {item.dimension for item in plan.materiality} != set(REQUIRED_IMPACT_DIMENSIONS):
        raise ValueError("materiality declaration must cover all baseline dimensions")

    source_refs = [plan.mission, plan.strategy, plan.kpi_definition]
    if (
        plan.mission.kind != "mission"
        or plan.strategy.kind != "strategy"
        or plan.kpi_definition.kind != "kpi_definition"
    ):
        raise ValueError("corporate purpose and KPI provenance must be typed")
    for item in plan.guardrails:
        if item.source.kind not in ("policy", "regulation", "contract"):
            raise ValueError("mandatory requirements need actual policy-source references")
        source_refs.append(item.source)
    for material in plan.materiality:
        if material.source.kind != "materiality":
            raise ValueError("materiality must cite a separate host-reviewed basis")
        source_refs.append(material.source)

    for source in source_refs:
        if (
            source.tenant_id != principal.tenant_id
            or source.organization_id != plan.organization_id
            or source.observed_at > now
            or source.valid_until <= now
        ):
            raise PermissionError("source scope or validity window unavailable")
        rebound = host.reauthorize_source(source, principal)
        if not isinstance(rebound, SourceReceipt) or rebound != source:
            raise PermissionError("current source rights/version could not be established")

    return ObjectiveCapabilityProjection(
        plan_id=plan.plan_id,
        work_id=plan.work_id,
        revision=plan.revision,
        performance_contract_id=contract.id,
        performance_contract_version=contract.version,
        objective_id=plan.objective_id,
        kpi_id=plan.kpi_id,
        guardrail_ids=required_guardrails,
        material_dimensions=tuple(
            item.dimension for item in plan.materiality if item.status == "material"
        ),
        unassessed_materiality=tuple(
            item.dimension for item in plan.materiality if item.status == "unknown"
        ),
        candidate_skill_ids=tuple(item.skill_id for item in plan.capabilities),
    )
