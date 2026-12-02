"""Synchronous, request-local composition for host-approved evidence-only methods.

The host factory routes the tenant's governed service and configures this
repository; never share a request runtime or pass it to the method. All external
evidence acquired by the method must pass through its supplied read function.
"""

from datetime import datetime, timezone

from cepio.passports.atomic_decision_replay import DecisionHost


class InvocationRepository(DecisionHost):
    def save_decision(self, decision):
        inputs = getattr(self, "_pending_inputs", None)
        if inputs is None:
            raise RuntimeError("No active decision invocation")
        self._pending_inputs = None
        return self._save_inputs(decision, inputs)


def propose_from_method(context, subject, decision_type, *, service_for, method, resolve):
    if not context.actor_id or not context.tenant_id or not decision_type.strip():
        raise PermissionError("Named decision and authenticated tenant required")
    service = service_for(context)
    repo = service.runtime.decision_repository
    if not isinstance(repo, InvocationRepository):
        raise TypeError("Request-local capture repository required")
    if not service.runtime.policy_engine.can_propose_decision(
        set(context.actor_roles), decision_type
    ):
        raise PermissionError("Decision unavailable")
    expected_subject = subject.model_copy(deep=True)
    if service.read_object(expected_subject.id, context).type != expected_subject.type:
        raise ValueError("Subject mismatch")
    inputs = []
    failed = False
    active = True

    def read(ref):
        nonlocal failed
        if not active:
            raise RuntimeError("Decision invocation ended")
        try:
            expected = ref.model_copy(deep=True)
            envelope = resolve(context, ref)
            if envelope is None or envelope.reference != expected:
                raise LookupError("Evidence unavailable")
            snapshot = envelope.model_copy(deep=True)
            inputs.append((snapshot, datetime.now(timezone.utc)))
            return snapshot.model_copy(deep=True)
        except Exception:
            failed = True
            raise

    try:
        proposal = method(read)
    finally:
        active = False
    if failed or proposal.subject != expected_subject or proposal.decision_type != decision_type:
        raise ValueError("Decision invocation incomplete")
    repo._pending_inputs = tuple(inputs)
    try:
        return service.propose_decision(proposal, context)
    finally:
        repo._pending_inputs = None
