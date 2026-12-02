"""Offline exact-revision replay for trusted Decision origin and binding adapters.

Capture runs inside the host decision transaction. The host supplies the ledger
availability time and knowledge cutoff, authenticates the pin on read, and
authorizes the entire resolved reference and payload for the current principal,
tenant and purpose. A digest alone provides no authentication or source rights.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json

from cepio.domain_bindings import ExternalRecordReference
from cepio.platform_bindings import EvidenceEnvelope


@dataclass(frozen=True)
class EvidencePin:
    decision_id: str
    known_at: datetime
    available_at: datetime
    reference_json: str
    sha256: str


def _digest(envelope: EvidenceEnvelope) -> str:
    payload = json.dumps(
        envelope.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return sha256(payload.encode()).hexdigest()


def capture(
    decision_id: str, envelope: EvidenceEnvelope, *, available_at: datetime, known_at: datetime
) -> EvidencePin:
    ref = envelope.reference
    if not all(part.strip() for part in (ref.source_system, ref.record_kind, ref.record_id)):
        raise ValueError("Complete source record identity required")
    if not decision_id.strip() or ref.record_version is None or not str(ref.record_version).strip():
        raise ValueError("Decision identity and exact evidence revision required")
    if available_at.utcoffset() is None or known_at.utcoffset() is None or available_at > known_at:
        raise ValueError("Evidence availability at the decision cutoff is unproven")
    return EvidencePin(
        decision_id,
        known_at,
        available_at,
        json.dumps(ref.model_dump(mode="json"), sort_keys=True),
        _digest(envelope),
    )


def replay(
    decision_id: str,
    *,
    read_origin_pin: Callable[[str], EvidencePin | None],
    resolve_authorized: Callable[[ExternalRecordReference], EvidenceEnvelope | None],
) -> EvidenceEnvelope:
    """Each call requires a fresh trusted origin and current disclosure decision."""
    pin = read_origin_pin(decision_id)
    if pin is None or pin.decision_id != decision_id:
        raise LookupError("Evidence unavailable")
    reference = ExternalRecordReference.model_validate_json(pin.reference_json)
    envelope = resolve_authorized(reference)
    if envelope is None:
        raise LookupError("Evidence unavailable")
    snapshot = envelope.model_copy(deep=True)
    if capture(decision_id, snapshot, available_at=pin.available_at, known_at=pin.known_at) != pin:
        raise ValueError("Evidence differs from the decision origin")
    return snapshot
