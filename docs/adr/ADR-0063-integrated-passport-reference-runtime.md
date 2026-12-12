# ADR-0063 — Integrated Passport reference runtime

Status: proposed for bounded reference-runtime qualification; no production endpoint admission.

## Context

The archived Industrial Entity Passport, Capability Passport and Decision Record
readers did not establish that one authenticated request could safely join their
results. Independently resolving the three views could mix tenant partitions,
entity versions, registry content or authorization snapshots. The cumulative
Decision implementation already captured exact Skill reads and original evidence;
this increment composes that work rather than creating a second execution runtime.

## Decision

Expose an explicitly selected, read-only reference application factory. REST and
Streamable HTTP MCP call one bounded Passport boundary using existing CEPIO
authentication and request-local actor binding. The only caller-selected value is
an existing Decision ID. The default host, current application contracts and tool
lists remain unchanged.

The trusted capture adapter pins tenant, entity version, Decision subject, Skill,
valid time and the complete Capability Passport digest as an ordinary envelope in
the original Decision manifest. It detaches invocation, context and subject before
callbacks and rechecks them before commit. It does not introduce a canonical
Passport ontology type or industrial method. Registry statements cannot authorize
execution or establish competence.

The trusted session factory owns tenant isolation, current object/property/source
rights, evidence retention and a stable authorization/data snapshot. The boundary
checks exact binding, history and registry consistency twice with revision checks
around assembly. Missing, denied or changed inputs withhold the complete response.
Double reads and hashes detect drift; they cannot replace a host transaction,
authenticate a source or create a distributed authorization guarantee.

## Persistence and compatibility

The recovered SQLite first-save origin table and trigger preserve the original
Decision before later updates. Existing rows without such an origin remain
unavailable to historical replay; no origin is backfilled from current state.
Object history and optional provenance/source receipts execute through the same
transaction as the corresponding object write, so an error rolls back the whole
revision. Original public method signatures and explicit base-repository behavior
are preserved. The reference Decision host initializes its input manifest table
explicitly. No deployed database is migrated by this change.

The generic persistence changes affect sensitive paths and are high risk. Existing
quality, security, governance, compatibility, coverage and publication gates remain
enforced. This ADR supplies the architectural rationale; it does not waive any
required check or maintainer review.

## Limits and consequences

The reference transport bounds request/response size, evidence count, concurrent
reads and per-process admission. It adds no runtime dependency, model call, cloud
service, public write operation or external industrial side effect. Tenant/source
credentials, repositories and callback configuration remain host-owned.

Qualification uses disclosed synthetic fixtures, actual CEPIO Skill dispatch,
SQLite persistence, signed tokens and both HTTP transports. Separate local server
processes and a local JWKS issuer exercise real signature/key retrieval, restart,
tenant separation, original replay after correction and current source revocation.
These checks do not qualify a real Entra tenant, Azure deployment, PostgreSQL,
multi-worker permission stabilization, Studio UI or industrial decision quality.

The public change contains generic interoperability/runtime code and sanitized
examples. Protected Industry IQ algorithms, F3/F5 evaluation corpora and customer
information remain outside this change. Product release status, CONNECT and the
governed scorecard do not advance.

## Evidence

- [Runtime contract and remaining gates](../passport-runtime-qualification-v0.1.md)
- [Predecessor host/protocol boundary](ADR-0052-offline-relationship-host-protocol-qualification.md)
- Tests: `test_passport_qualification_boundary.py`,
  `test_passport_capture_qualification.py`, `test_passport_protocol_qualification.py`
  and `test_passport_process_qualification.py` under `tests/`.
