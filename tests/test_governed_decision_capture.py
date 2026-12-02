from contextlib import closing
import pytest
from cepio.application_contract import CEPIOApplicationService, DecisionProposal, ExecutionContext
from cepio.bootstrap import build_runtime
from cepio.model import ObjectRef, OntologyObject
from cepio.policy import RolePolicyEngine
from cepio.platform_bindings import EvidenceEnvelope
from examples.governed_decision_capture import InvocationRepository, propose_from_method


@pytest.fixture
def host(tmp_path):
    with closing(InvocationRepository(tmp_path / "tenant")) as repo:
        repo.initialize_manifest()
        runtime = build_runtime(validate_types=False, validate_properties=False)
        runtime.decision_repository = repo
        runtime.upsert_object(OntologyObject(id="serial", type="Asset", name="asset"))
        runtime.register_decision("inspect", allowed_subject_types={"Asset"})
        runtime.policy_engine = RolePolicyEngine(
            {"reader": {"read_types": ["Asset"], "decisions": ["inspect"]}}
        )
        yield repo, CEPIOApplicationService(runtime)


def exercise(host, *, role="reader", denied=False, wrong_type=False):
    repo, service = host
    subject = ObjectRef(id="serial", type="Asset")
    context = ExecutionContext(tenant_id="A", actor_id="operator", actor_roles={role})

    def sample(key):
        return EvidenceEnvelope(
            reference=dict(
                record_id=key, record_kind="sample", record_version="1", source_system="historian"
            ),
            evidence={"v": 2 if key == "selector" else 7},
        )

    calls = []

    def resolve(ctx, ref):
        calls.append(ref.record_id)
        if denied:
            return None
        return sample(ref.record_id)

    def method(read):
        try:
            selector = read(sample("selector").reference)
            reading = read(sample("high" if selector.evidence["v"] == 2 else "low").reference)
            result = reading.evidence["v"]
            reading.evidence["v"] = 99
        except LookupError:
            result = 0
        return DecisionProposal(
            subject=subject,
            decision_type=None if wrong_type else "inspect",
            problem="inspect?",
            recommendation=str(result),
        )

    stored = propose_from_method(
        context, subject, "inspect", service_for=lambda _: service, method=method, resolve=resolve
    )
    assert calls == ["selector", "high"]
    view = repo.read_inputs(stored.id, lambda _: True, lambda ref: sample(ref.record_id))
    assert view["origin"]["created_by"] == "operator"
    assert view["origin"]["recommendation"] == "7"
    assert [e["reference"]["record_id"] for e in view["evidence"]] == calls
    assert view["evidence"][1]["evidence"]["v"] == 7


def test_execution_reads_are_saved(host):
    exercise(host)


@pytest.mark.parametrize(
    "opts,error",
    [
        ({"role": "outsider"}, PermissionError),
        ({"wrong_type": True}, ValueError),
        ({"denied": True}, ValueError),
    ],
)
def test_failed_invocation_writes_nothing(host, opts, error):
    with pytest.raises(error):
        exercise(host, **opts)
    assert host[0].list_decisions() == []
    assert host[0]._conn.execute("SELECT count(*) FROM decision_input_sets").fetchone()[0] == 0
