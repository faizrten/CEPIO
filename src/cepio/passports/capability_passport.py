"""Reader-only projection from a host-authorized registry snapshot.

The trusted host binds the authenticated principal, tenant and permitted purpose in
its reader. Each call must return the currently authorized registry view. Runtime
method qualification and execution remain with their existing authorities.
"""

from collections.abc import Callable

from cepio.capability_registry import CapabilityRegistry


def capability_passport(
    capability_id: str, version: str, *, read: Callable[[], CapabilityRegistry]
) -> dict:
    def project() -> dict:
        registry = read()
        record = registry.get(capability_id)
        if record is None or record.version != version:
            raise LookupError("Requested capability revision unavailable")
        return {
            "registry": registry.id,
            "registry_version": registry.version,
            "capability": record.id,
            "version": record.version,
            "title": record.title,
            "registry_maturity": record.maturity.value,
            "declared_skills": sorted(record.skills),
            "declared_runtime_bindings": sorted(record.runtime_bindings),
            "validated_domains": sorted(record.validated_domains),
            "assurance_evidence_ids": sorted(item.id for item in record.evidence),
            "method_version_verification": "NOT_ASSESSED",
            "runtime_applicability": "NOT_ASSESSED",
            "execution_authority": "NONE",
        }

    view = project()
    if project() != view:
        raise PermissionError("Authorized capability view changed during read")
    return view
