"""SQLite reference adapter. Bind one database per tenant and one connection
per invocation. Trusted host callbacks authorize the entire decision and each
exact evidence envelope for the current principal and purpose throughout a read.
The supplied reference list is the complete declared input set for this capture.
"""

from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from cepio.domain_bindings import ExternalRecordReference
from cepio.model import Decision
from cepio.platform_bindings import EvidenceEnvelope
from cepio.repositories import SQLiteRepository
from cepio.passports.decision_evidence import EvidencePin, capture, replay
from cepio.passports.decision_record import decision_record


class DecisionHost(SQLiteRepository):
    """A private, request-local connection to an already initialized tenant store."""

    def __init__(self, path, *, read_only=False):
        if read_only:
            self._conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
            self._conn.row_factory = sqlite3.Row
        else:
            super().__init__(path)

    def initialize_manifest(self):
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS decision_input_sets "
            "(id TEXT PRIMARY KEY, cutoff TEXT NOT NULL, pins TEXT NOT NULL)"
        )

    def capture_inputs(
        self,
        decision: Decision,
        references: Sequence[ExternalRecordReference],
        resolve: Callable[[ExternalRecordReference], EvidenceEnvelope | None],
    ):
        inputs = []
        for ref in references:
            envelope = resolve(ref)
            if envelope is None or envelope.reference != ref:
                raise LookupError("Evidence unavailable")
            inputs.append((envelope.model_copy(deep=True), datetime.now(timezone.utc)))
        return self._save_inputs(decision, inputs)

    def _save_inputs(self, decision, inputs):
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if self.get_decision(decision.id) is not None:
                raise ValueError("Decision origin already exists")
            cutoff = datetime.now(timezone.utc)
            pins = []
            for envelope, seen in inputs:
                pin = capture(decision.id, envelope, available_at=seen, known_at=cutoff)
                pins.append([pin.reference_json, pin.sha256, seen.isoformat()])
            self._conn.execute(
                "INSERT INTO decision_input_sets VALUES (?,?,?)",
                (decision.id, cutoff.isoformat(), json.dumps(pins)),
            )
            # The existing save commits the input set, decision and first-save
            # trigger together. No work that could alter the record follows it.
            return super().save_decision(decision)

    def read_inputs(self, identity, authorize, resolve):
        origin = self.get_initial_decision(identity)
        if origin is None or not authorize(origin):
            raise LookupError("Decision unavailable")
        row = self._conn.execute(
            "SELECT cutoff,pins FROM decision_input_sets WHERE id=?", (identity,)
        ).fetchone()
        if row is None:
            raise LookupError("Decision unavailable")
        cutoff = datetime.fromisoformat(row["cutoff"])
        evidence = []
        for ref, digest, seen in json.loads(row["pins"]):
            pin = EvidencePin(identity, cutoff, datetime.fromisoformat(seen), ref, digest)
            evidence.append(
                replay(
                    identity, read_origin_pin=lambda _: pin, resolve_authorized=resolve
                ).model_dump(mode="json")
            )
        return {
            "origin": decision_record(identity, read_authorized_origin=lambda _: origin),
            "knowledge_cutoff": cutoff.isoformat(),
            "evidence": evidence,
        }


def read_for_tenant(context, identity, *, database_for, authorize, resolve):
    """database_for derives the path from trusted context, never a request path."""
    if not context.actor_id or not context.tenant_id:
        raise PermissionError("Authenticated tenant required")
    with closing(DecisionHost(database_for(context), read_only=True)) as host:
        return host.read_inputs(
            identity, lambda obj: authorize(context, obj), lambda ref: resolve(context, ref)
        )
