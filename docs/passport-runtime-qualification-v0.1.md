# Integrated Passport runtime qualification v0.1

**Scope:** explicit reference-host integration of Industrial Entity Passport,
Capability Passport and the original Decision Record. The default CEPIO host,
CONNECT release gate and governed maturity score are unchanged. This document
describes the candidate and its reproducible acceptance contract; the qualification
receipt identifies the tested revision and results.

## Problem and result

The three archived F4 readers worked independently. That did not prove that an
authenticated caller would receive the same entity, capability and original
Decision evidence through one runtime. Independent reads can accidentally join
different tenants, asset revisions, capability revisions or permission snapshots.

The opt-in composition binds the three views to one original Decision input
manifest. It reuses the existing CEPIO Skill dispatcher, application service,
bearer validator, request-local MCP actor, versioned evidence and SQLite reference
persistence. It introduces no native Passport class, industrial ontology concept,
model invocation, external action or new platform dependency.

`cepio.passport_transport.build_passport_qualification_app(boundary)` creates:

| Surface | Operation | Caller input |
| --- | --- | --- |
| REST | `POST /qualification/passports/read` | `{"decision_id":"existing-id"}` |
| Streamable HTTP MCP | `/mcp`, tool `cepio_read_passports` | The same Decision ID |

The factory is importable in the Core package. No production entry point mounts
it automatically. The capture/read implementations are installed under
`cepio.passports`, with the `examples/` modules retained as compatibility facades.
A deployer must supply and qualify its own trusted session factory. The
[existing-host composition](passport-host-composition-v0.1.md) provides a separate
explicit pre-start hook; there is no public write or execution operation in the
Passport composition.

## Binding and capture

The host selects an already-approved Skill, isolated tenant application service,
registry reader, Decision subject and valid time. `cepio.passports.passport_capture`
detaches and revalidates the invocation, actor context and expected Decision subject
before calling any host dependency. A precommit guard checks their invariance,
current registry view, selected entity and host revision before and after guard
callbacks. A changed or failed capture leaves no Decision or input manifest.

The captured binding is an ordinary `EvidenceEnvelope`, with `record_kind` equal to
`passport-binding`. It is committed with the Decision and original snapshot using
the existing atomic reference host. It records:

- The host-derived tenant and invocation Skill.
- Entity identity, type and exact version.
- Expected Decision subject, which can be a linked WorkOrder rather than the asset.
- Capability identity/version and SHA-256 of the entire disclosed Capability Passport.
- Explicit UTC valid time. The original manifest supplies the trusted local knowledge cutoff.

The complete Capability digest prevents a same-version registry edit from silently
relabeling the original Decision. Hashes detect changed content; their source and
the host's authorization still have to be trusted. Reading evidence does not prove
that it caused a recommendation. Undeclared evidence channels remain outside this
reference capture's guarantee.

## Read contract

`PassportQualificationBoundary` accepts only a Decision ID. Actor, tenant, role,
known-at time, source rights and qualification flags cannot be supplied in its JSON
request. REST and MCP supply one verified `ExecutionContext` through existing
CEPIO authentication code.

The trusted `open_session(context, decision_id)` context manager must provide:

| Method | Host obligation |
| --- | --- |
| `read_decision(id)` | Return the immutable original, original cutoff and exact original evidence, after checking current access to the full Decision and every envelope. |
| `read_entity(id, valid_at, known_at)` | Use a tenant-isolated application service; apply current object, property, endpoint and source-purpose rights to historical content. |
| `read_capability(id, version)` | Return the current authorized registry projection for that exact declared revision, including authorized evidence references. |
| `revision()` | Return a bounded stable token that changes whenever relevant data, registry, principal, policy or source rights change. |

The host must stabilize its data and authorization for the session using an
appropriate transaction or lock. The boundary compares two complete detached
projections and checks the revision before, between and after them. These checks
detect drift; they do not establish a distributed atomic authorization snapshot.

The boundary verifies the captured tenant/reference/hash, original Decision and
subject, entity identity/version/times, declared Skill and full Capability digest.
Any missing, denied, substituted, inconsistent or changed component withholds the
entire bundle. Normalized failures do not disclose source IDs, paths or exceptions.

Outputs retain these explicit ceilings:

```json
{
  "schema_version": "0.1",
  "scope": "REFERENCE_HOST_ONLY",
  "execution_authority": "NONE"
}
```

The Capability Passport continues to report method-version verification and
runtime applicability as `NOT_ASSESSED`. Registry maturity is a disclosed registry
statement, not authorization or independently proven engineering competence.

## Bounded transport

Defaults are four simultaneous composite reads, 30 authenticated attempts per
actor/tenant per 60-second window and 120 total attempts per process/window. Request
bodies in this standalone application are limited to 16,384 bytes; serialized
results to 262,144 bytes; evidence
manifests to 256 envelopes. These are local ceilings, not availability guarantees.
The process does not supply a distributed limiter or a slow-request deadline.

The existing host's shared MCP composition bounds the selected Passport tool's
parameters after SDK parsing and before boundary execution, rather than applying
the standalone raw-request cap to unrelated tools. See its
[transport limits](passport-host-composition-v0.1.md#identity-authorization-and-limits).

Both transports use the existing signed-token validator. MCP reuses the existing
actor-binding middleware, host/origin protection and request-local context. Its
tool is explicitly read-only and non-destructive. The SDK session manager is
recreated on each app lifespan. Malformed arguments and tool exceptions are
normalized without echoing private input.

## Recovered predecessors

All F4 predecessors were recovered from their source bundles and verified against
Git objects rooted at Core main `738467348039263cbbbb654422b61c570efc3858`.

| Component | Archived head |
| --- | --- |
| Industrial Entity reader | `dc8f9d8d679d69dcc96a63bb27be1fe26fd48ef3` |
| Capability reader | `34d1ac2cb01fbfe6fdf75f033cfc9c774e61dd29` |
| Exact Decision evidence | `bbe0e6d62615541e95adcbc045da14f326a15b9c` |
| Cumulative Decision, Skill capture, lineage, atomic ingestion and lost-ack recovery | `327fd2f1f3d3608ff5956236053ddb0a8524b075` |

The cumulative branch already included atomic Decision capture and recovery. This
increment integrates it; it does not claim those features were newly invented.
The F3/F5 competing-method programme is separate and is not needed to run this
Passport transport. Its protected labels and evaluation corpus are not published
by this change.

## Persistence and migration boundary

The recovered SQLite implementation adds a `decision_origins` table and first-save
trigger. Existing Decisions without a captured origin remain unavailable to the
historical reader; no earlier history is synthesized. Normal current Decision
reads and updates retain their previous contract. Property history now commits
inside the same transaction as its object revision; optional source receipts can
join that transaction.

The explicit reference Decision host also initializes `decision_input_sets`.
Production migration, PostgreSQL transaction parity and multi-host recovery have
not been qualified by these SQLite checks. Do not mount this factory against a
shared writable runtime or pass a repository, source credentials or callback
configuration to a model.

## Reproduction and tests

Install the existing project development extras using a supported Python version,
then run from the repository root:

```bash
python -m pip install -e '.[dev]'
python -m pytest -q tests/test_passport_qualification_boundary.py tests/test_passport_capture_qualification.py tests/test_passport_protocol_qualification.py tests/test_passport_process_qualification.py
```

The process test starts local HTTP servers and a synthetic JWKS issuer. It uses
real TCP, signature verification and production bearer-validation code without
mocking the validator or key retrieval. Two successive server processes reopen
the same SQLite Decision and source archive. A third process serves a second
tenant with deliberately colliding local IDs. Original replay survives source
correction; current source revocation blocks both protocols. The separate protocol suite
replaces only key discovery with an ephemeral key and exercises invalid claims,
cross-actor isolation, body bounds and component revocation during assembly.

The reference host seeds K-201 as a synthetic Compressor and the capture guard
suite exercises P-101 as a Pump. Neither asset ID appears in the Core boundary.
Two tenant databases deliberately contain the same Decision ID to expose unsafe
joining by local identifier. Fixtures, sources, identities and assumptions are
disclosed test data, not independent industrial holdouts.

## Exit gates that remain open

1. Qualified production host bindings for complete property/source-purpose rights,
   evidence retention and stable authorization across workers.
2. A reviewed migration and transactional capture/replay proof on the intended
   PostgreSQL or other deployed persistence backend.
3. An exact deployed artifact and configuration, real Entra tenant verification,
   tenant isolation and rollback evidence on that deployment.
4. Studio or external companion acceptance against the deployed endpoint; this
   change supplies no Studio UI acceptance or cloud deployment receipt.
5. Industrial method qualification and independent outcome/uplift evaluation.

Passing these local tests advances integrated reference-runtime conformance. It
does not close production qualification, CONNECT, F5 industrial competence or
the governed maturity scorecard.
