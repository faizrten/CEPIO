from datetime import datetime, timedelta, timezone

import pytest

from cepio.application_contract import CEPIOApplicationService, ExecutionContext
from cepio.bootstrap import build_runtime
from cepio.model import ObjectRef, OntologyObject, Relationship
from cepio.policy import RolePolicyEngine
from examples.industrial_entity_passport import industrial_entity_passport

VALID = datetime(2020, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(params=["memory", "sqlite"])
def fixture(request, tmp_path):
    runtime = build_runtime(
        sqlite_path=tmp_path / "test.db" if request.param == "sqlite" else None,
        validate_types=False,
        validate_properties=False,
    )
    runtime.policy_engine = RolePolicyEngine(
        {
            "viewer": {
                "read_types": ["Asset", "Location"],
                "read_scopes": ["public"],
                "read_properties": {"Asset": ["tag"], "Location": ["tag"]},
            }
        }
    )
    for identity, kind in [("serial", "Asset"), ("position", "Location")]:
        runtime.upsert_object(
            OntologyObject(
                id=identity,
                type=kind,
                name=identity,
                properties={
                    "tag": "P-01",
                    "secret": "private",
                    "sharingScope": "public",
                    "validFrom": VALID.isoformat(),
                },
            )
        )
    old = runtime.object_history("position")[-1].transaction_time
    runtime.add_relationship(
        Relationship(
            id="installed",
            type="installedAt",
            valid_from=VALID,
            source=ObjectRef(id="serial", type="Asset"),
            target=ObjectRef(id="position", type="Location"),
        )
    )
    cutoff = runtime.relationship_history("installed")[-1].transaction_time
    context = ExecutionContext(actor_id="reader", actor_roles={"viewer"}, tenant_id="A")
    services = {"A": CEPIOApplicationService(runtime)}

    def read(identity="serial", at=cutoff, actor=context, allow=True):
        return industrial_entity_passport(
            identity,
            VALID,
            at,
            context=actor,
            tenant_service=lambda ctx: services[ctx.tenant_id],
            may_disclose_link=lambda ctx, rel: allow and rel.id == "installed",
        )

    return runtime, read, old, context


def test_historical_projection(fixture):
    runtime, read, old, _ = fixture
    before = read()
    assert before["subject"]["properties"] == {"tag": "P-01"}
    assert before["links"] == [
        {
            "direction": "out",
            "related": {"id": "position", "type": "Location"},
            "relationship_type": "installedAt",
        }
    ]
    assert read("position")["links"][0]["direction"] == "in"
    assert read(at=old)["links"] == []
    changed = runtime.get_object("serial").model_copy(deep=True)
    changed.properties["tag"] = "P-02"
    runtime.upsert_object(changed)
    assert read() == before
    assert read(at=runtime.object_history("serial")[-1].transaction_time)["subject"][
        "properties"
    ] == {"tag": "P-02"}


def test_current_rights_and_tenant(fixture):
    runtime, read, _, context = fixture
    assert read(allow=False)["links"] == []
    for identity in ("position", "serial"):
        changed = runtime.get_object(identity).model_copy(deep=True)
        changed.properties["sharingScope"] = "restricted"
        runtime.upsert_object(changed)
        if identity == "position":
            assert read()["links"] == []
    with pytest.raises(LookupError, match="Entity unavailable"):
        read()
    with pytest.raises(KeyError):
        read(actor=context.model_copy(update={"tenant_id": "B"}))
    with pytest.raises(PermissionError):
        read(actor=context.model_copy(update={"tenant_id": None}))


def test_cutoff_required(fixture):
    _, read, _, _ = fixture
    with pytest.raises(ValueError):
        read(at=datetime.now(timezone.utc) + timedelta(days=1))
    with pytest.raises(ValueError):
        read(at=datetime(2020, 1, 1))
