"""Historical entity projection within one trusted host read transaction.

The host supplies a tenant-isolated application service for the authenticated
context and a current disclosure decision for each relationship. It must bind
actor, tenant, purpose and source rights and hold permissions stable for the
read. Only pass a service whose object and property policy covers that purpose.
This reader supplies neither public transport nor persistence.
"""

from collections.abc import Callable
from datetime import datetime, timezone
from typing import cast

from cepio.application_contract import CEPIOApplicationService, ExecutionContext
from cepio.contract_runtime import ContractAwareCEPIORuntime
from cepio.model import OntologyObject, Relationship
from cepio.operational_object_inspection import VisibleOperationalLink
from cepio.runtime import AuthorizationError


def industrial_entity_passport(
    object_id: str,
    valid_at: datetime,
    known_at: datetime,
    *,
    context: ExecutionContext,
    tenant_service: Callable[[ExecutionContext], CEPIOApplicationService],
    may_disclose_link: Callable[[ExecutionContext, Relationship], bool],
) -> dict:
    if not context.tenant_id or not context.actor_id:
        raise PermissionError("Authenticated tenant context required")
    if valid_at.utcoffset() is None or known_at.utcoffset() is None:
        raise ValueError("Timezone-aware timestamps required")
    if known_at > datetime.now(timezone.utc):
        raise ValueError("Knowledge cutoff is in the future")
    service = tenant_service(context)
    # The host already owes the temporal operations used below; this cast
    # describes that obligation without imposing a new runtime type restriction.
    runtime = cast(ContractAwareCEPIORuntime, service.runtime)
    policy = runtime.policy_engine
    roles = set(context.actor_roles)

    def visible_at(identity: str) -> OntologyObject:
        current = service.read_object(identity, context)
        historical = runtime.get_object_valid_at(identity, valid_at, as_of_transaction=known_at)
        if (
            historical.id != identity
            or current.id != identity
            or historical.type != current.type
            or not policy.can_read_object(roles, historical)
        ):
            raise AuthorizationError("Entity unavailable")
        return policy.filter_properties(roles, historical)

    try:
        subject = visible_at(object_id)
    except (KeyError, AuthorizationError):
        raise LookupError("Entity unavailable") from None
    links = []
    for direction in ("in", "out"):
        for rel in runtime.relationships_at(
            object_id, valid_at, direction=direction, as_of_transaction=known_at
        ):
            if not may_disclose_link(context, rel):
                continue
            local, other = (
                (rel.source, rel.target) if direction == "out" else (rel.target, rel.source)
            )
            if (local.id, local.type) != (subject.id, subject.type):
                raise ValueError("Inconsistent relationship endpoint")
            try:
                related = visible_at(other.id)
            except (KeyError, AuthorizationError):
                continue
            if related.type != other.type:
                raise ValueError("Inconsistent related identity")
            links.append(
                VisibleOperationalLink(
                    direction=direction, related=other, relationship_type=rel.type
                ).model_dump(mode="json")
            )
    return {
        "valid_at": valid_at.astimezone(timezone.utc).isoformat(),
        "known_at": known_at.astimezone(timezone.utc).isoformat(),
        "subject": subject.model_dump(
            mode="json", include={"id", "type", "version", "name", "properties"}
        ),
        "links": links,
    }
