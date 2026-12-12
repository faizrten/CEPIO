"""Trusted-host direct-field ingestion using existing provenance contracts.

One tenant-scoped runtime, registry and evidence resolver. The host selects the
mapping and required fields. Missing or ambiguous lineage fails closed. A new
object revision needs its own verified binding. No inheritance across revisions.
"""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from contextlib import contextmanager
from cepio.temporal import TemporalSQLiteRepository
from cepio.provenance import SQLiteProvenanceRepository

from cepio.domain_bindings import ExternalRecordReference
from cepio.provenance import PropertyProvenance, SourceReference, TransformationRun
from cepio.passports.decision_evidence import _digest


def _fingerprint(obj):
    payload = json.dumps(
        obj.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return sha256(payload.encode()).hexdigest()


def _operation_id(principal, request_id):
    if not principal.strip() or not request_id.strip():
        raise ValueError("Authenticated principal and stable request ID required")
    key = json.dumps([principal, request_id], separators=(",", ":")).encode()
    return "ingestion:" + sha256(key).hexdigest()


def _intent(runtime, object_id, property_name, field, reference, expected_version, digest):
    return {
        "object_id": object_id,
        "property_iri": runtime.property_registry.resolve(property_name).iri,
        "field": field,
        "reference": reference.model_dump(mode="json"),
        "base_version": expected_version,
        "envelope_sha256": digest,
    }


def reconcile_ingestion(
    runtime,
    object_id,
    property_name,
    field,
    reference,
    *,
    expected_version,
    expected_envelope_sha256,
    principal,
    request_id,
):
    """Trusted, currently authorized tenant host only. Absence is inconclusive."""
    repo = runtime.object_repository
    ledger = runtime.provenance_repository
    if (
        not isinstance(repo, AtomicSourceRepository)
        or not isinstance(ledger, SQLiteProvenanceRepository)
        or repo.path == ":memory:"
        or not Path(repo.path).samefile(ledger.path)
    ):
        raise ValueError("Reconciliation requires the original tenant SQLite store")
    run = ledger.get_transformation(_operation_id(principal, request_id))
    if run is None:
        return {"status": "UNCONFIRMED"}
    intent = _intent(
        runtime,
        object_id,
        property_name,
        field,
        reference,
        expected_version,
        expected_envelope_sha256,
    )
    if (
        run.mapping_id != "direct-field"
        or run.mapping_version != "1"
        or run.inputs.get("intent") != intent
        or run.completed_at is None
    ):
        raise ValueError("Request ID is associated with a different ingestion")
    return {
        "status": "COMMITTED",
        "object_version": run.metadata["object_version"],
        "object_sha256": run.metadata["object_sha256"],
    }


def ingest_field(
    runtime,
    object_id,
    property_name,
    field,
    reference,
    *,
    resolve,
    expected_version=None,
    expected_envelope_sha256=None,
    principal=None,
    request_id=None,
):
    reference = reference.model_copy(deep=True)
    envelope = resolve(reference.model_copy(deep=True))
    if envelope is None or envelope.reference != reference:
        raise LookupError("Exact source revision unavailable")
    envelope = envelope.model_copy(deep=True)
    if (
        not all(
            s.strip()
            for s in (reference.source_system, reference.record_id, reference.record_kind, field)
        )
        or reference.record_version is None
        or not str(reference.record_version).strip()
    ):
        raise ValueError("Versioned field identity required")
    target = runtime.get_object(object_id)
    run = TransformationRun(
        mapping_id="direct-field",
        mapping_version="1",
        inputs={
            "reference": reference.model_dump(mode="json"),
            "envelope_sha256": _digest(envelope),
        },
    )
    if principal is not None or request_id is not None:
        if (
            not isinstance(runtime.object_repository, AtomicSourceRepository)
            or not principal
            or not request_id
        ):
            raise ValueError("Keyed ingestion requires an atomic host, principal and request ID")
        run = run.model_copy(
            update={
                "id": _operation_id(principal, request_id),
                "inputs": {
                    **run.inputs,
                    "intent": _intent(
                        runtime,
                        object_id,
                        property_name,
                        field,
                        reference,
                        expected_version,
                        expected_envelope_sha256,
                    ),
                },
            }
        )
    value = envelope.evidence[field]
    provenance = PropertyProvenance.create(
        object_id=object_id,
        property_name=property_name,
        property_registry=runtime.property_registry,
        mapping_kind=run.mapping_id,
        mapping_version="1",
        transformation_id=run.id,
        source_value=value,
        source=SourceReference(
            source_system=reference.source_system,
            source_entity=reference.record_kind,
            source_field=field,
            source_record_id=reference.record_id,
        ),
    )
    version = target.version if expected_version is None else expected_version
    repo = runtime.object_repository
    if isinstance(repo, AtomicSourceRepository):
        ledger = runtime.provenance_repository
        if (
            not isinstance(ledger, SQLiteProvenanceRepository)
            or repo.path == ":memory:"
            or not Path(repo.path).samefile(ledger.path)
        ):
            raise ValueError("Atomic ingestion requires one tenant SQLite file")
        if expected_version is None:
            raise ValueError("Atomic ingestion requires the original expected version")
        if run.inputs["envelope_sha256"] != expected_envelope_sha256:
            raise ValueError("Source differs from the original ingestion request")
        with repo.bind_receipt(provenance, run):
            return runtime.set_property(object_id, property_name, value, expected_version=version)
    stored = runtime.set_property(
        object_id, property_name, value, expected_version=version, provenance=provenance
    )
    # Publish the receipt only once Core has assigned the stored revision.
    runtime.provenance_repository.add_transformation(
        run.model_copy(
            update={
                "completed_at": datetime.now(timezone.utc),
                "metadata": {"object_sha256": _fingerprint(stored)},
            }
        )
    )
    return stored


def source_for_field(runtime, obj, property_name, *, resolve):
    iri = runtime.property_registry.resolve(property_name).iri
    ledger = runtime.provenance_repository
    matches = []
    for prop in ledger.list_for_property(obj.id, iri):
        run = ledger.get_transformation(prop.transformation_id) if prop.transformation_id else None
        if (
            run
            and run.mapping_id == "direct-field"
            and run.mapping_version == "1"
            and (run.metadata.get("object_sha256") == _fingerprint(obj))
        ):
            matches.append((prop, run))
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous exact-revision provenance")
    prop, run = matches[0]
    ref = ExternalRecordReference.model_validate(run.inputs["reference"])
    envelope = resolve(ref.model_copy(deep=True))
    if envelope is None:
        raise KeyError("Source unavailable")
    if (
        envelope.reference != ref
        or _digest(envelope) != run.inputs["envelope_sha256"]
        or envelope.evidence[prop.source.source_field] != obj.properties[iri]
    ):
        raise ValueError("Source revision or mapping mismatch")
    return envelope.model_copy(deep=True)


class AtomicSourceRepository(TemporalSQLiteRepository):
    _receipt: tuple[PropertyProvenance, TransformationRun] | None

    @contextmanager
    def bind_receipt(self, provenance, run):
        with self._lock:
            if getattr(self, "_receipt", None) is not None:
                raise RuntimeError("Nested ingestion is unsupported")
            self._receipt = provenance, run
            try:
                yield
            finally:
                self._receipt = None

    def _after_object_write(self, stored):
        super()._after_object_write(stored)
        receipt = getattr(self, "_receipt", None)
        if receipt is None:
            return
        prop, run = receipt
        if stored.id != prop.object_id or prop.property_iri not in stored.properties:
            raise ValueError("Inconsistent ingestion target")
        SQLiteProvenanceRepository.append_property_in(self._conn, prop)
        completed = run.model_copy(
            update={
                "completed_at": datetime.now(timezone.utc),
                "metadata": {
                    "object_sha256": _fingerprint(stored),
                    "object_version": stored.version,
                },
            }
        )
        SQLiteProvenanceRepository.add_transformation_in(self._conn, completed)
