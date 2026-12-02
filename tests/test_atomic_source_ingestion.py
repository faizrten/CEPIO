import multiprocessing
import os
from contextlib import contextmanager

import pytest

from cepio.bootstrap import build_runtime
from cepio.model import OntologyObject
from cepio.platform_bindings import EvidenceEnvelope
from cepio.provenance import SQLiteProvenanceRepository
from cepio.repositories import ConcurrencyError
from examples.decision_evidence import _digest
from examples.decision_source_lineage import AtomicSourceRepository, ingest_field, source_for_field


@contextmanager
def host(path):
    runtime = build_runtime()
    repo = AtomicSourceRepository(path)
    ledger = SQLiteProvenanceRepository(path)
    runtime.object_repository = repo
    runtime.provenance_repository = ledger
    try:
        yield runtime
    finally:
        repo.close()
        ledger.close()


def source(revision):
    return EvidenceEnvelope(
        reference=dict(
            source_system="assessment",
            partition="A",
            record_kind="risk",
            record_id="r",
            record_version=revision,
        ),
        evidence={"score": {"1": 0.38, "2": 0.62}[revision]},
    )


def ingest(runtime, revision, expected):
    env = source(revision)
    return ingest_field(
        runtime,
        "risk",
        "currentRiskScore",
        "score",
        env.reference,
        resolve=lambda _: env,
        expected_version=expected,
        expected_envelope_sha256=_digest(env),
    )


def interrupted(path, table, event):
    with host(path) as runtime:
        conn = runtime.object_repository._conn
        conn.create_function("stop_writer", 0, lambda: os._exit(27))
        conn.execute(
            f"CREATE TEMP TRIGGER stop AFTER {event} ON {table} BEGIN SELECT stop_writer(); END"
        )
        ingest(runtime, "2", 2)


def verify(runtime, obj, revision):
    result = source_for_field(
        runtime, obj, "currentRiskScore", resolve=lambda ref: source(ref.record_version)
    )
    assert result == source(revision)


@pytest.mark.parametrize(
    "table,event",
    [
        ("objects", "UPDATE"),
        ("object_history", "INSERT"),
        ("cepio_property_provenance", "INSERT"),
        ("cepio_transformation_runs", "INSERT"),
    ],
)
def test_crash_after_write_retry_and_lost_ack(tmp_path, table, event):
    path = tmp_path / "tenant.db"
    with host(path) as rt:
        rt.upsert_object(OntologyObject(id="risk", type="Risk", name="risk"))
        ingest(rt, "1", 1)
    proc = multiprocessing.get_context("spawn").Process(
        target=interrupted, args=(path, table, event)
    )
    proc.start()
    proc.join(20)
    assert proc.exitcode == 27
    with host(path) as rt:
        prior = rt.get_object("risk")
        assert prior.version == 2
        verify(rt, prior, "1")
        assert len(rt.object_history("risk")) == 2
        for table_name in ("cepio_property_provenance", "cepio_transformation_runs"):
            assert (
                rt.object_repository._conn.execute(f"SELECT count(*) FROM {table_name}").fetchone()[
                    0
                ]
                == 1
            )
        substitute = source("2")
        substitute.evidence["score"] = 0.81
        with pytest.raises(ValueError, match="original ingestion request"):
            ingest_field(
                rt,
                "risk",
                "currentRiskScore",
                "score",
                substitute.reference,
                resolve=lambda _: substitute,
                expected_version=2,
                expected_envelope_sha256=_digest(source("2")),
            )
        verify(rt, ingest(rt, "2", 2), "2")
    with host(path) as rt:
        with pytest.raises(ConcurrencyError):
            ingest(rt, "2", 2)
        history = rt.object_history("risk")
        assert len(history) == 3
        verify(rt, history[1].object, "1")
        verify(rt, history[2].object, "2")
