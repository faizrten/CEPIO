from pathlib import Path

import pytest

from cepio.capability_registry import load_capability_registry
from examples.capability_passport import capability_passport


def test_registry_projection_does_not_imply_method_authority():
    registry = load_capability_registry(
        Path(__file__).resolve().parents[1] / "generalization/capabilities/registry-v0.1.yaml"
    )
    record = registry.capabilities[0]

    def view(reader):
        return capability_passport(record.id, record.version, read=reader)

    result = view(lambda: registry)
    assert result["registry_maturity"] == "QUALIFIED"
    assert result["declared_skills"] == [] and result["execution_authority"] == "NONE"
    assert result["declared_runtime_bindings"] == []
    assert result["assurance_evidence_ids"] == sorted(item.id for item in record.evidence)
    assert result["method_version_verification"] == "NOT_ASSESSED"
    assert result["runtime_applicability"] == "NOT_ASSESSED"
    with pytest.raises(LookupError):
        capability_passport(record.id, "unknown", read=lambda: registry)

    def revoked():
        yield registry
        raise PermissionError("revoked")

    with pytest.raises(PermissionError):
        view(revoked().__next__)
    changed = registry.model_copy(deep=True)
    changed.capabilities[0].skills.add("new-revision-required")
    with pytest.raises(PermissionError):
        view(iter([registry, changed]).__next__)
