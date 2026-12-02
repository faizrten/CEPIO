"""Historical Decision projection. The trusted reader must authorize the complete first
revision for the current tenant, actor and purpose, or deny the request.
Outcome references are separately disclosed through a verified action audit.
"""

from collections.abc import Callable

from cepio.model import AuditEntry, Decision
from cepio.kinetic_external import WorkflowOutcome


def decision_record(
    identity: str, *, read_authorized_origin: Callable[[str], Decision | None]
) -> dict:
    origin = read_authorized_origin(identity)
    if origin is None or origin.id != identity:
        raise LookupError("Historical decision unavailable")
    return origin.model_dump(mode="json", exclude={"outcome", "updated_at"})


def linked_outcome(
    identity: str,
    *,
    read_authorized_link: Callable[[str], tuple[Decision, AuditEntry, WorkflowOutcome] | None],
) -> dict:
    """Host supplies an authorized and verified execution chain at read time."""
    link = read_authorized_link(identity)
    if link is None:
        raise LookupError("Outcome unavailable")
    origin, audit, outcome = link
    if (
        origin.id != identity
        or audit.decision_id != identity
        or audit.action_id != outcome.action_id
        or audit.workflow_instance_id != outcome.workflow_instance_id
        or origin.subject != audit.target
        or origin.subject != outcome.subject
    ):
        raise LookupError("Outcome unavailable")
    return {
        "decision_id": identity,
        "action_id": audit.action_id,
        "outcome_id": outcome.id,
        "workflow_instance_id": outcome.workflow_instance_id,
        "status": outcome.status.value,
    }
