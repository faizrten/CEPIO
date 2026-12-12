from contextlib import closing
import multiprocessing
import os

import pytest

from cepio.application_contract import ExecutionContext
from cepio.model import Decision, ObjectRef
from cepio.platform_bindings import EvidenceEnvelope
from examples.atomic_decision_replay import DecisionHost, read_for_tenant


def envelope(name):
    return EvidenceEnvelope(
        reference=dict(
            source_system="ledger", record_kind="meter", record_id=name, record_version="1"
        ),
        evidence={"value": name},
    )


def decision(name):
    return Decision(
        id="d",
        subject=ObjectRef(id="asset", type="Asset"),
        observations=[name],
        problem="inspect?",
        recommendation="inspect",
    )


def interrupt(path, table):
    with closing(DecisionHost(path)) as host:
        host._conn.create_function("interrupt_capture", 0, lambda: os._exit(29))
        host._conn.execute(
            f"CREATE TEMP TRIGGER interrupt AFTER INSERT ON {table} "
            "BEGIN SELECT interrupt_capture(); END"
        )
        host.capture_inputs(
            decision("A"), [envelope("A").reference], lambda ref: envelope(ref.record_id)
        )


@pytest.mark.parametrize("table", ["decision_input_sets", "decisions", "decision_origins"])
def test_process_loss_then_restart(tmp_path, table):
    path = tmp_path / "tenant.db"
    with closing(DecisionHost(path)) as host:
        host.initialize_manifest()
    process = multiprocessing.get_context("spawn").Process(target=interrupt, args=(path, table))
    process.start()
    process.join(20)
    assert process.exitcode == 29
    with closing(DecisionHost(path)) as host:
        assert host.get_initial_decision("d") is None and host.get_decision("d") is None
        assert host._conn.execute("SELECT count(*) FROM decision_input_sets").fetchone()[0] == 0
        host.capture_inputs(decision("A"), [envelope("A").reference], lambda ref: envelope("A"))


def test_tenant_restart_revocation_and_complete_set(tmp_path):
    paths = {name: tmp_path / name for name in ("A", "B")}
    for tenant, path in paths.items():
        with closing(DecisionHost(path)) as host:
            host.initialize_manifest()
            refs = [envelope(key).reference for key in (tenant, "shared")]
            host.capture_inputs(decision(tenant), refs, lambda ref: envelope(ref.record_id))
            with pytest.raises(ValueError):
                host.capture_inputs(decision("replacement"), [], lambda ref: None)
    grants = {"A", "B", "shared"}

    def read(tenant):
        ctx = ExecutionContext(actor_id="engineer", tenant_id=tenant)
        return read_for_tenant(
            ctx,
            "d",
            database_for=lambda c: paths[c.tenant_id],
            authorize=lambda c, obj: c.tenant_id in grants,
            resolve=lambda c, ref: envelope(ref.record_id) if ref.record_id in grants else None,
        )

    for tenant in paths:
        result = read(tenant)
        assert result["origin"]["observations"] == [tenant]
        assert [e["evidence"]["value"] for e in result["evidence"]] == [tenant, "shared"]
    grants.remove("shared")
    with pytest.raises(LookupError):
        read("A")
    grants.remove("B")
    with pytest.raises(LookupError):
        read("B")
