from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from cepio.model import Decision, ObjectRef
from cepio.repositories import InMemoryRepository, SQLiteRepository


class DecisionOriginTests(unittest.TestCase):
    def check_replay(self, repo):
        decision = Decision(
            id="d",
            subject=ObjectRef(id="pump", type="Asset"),
            problem="Investigate?",
            observations=["signal-v1"],
            recommendation="Inspect",
        )
        repo.save_decision(decision)
        decision.observations.append("late evidence")
        decision.outcome = "repaired"
        repo.save_decision(decision)
        original = repo.get_initial_decision("d")
        self.assertEqual(original.observations, ["signal-v1"])
        self.assertIsNone(original.outcome)
        self.assertEqual(repo.get_decision("d").outcome, "repaired")
        original.observations.clear()
        self.assertEqual(repo.get_initial_decision("d").observations, ["signal-v1"])
        self.assertIsNone(repo.get_initial_decision("missing"))

    def test_memory(self):
        self.check_replay(InMemoryRepository())

    def test_sqlite_restart_and_legacy(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            repo = SQLiteRepository(path)
            self.check_replay(repo)
            repo.close()
            repo = SQLiteRepository(path)
            self.assertIsNone(repo.get_initial_decision("d").outcome)
            # Simulate a row predating origin capture.
            repo._conn.execute("DELETE FROM decision_origins WHERE id='d'")
            repo._conn.commit()
            repo.close()
            repo = SQLiteRepository(path)
            repo.save_decision(repo.get_decision("d"))
            self.assertIsNone(repo.get_initial_decision("d"))
            repo.close()

    def test_outcome_is_separately_linked(self):
        from examples.decision_record import decision_record, linked_outcome
        from cepio.model import AuditEntry
        from cepio.kinetic_external import WorkflowOutcome

        repo = InMemoryRepository()
        self.check_replay(repo)
        record = decision_record("d", read_authorized_origin=repo.get_initial_decision)
        self.assertNotIn("outcome", record)
        self.assertEqual(record["observations"], ["signal-v1"])
        origin = repo.get_initial_decision("d")
        audit = AuditEntry(
            action_id="a",
            decision_id="d",
            workflow_instance_id="w",
            target=origin.subject,
            actor_id="test",
            action_type="inspect",
            status="executed",
            message="ok",
        )
        outcome = WorkflowOutcome(
            workflow_instance_id="w",
            definition_id="def",
            definition_version="1",
            step_id="s",
            subject=origin.subject,
            action_id="a",
            external_execution_id="exec",
            status="verified",
        )

        def reader(identity):
            return origin, audit, outcome

        self.assertEqual(linked_outcome("d", read_authorized_link=reader)["outcome_id"], outcome.id)
        wrong = audit.model_copy(update={"decision_id": "another"})
        with self.assertRaises(LookupError):
            linked_outcome("d", read_authorized_link=lambda _: (origin, wrong, outcome))
        with self.assertRaises(LookupError):
            decision_record("d", read_authorized_origin=lambda _: None)
