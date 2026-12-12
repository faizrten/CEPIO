"""Explicit base writes retain baseline semantics; temporal writes stay atomic."""

from contextlib import closing
import sqlite3

import pytest

from cepio.model import OntologyObject
from cepio.repositories import SQLiteRepository
from cepio.temporal import TemporalSQLiteRepository


def test_explicit_base_recreation_cannot_replace_retained_history(tmp_path):
    with closing(TemporalSQLiteRepository(tmp_path / "history.db")) as repo:
        original = repo.upsert_object(OntologyObject(id="asset", type="Asset", name="Original"))
        history = repo.object_history("asset")
        repo._conn.execute("DELETE FROM objects WHERE id='asset'")
        repo._conn.commit()
        recreated = SQLiteRepository.upsert_object(
            repo, OntologyObject(id="asset", type="Asset", name="Recreated")
        )
        assert recreated.version == 1
        assert repo.get_object("asset").name == "Recreated"
        assert repo.object_history("asset") == history
        assert repo.get_object_at("asset", original.updated_at) == original
        assert not repo._record_object_history


def test_history_failure_rolls_back_object_and_clears_recording_scope(tmp_path):
    with closing(TemporalSQLiteRepository(tmp_path / "history.db")) as repo:
        repo._conn.executescript("""
            CREATE TRIGGER reject_history AFTER INSERT ON object_history
            BEGIN SELECT RAISE(ABORT, 'synthetic history failure'); END;
        """)
        obj = OntologyObject(id="asset", type="Asset", name="Original")
        with pytest.raises(sqlite3.IntegrityError, match="synthetic history failure"):
            repo.upsert_object(obj)
        assert repo.get_object("asset") is None
        assert repo.object_history("asset") == []
        assert not repo._conn.in_transaction and not repo._record_object_history

        # A prior failed temporal write cannot accidentally enlist a subsequent
        # explicit base write in the failed history hook.
        stored = SQLiteRepository.upsert_object(repo, obj)
        assert stored.version == 1 and repo.object_history("asset") == []
        repo._conn.execute("DROP TRIGGER reject_history")
        revised = repo.upsert_object(
            stored.model_copy(update={"name": "Updated"}), expected_version=1
        )
        assert revised.version == 2
        assert [row.object for row in repo.object_history("asset")] == [revised]
        assert not repo._record_object_history
