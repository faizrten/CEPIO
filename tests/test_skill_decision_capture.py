from contextlib import closing

from cepio.application_contract import SkillEvaluationStatus
from examples.governed_decision_capture import InvocationRepository
from examples.skill_decision_capture import evaluate_with_capture
from test_application_contract_v02 import (
    application_service,
    invocation,
    recommender_context,
    seed_deferral_case,
)
from cepio.skill_dispatch import SkillCandidate, dispatch_skill
from cepio.maintenance_deferral_skill import maintenance_deferral_skill_spec
from cepio.platform_bindings import EvidenceEnvelope
import pytest
import json


def test_existing_deferral_skill_records_nested_graph_reads(tmp_path):
    runtime = seed_deferral_case()
    service = application_service(runtime)
    ctx = recommender_context().model_copy(update={"tenant_id": "A"})
    with closing(InvocationRepository(tmp_path / "tenant")) as repo:
        repo.initialize_manifest()
        runtime.decision_repository = repo
        request = invocation()
        spec = maintenance_deferral_skill_spec()
        dispatched = dispatch_skill(
            runtime,
            [SkillCandidate(spec.skill_id, "BOUND", spec)],
            actor_id=ctx.actor_id,
            actor_roles=set(ctx.actor_roles),
            matches=lambda key: key == request.skill_id,
            dispatch=lambda _: evaluate_with_capture(request, ctx, service_for=lambda _: service),
        )
        assert dispatched.status == "DISPATCHED"
        result = dispatched.output
        assert result.status == SkillEvaluationStatus.completed
        row = repo._conn.execute(
            "SELECT pins FROM decision_input_sets WHERE id=?", (result.decision.id,)
        ).fetchone()
        refs = [json.loads(ref) for ref, digest, seen in json.loads(row[0])]
        assert {r["record_id"] for r in refs if r["record_kind"] == "object-read"} == {
            "OBS-101",
            "RISK-101",
            "P-101",
            "WO-101",
        }
        assert [r["record_id"] for r in refs if r["record_kind"] == "relationships-out"] == [
            "P-101",
            "P-101",
        ]
        assert all(r["partition"] == "A" and r["source_system"] == "CEPIO" for r in refs)

        def resolve_local(ref):
            if ref.record_kind == "object-read":
                data = {"object": runtime.get_object(ref.record_id).model_dump(mode="json")}
            else:
                edges = runtime.object_repository.get_relationships(ref.record_id, direction="out")
                data = {"relationships": [edge.model_dump(mode="json") for edge in edges]}
            return EvidenceEnvelope(reference=ref, evidence=data)

        record = repo.read_inputs(result.decision.id, lambda _: True, resolve_local)
        assert record["origin"]["recommended_action"] == "DeferWorkOrder"
        assert len(record["evidence"]) == len(refs)
        with pytest.raises(LookupError):
            repo.read_inputs(
                result.decision.id,
                lambda _: True,
                lambda ref: None if ref.record_id == "RISK-101" else resolve_local(ref),
            )
        risk = runtime.get_object("RISK-101")
        risk.properties["hardConstraint"] = True
        runtime.upsert_object(risk)
        with pytest.raises(ValueError):
            repo.read_inputs(result.decision.id, lambda _: True, resolve_local)
        second = evaluate_with_capture(request, ctx, service_for=lambda _: service)
        assert second.decision.recommended_action is None
        blocked = evaluate_with_capture(
            invocation(risk_id="missing"), ctx, service_for=lambda _: service
        )
        assert blocked.status == SkillEvaluationStatus.failed
        assert len(repo.list_decisions()) == 2
