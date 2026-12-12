"""Installed Passport definitions preserve legacy imports and capture guards."""

from contextlib import closing
from datetime import datetime, timezone
from importlib import import_module
import json

import pytest

from cepio.application_contract import SkillEvaluationStatus
from cepio.model import ObjectRef
from test_passport_capture_qualification import capture_host as capture_host


@pytest.mark.parametrize(
    "module,symbols",
    [
        ("industrial_entity_passport", ("industrial_entity_passport",)),
        ("capability_passport", ("capability_passport",)),
        ("decision_evidence", ("EvidencePin", "capture", "replay", "_digest")),
        ("decision_record", ("decision_record", "linked_outcome")),
        ("atomic_decision_replay", ("DecisionHost", "read_for_tenant")),
        ("governed_decision_capture", ("InvocationRepository", "propose_from_method")),
        ("skill_decision_capture", ("ObservedObjects", "evaluate_with_capture")),
        ("passport_capture", ("PassportInvocationRepository", "capture_passport_skill")),
        (
            "decision_source_lineage",
            (
                "AtomicSourceRepository",
                "ingest_field",
                "reconcile_ingestion",
                "source_for_field",
                "_digest",
                "_fingerprint",
                "_operation_id",
                "_intent",
            ),
        ),
    ],
)
def test_legacy_imports_share_one_installed_definition(module, symbols):
    """Duplicate classes would break capture's deliberate isinstance checks."""
    legacy = import_module("examples." + module)
    installed = import_module("cepio.passports." + module)
    for symbol in symbols:
        definition = getattr(installed, symbol)
        assert getattr(legacy, symbol) is definition
        assert definition.__module__.startswith("cepio.passports.")


def test_installed_skill_capture_accepts_legacy_repository_and_survives_restart(capture_host):
    """A legacy-constructed host must satisfy the installed strict capture guard."""
    installed = import_module("cepio.passports.passport_capture")
    replay = import_module("cepio.passports.atomic_decision_replay")
    host = capture_host
    assert type(host.repo) is installed.PassportInvocationRepository
    result, binding = installed.capture_passport_skill(
        host.call,
        host.context,
        capability_id="maintenance-reference",
        capability_version="1",
        decision_subject=host.subject,
        valid_at=datetime.now(timezone.utc),
        service_for=lambda _: host.service,
        read_registry=lambda: host.registry,
        revision=lambda: host.revision,
    )
    assert result.status == SkillEvaluationStatus.completed
    assert result.decision.subject == ObjectRef(id="WO-101", type="WorkOrder")
    assert result.decision.created_by == "capture-actor"
    assert binding.evidence["entity"]["id"] == "P-101"
    with closing(replay.DecisionHost(host.repo.path, read_only=True)) as reader:
        assert reader.get_initial_decision(result.decision.id) == result.decision
        row = reader._conn.execute(
            "SELECT pins FROM decision_input_sets WHERE id=?", (result.decision.id,)
        ).fetchone()
        references = [json.loads(reference) for reference, _, _ in json.loads(row[0])]
        assert [ref for ref in references if ref["record_kind"] == "passport-binding"] == [
            binding.reference.model_dump(mode="json")
        ]
    assert host.runtime.get_object("WO-101").properties["status"] == "planned"
    assert host.runtime.object_repository is host.objects
    assert host.repo._pending_inputs is None
    assert host.repo._passport_capture_guard is None
