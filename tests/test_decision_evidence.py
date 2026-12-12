from datetime import datetime, timezone, timedelta

import pytest
from examples.decision_evidence import capture, replay
from cepio.platform_bindings import EvidenceEnvelope

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def evidence():
    return EvidenceEnvelope(
        reference=dict(
            source_system="historian",
            record_kind="sample",
            record_id="p",
            record_version="1",
            partition="A",
        ),
        evidence={"value": 9},
    )


def pin():
    return capture("d", evidence(), available_at=NOW, known_at=NOW)


def test_current_permission_and_exact_cutoff():
    def read():
        return replay(
            "d", read_origin_pin=lambda _: pin(), resolve_authorized=lambda ref: available
        )

    available = evidence()
    assert read() == available
    available = None
    with pytest.raises(LookupError):
        read()


@pytest.mark.parametrize(
    "field,value", [("partition", "B"), ("record_version", "2"), ("value", 10)]
)
def test_revision_partition_and_payload_substitution(field, value):
    changed = evidence()
    if field == "value":
        changed.evidence[field] = value
    else:
        changed.reference = changed.reference.model_copy(update={field: value})
    with pytest.raises(ValueError):
        replay("d", read_origin_pin=lambda _: pin(), resolve_authorized=lambda ref: changed)


def test_late_arrival_old_source_time():
    old = evidence()
    old.evidence["source_time"] = "1999-01-01"
    with pytest.raises(ValueError):
        capture("d", old, available_at=NOW + timedelta(microseconds=1), known_at=NOW)


def test_wrong_decision_cannot_resolve():
    with pytest.raises(LookupError):
        replay("other", read_origin_pin=lambda _: pin(), resolve_authorized=lambda _: pytest.fail())


@pytest.mark.parametrize("field", ["source_system", "record_kind", "record_id"])
def test_blank_source_identity(field):
    incomplete = evidence()
    incomplete.reference = incomplete.reference.model_copy(update={field: " "})
    with pytest.raises(ValueError):
        capture("d", incomplete, available_at=NOW, known_at=NOW)
