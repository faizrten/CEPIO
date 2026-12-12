from contextlib import closing
import pytest

from cepio.platform_bindings import EvidenceEnvelope
from examples.decision_source_lineage import ingest_field, source_for_field
from examples.skill_decision_capture import evaluate_with_capture
from examples.governed_decision_capture import InvocationRepository
from test_application_contract_v02 import (
    application_service,
    invocation,
    recommender_context,
    seed_deferral_case,
)


def test_correction_replays_original_exact_source(tmp_path):
    rt = seed_deferral_case()
    service = application_service(rt)
    ctx = recommender_context().model_copy(update={"tenant_id": "A"})
    archive = {}

    def add(version, score):
        env = EvidenceEnvelope(
            reference=dict(
                source_system="assessment-store",
                record_kind="risk",
                record_id="assess-1",
                partition="A",
                record_version=version,
            ),
            evidence={"score": score},
        )
        archive[version] = env
        return ingest_field(
            rt, "RISK-101", "currentRiskScore", "score", env.reference, resolve=resolve
        )

    def resolve(ref):
        return archive.get(ref.record_version)

    def upstream(obj):
        return (
            [source_for_field(rt, obj, "currentRiskScore", resolve=resolve)]
            if obj.type == "Risk"
            else []
        )

    def read(ref):
        if ref.source_system != "CEPIO":
            return resolve(ref)
        if ref.record_kind == "object-read":
            # Select the exact historical payload; the Decision reader validates its digest.
            import hashlib
            import json

            for s in rt.object_history(ref.record_id):
                data = {"object": s.object.model_dump(mode="json")}
                if (
                    hashlib.sha256(
                        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
                    ).hexdigest()
                    == ref.record_version
                ):
                    return EvidenceEnvelope(reference=ref, evidence=data)
            return None
        edges = rt.object_repository.get_relationships(ref.record_id, direction="out")
        return EvidenceEnvelope(
            reference=ref, evidence={"relationships": [e.model_dump(mode="json") for e in edges]}
        )

    with closing(InvocationRepository(tmp_path / "tenant")) as repo:
        rt.decision_repository = repo
        repo.initialize_manifest()

        def decide():
            return evaluate_with_capture(
                invocation(), ctx, service_for=lambda _: service, upstream_for=upstream
            ).decision

        original = add("1", 0.38)
        first = decide()
        add("2", 0.62)
        second = decide()
        for decision, v, score in [(first, "1", 0.38), (second, "2", 0.62)]:
            record = repo.read_inputs(decision.id, lambda _: True, read)
            sources = [
                e
                for e in record["evidence"]
                if e["reference"]["source_system"] == "assessment-store"
            ]
            assert sources and all(
                e["reference"]["record_version"] == v and e["evidence"]["score"] == score
                for e in sources
            )
            assert f"{score:.3f}" in record["origin"]["observations"][0]
        archive["1"].evidence["score"] = 0.62
        with pytest.raises(ValueError):
            repo.read_inputs(first.id, lambda _: True, read)
        with pytest.raises(ValueError):
            upstream(original)
        del archive["1"]
        with pytest.raises(LookupError):
            repo.read_inputs(first.id, lambda _: True, read)


def test_missing_mapping_receipt_blocks_skill(tmp_path):
    runtime = seed_deferral_case()
    ctx = recommender_context().model_copy(update={"tenant_id": "A"})
    service = application_service(runtime)

    def required(obj):
        if obj.type != "Risk":
            return []
        return [
            source_for_field(
                runtime,
                obj,
                "currentRiskScore",
                resolve=lambda _: pytest.fail("No verified mapping"),
            )
        ]

    with closing(InvocationRepository(tmp_path / "tenant")) as repo:
        repo.initialize_manifest()
        runtime.decision_repository = repo
        result = evaluate_with_capture(
            invocation(), ctx, service_for=lambda _: service, upstream_for=required
        )
        assert result.status.value == "failed"
        assert repo.list_decisions() == []
