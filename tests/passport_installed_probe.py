"""Exercise the installed Passport closure from outside a source checkout.

The package lane copies this probe to a temporary directory and runs it with
the wheel-only interpreter in isolated mode. All records are synthetic; these
checks establish packaging and reference persistence, not deployment authority.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import importlib
import importlib.abc
import os
from pathlib import Path
import pkgutil
import sys
import tempfile


class _RejectCheckoutHelpers(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        first = fullname.split(".", 1)[0]
        if first in {"examples", "tests"} or first.startswith("test_"):
            raise ImportError(f"Installed Passport imported checkout helper: {fullname}")
        return None


def main() -> None:
    sys.meta_path.insert(0, _RejectCheckoutHelpers())
    import cepio
    import cepio.passports
    from cepio.application_contract import CEPIOApplicationService, ExecutionContext
    from cepio.bootstrap import build_runtime
    from cepio.capability_registry import CapabilityRegistry
    from cepio.model import Decision, ObjectRef, OntologyObject
    from cepio.passports.atomic_decision_replay import DecisionHost, read_for_tenant
    from cepio.passports.capability_passport import capability_passport
    from cepio.passports.industrial_entity_passport import industrial_entity_passport
    from cepio.platform_bindings import EvidenceEnvelope
    from cepio.repositories import SQLiteRepository

    checkout = Path(os.environ["CEPIO_REPO_ROOT"]).resolve()
    installed_root = Path(cepio.__file__).resolve().parent
    assert not installed_root.is_relative_to(checkout), installed_root
    assert not Path.cwd().resolve().is_relative_to(checkout), Path.cwd()
    names = {item.name for item in pkgutil.iter_modules(cepio.passports.__path__)}
    assert {
        "industrial_entity_passport",
        "capability_passport",
        "decision_evidence",
        "decision_record",
        "atomic_decision_replay",
        "governed_decision_capture",
        "skill_decision_capture",
        "passport_capture",
        "decision_source_lineage",
    } <= names
    for name in sorted(names):
        module = importlib.import_module(f"cepio.passports.{name}")
        assert Path(module.__file__).resolve().is_relative_to(installed_root), name

    context = ExecutionContext(
        actor_id="installed-probe-reader",
        tenant_id="synthetic-installation",
        actor_roles={"maintenance_engineer"},
    )
    source = EvidenceEnvelope(
        reference={
            "source_system": "synthetic-installation-probe",
            "partition": context.tenant_id,
            "record_kind": "observation",
            "record_id": "sample-001",
            "record_version": "1",
        },
        evidence={"value": "original retained observation"},
    )
    original = Decision(
        id="synthetic-installed-decision",
        subject=ObjectRef(id="asset-001", type="Pump"),
        observations=["original retained observation"],
        problem="Inspection needed?",
        recommendation="Review the observation",
        created_by="installed-probe-writer",
    )
    with tempfile.TemporaryDirectory(prefix="cepio-passport-probe-") as directory:
        database = Path(directory) / "tenant.sqlite"
        with closing(DecisionHost(database)) as writer:
            writer.initialize_manifest()
            writer.capture_inputs(original, [source.reference], lambda reference: source)
            changed = original.model_copy(deep=True)
            changed.observations = ["later mutable status view"]
            SQLiteRepository.save_decision(writer, changed)
            assert writer.get_decision(original.id).observations != original.observations

        # A new connection proves the origin and input manifest survived closing
        # the writer. Neither a current Decision edit nor a missing source may
        # silently replace the original input set.
        def read(resolve):
            return read_for_tenant(
                context,
                original.id,
                database_for=lambda verified: database if verified == context else None,
                authorize=lambda verified, record: verified == context and record.id == original.id,
                resolve=resolve,
            )

        result = read(lambda verified, reference: source if reference == source.reference else None)
        assert result["origin"]["observations"] == original.observations
        assert result["evidence"] == [source.model_dump(mode="json")]
        try:
            read(lambda verified, reference: None)
        except LookupError:
            pass
        else:
            raise AssertionError("Missing retained evidence was disclosed")

        runtime = build_runtime(sqlite_path=Path(directory) / "entity.sqlite")
        try:
            runtime.upsert_object(
                OntologyObject(id="asset-001", type="Pump", name="Synthetic pump")
            )
            service = CEPIOApplicationService(runtime)
            cutoff = datetime.now(timezone.utc)
            entity = industrial_entity_passport(
                "asset-001",
                cutoff,
                cutoff,
                context=context,
                tenant_service=lambda verified: service if verified == context else None,
                may_disclose_link=lambda verified, edge: False,
            )
            assert entity["subject"]["id"] == "asset-001"
            assert entity["subject"]["name"] == "Synthetic pump"
            assert entity["links"] == []
        finally:
            runtime.object_repository.close()
            runtime.provenance_repository.connection.close()

    registry = CapabilityRegistry.model_validate(
        {
            "id": "synthetic-installed-registry",
            "version": "0.1",
            "capabilities": [
                {
                    "id": "synthetic-installed-capability",
                    "version": "0.1",
                    "title": "Installed reference projection",
                    "description": "Synthetic packaging proof",
                    "layer": "PROFILE",
                    "maturity": "PREVIEW",
                    "provenance": {
                        "mode": "synthetic-qualification",
                        "source_ids": ["installation-probe"],
                    },
                }
            ],
        }
    )
    capability = capability_passport("synthetic-installed-capability", "0.1", read=lambda: registry)
    assert capability["execution_authority"] == "NONE"
    assert capability["method_version_verification"] == "NOT_ASSESSED"
    assert capability["runtime_applicability"] == "NOT_ASSESSED"
    assert not any(name.split(".", 1)[0] in {"examples", "tests"} for name in sys.modules)
    print(
        f"Installed Passport closure, retained origin and deny-on-missing-evidence: PASS ({installed_root})"
    )


if __name__ == "__main__":
    main()
