import multiprocessing
import os
import sqlite3

import pytest

from cepio.model import OntologyObject
from cepio.repositories import ConcurrencyError
from examples.decision_evidence import _digest
from examples.decision_source_lineage import ingest_field, reconcile_ingestion
from test_atomic_source_ingestion import host, source


def perform(rt, *, query=False, principal="worker-A", key="1", version=1, revision="1"):
    env = source(revision)
    args = dict(
        expected_version=version,
        expected_envelope_sha256=_digest(env),
        principal=principal,
        request_id=key,
    )
    if query:
        return reconcile_ingestion(rt, "risk", "currentRiskScore", "score", env.reference, **args)
    return ingest_field(
        rt, "risk", "currentRiskScore", "score", env.reference, resolve=lambda _: env, **args
    )


def commit_then_exit(path):
    with host(path) as rt:
        perform(rt)
        os._exit(28)


def test_no_ack_then_other_writer_and_restart(tmp_path):
    path = tmp_path / "tenant"
    with host(path) as rt:
        rt.upsert_object(OntologyObject(id="risk", name="risk", type="Risk"))
        assert perform(rt, query=True) == {"status": "UNCONFIRMED"}
    proc = multiprocessing.get_context("spawn").Process(target=commit_then_exit, args=(path,))
    proc.start()
    proc.join(20)
    assert proc.exitcode == 28
    with host(path) as rt:
        assert perform(rt, query=True, principal="worker-B") == {"status": "UNCONFIRMED"}
        perform(rt, principal="worker-B", version=2, revision="2")
    with host(path) as rt:
        first = perform(rt, query=True)
        second = perform(rt, query=True, principal="worker-B", version=2, revision="2")
        assert (first["object_version"], second["object_version"]) == (2, 3)
        assert first["object_sha256"] != second["object_sha256"]
        assert perform(rt, query=True, key="never") == {"status": "UNCONFIRMED"}
        with pytest.raises(ValueError):
            perform(rt, query=True, revision="2")
        with pytest.raises(ConcurrencyError):
            perform(rt)
        # A reused key with a fresh base reaches the UNIQUE receipt constraint.
        # The object and both lineage writes must roll back with the collision.
        with pytest.raises(sqlite3.IntegrityError):
            perform(rt, version=3, revision="2")
        assert len(rt.object_history("risk")) == 3
        assert rt.get_object("risk").version == 3
        assert perform(rt, query=True) == first
        for table in ("cepio_property_provenance", "cepio_transformation_runs"):
            assert (
                rt.object_repository._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                == 2
            )
