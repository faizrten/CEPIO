"""Request-local read-only Core object adapter for reference-host Skill capture.

Snapshots describe local repository reads, including policy checks. An upstream
provider revision needs its own trusted binding. Snapshot payloads are private
and require current rights to all fields and edges before any replay disclosure.
"""

from datetime import datetime, timezone
from hashlib import sha256
import json

from cepio.domain_bindings import ExternalRecordReference
from cepio.platform_bindings import EvidenceEnvelope
from cepio.passports.governed_decision_capture import InvocationRepository


class ObservedObjects:
    def __init__(self, repository, inputs, tenant, upstream_for=None):
        self.upstream_for = upstream_for
        self.repository = repository
        self.inputs = inputs
        self.tenant = tenant

    def _observe(self, kind, identity, payload):
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        ref = ExternalRecordReference(
            source_system="CEPIO",
            partition=self.tenant,
            record_kind=kind,
            record_id=identity,
            record_version=sha256(canonical.encode()).hexdigest(),
        )
        self.inputs.append(
            (EvidenceEnvelope(reference=ref, evidence=payload), datetime.now(timezone.utc))
        )

    def get_object(self, object_id):
        obj = self.repository.get_object(object_id)
        self._observe(
            "object-read", object_id, {"object": obj.model_dump(mode="json") if obj else None}
        )
        if obj is not None and self.upstream_for is not None:
            for envelope in self.upstream_for(obj.model_copy(deep=True)):
                self.inputs.append((envelope.model_copy(deep=True), datetime.now(timezone.utc)))
        return obj

    def get_relationships(self, object_id, *, direction="out"):
        relationships = self.repository.get_relationships(object_id, direction=direction)
        self._observe(
            "relationships-" + direction,
            object_id,
            {"relationships": [r.model_dump(mode="json") for r in relationships]},
        )
        return relationships


def evaluate_with_capture(
    invocation, context, *, service_for, upstream_for=None, context_inputs=()
):
    """Factory must return an exclusive tenant-bound service for this call."""
    if not context.actor_id or not context.tenant_id:
        raise PermissionError("Authenticated tenant required")
    service = service_for(context)
    runtime = service.runtime
    decisions = runtime.decision_repository
    if not isinstance(decisions, InvocationRepository):
        raise TypeError("Invocation repository required")
    # Trusted host declarations (for example the selected capability revision)
    # are sealed in the same manifest as observed reads. They are not tool input
    # and do not establish that a particular datum caused the recommendation.
    inputs = [
        (envelope.model_copy(deep=True), datetime.now(timezone.utc)) for envelope in context_inputs
    ]
    repository = runtime.object_repository
    runtime.object_repository = ObservedObjects(repository, inputs, context.tenant_id, upstream_for)
    decisions._pending_inputs = inputs
    try:
        return service.evaluate_skill(invocation, context)
    finally:
        decisions._pending_inputs = None
        runtime.object_repository = repository
