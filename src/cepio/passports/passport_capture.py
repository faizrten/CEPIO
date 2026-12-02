"""Reference binding of an approved Skill to all three Passport artefacts.

No endpoint creates a Decision. A trusted host supplies an exclusive tenant
runtime, current rights, a stable revision guard and an approved synchronous
Skill. The binding is stored atomically as evidence in the existing manifest.
It records declared registry identity, not industrial qualification or approval.
"""

from collections.abc import Callable
from datetime import datetime, timezone

from cepio.application_contract import ExecutionContext, SkillInvocation
from cepio.domain_bindings import ExternalRecordReference
from cepio.model import Decision, ObjectRef
from cepio.passport_qualification import PassportBinding, passport_binding_digest
from cepio.platform_bindings import EvidenceEnvelope
from cepio.passports.capability_passport import capability_passport
from cepio.passports.governed_decision_capture import InvocationRepository
from cepio.passports.skill_decision_capture import evaluate_with_capture


class PassportInvocationRepository(InvocationRepository):
    """The guard is host-owned and runs before the existing atomic commit."""

    _passport_capture_guard: Callable[[Decision], None] | None

    def save_decision(self, decision):
        guard = getattr(self, "_passport_capture_guard", None)
        if guard is None:
            raise PermissionError("Passport capture unavailable")
        guard(decision)
        return super().save_decision(decision)


def capture_passport_skill(
    invocation,
    context,
    *,
    capability_id,
    capability_version,
    decision_subject: ObjectRef,
    valid_at: datetime,
    service_for,
    read_registry,
    revision,
    upstream_for=None,
):
    """Bind one already-approved invocation; never accept these callbacks from a model.

    The host must serialize all relevant policy/data changes for the duration of
    capture. The revision guard additionally detects changes inside host callbacks.
    Source authority and complete external-read interception remain host obligations.
    """
    # Callbacks can retain caller-owned models. Detach and validate the complete
    # invocation before invoking any host code so later caller edits cannot
    # redirect a Skill while its manifest still names the original asset.
    invocation = SkillInvocation.model_validate(invocation.model_dump(mode="python"))
    context = ExecutionContext.model_validate(context.model_dump(mode="python"))
    decision_subject = ObjectRef.model_validate(decision_subject.model_dump(mode="python"))
    original_invocation = invocation.model_dump(mode="python")
    original_context = context.model_dump(mode="python")
    original_subject = decision_subject.model_dump(mode="python")
    if not context.tenant_id or not context.actor_id:
        raise PermissionError("Authenticated tenant required")
    if valid_at.utcoffset() is None or valid_at > datetime.now(timezone.utc):
        raise ValueError("Explicit historical valid time required")
    service = service_for(context)
    repo = service.runtime.decision_repository
    if not isinstance(repo, PassportInvocationRepository):
        raise TypeError("Exclusive Passport capture repository required")
    token = revision()
    if not isinstance(token, str) or not token:
        raise PermissionError("Stable host revision required")
    view = capability_passport(capability_id, capability_version, read=read_registry)
    if invocation.skill_id not in view["declared_skills"]:
        raise PermissionError("Capability does not declare this Skill")
    entity = service.read_object(invocation.subject.id, context).model_copy(deep=True)
    if entity.type != invocation.subject.type:
        raise ValueError("Invocation entity mismatch")
    historical = service.runtime.get_object_valid_at(
        entity.id, valid_at, as_of_transaction=datetime.now(timezone.utc)
    )
    if historical.version != entity.version:
        raise ValueError("Invocation does not use the selected entity revision")
    subject = service.read_object(decision_subject.id, context)
    if subject.type != decision_subject.type:
        raise ValueError("Decision subject mismatch")
    binding = PassportBinding.model_validate(
        {
            "schema_version": "0.1",
            "tenant_id": context.tenant_id,
            "entity": {"id": entity.id, "type": entity.type, "version": entity.version},
            "decision_subject": decision_subject.model_dump(mode="json"),
            "capability_id": capability_id,
            "capability_version": capability_version,
            "capability_sha256": passport_binding_digest(view),
            "skill_id": invocation.skill_id,
            "valid_at": valid_at.astimezone(timezone.utc).isoformat(),
        }
    )
    payload = binding.model_dump(mode="json")
    envelope = EvidenceEnvelope(
        reference=ExternalRecordReference(
            source_system="CEPIO",
            record_kind="passport-binding",
            record_id=invocation.skill_id,
            partition=context.tenant_id,
            record_version=passport_binding_digest(payload),
        ),
        evidence=payload,
    )

    def guard(decision: Decision) -> None:
        if (
            invocation.model_dump(mode="python") != original_invocation
            or context.model_dump(mode="python") != original_context
            or decision_subject.model_dump(mode="python") != original_subject
            or decision.subject != decision_subject
            or revision() != token
        ):
            raise PermissionError("Passport capture changed")
        current = capability_passport(capability_id, capability_version, read=read_registry)
        if current != view or service.read_object(entity.id, context) != entity:
            raise PermissionError("Passport capture changed")
        if (
            invocation.model_dump(mode="python") != original_invocation
            or context.model_dump(mode="python") != original_context
            or decision_subject.model_dump(mode="python") != original_subject
            or decision.subject != decision_subject
            or revision() != token
        ):
            raise PermissionError("Passport capture changed")

    if getattr(repo, "_passport_capture_guard", None) is not None:
        raise RuntimeError("Capture already active")
    repo._passport_capture_guard = guard
    try:
        result = evaluate_with_capture(
            invocation,
            context,
            service_for=lambda _: service,
            upstream_for=upstream_for,
            context_inputs=(envelope,),
        )
        return result, envelope.model_copy(deep=True)
    finally:
        repo._passport_capture_guard = None
