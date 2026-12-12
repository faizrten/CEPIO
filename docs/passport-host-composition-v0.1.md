# Installed Passport readers and existing-host composition v0.1

**Scope:** installed reference-runtime closure and explicit composition on the
existing Core host. This increment does not provide a production tenant/source
authorizer, a PostgreSQL capture adapter, or a deployed Passport endpoint.

## Observable result

The reusable reader, evidence and capture code is installed under
`cepio.passports`. Its runtime imports no longer depend on `examples/` or the test
checkout. The original example modules remain compatibility facades for the same
definitions. The persistence implementations retain their qualified SQLite scope.

| Installed modules | Responsibility |
| --- | --- |
| `industrial_entity_passport`, `capability_passport` | Project host-authorized historical entities and exact registry revisions. |
| `decision_record`, `decision_evidence` | Project the original Decision and validate exact retained evidence. |
| `atomic_decision_replay` | SQLite original input manifest and tenant-selected replay. |
| `governed_decision_capture`, `skill_decision_capture`, `passport_capture` | Request-local governed capture, observed inputs, sealed Passport binding and precommit guard. |
| `decision_source_lineage` | Existing SQLite source ingestion, provenance and lost-ack reconciliation. |

All names in this table are relative to `cepio.passports`. Moving the code does
not turn its trusted callbacks into policy implementations or qualify a different
storage backend. The SQLite repository guards remain enforced.

## Explicit configuration of the existing host

`cepio.host_api.configure_host_passports(boundary, max_request_bytes=16_384)`
accepts an already constructed `PassportQualificationBoundary` from trusted host
code. Call it once before the existing application's first lifespan starts. A
second configuration or configuration after startup is rejected. The setting
remains fixed across subsequent lifespans of that application.

Without this call, the normal `/api/v1`, `/management/v1` and `/mcp` inventory
retains its existing behavior. Configuration adds the fixed
`POST /qualification/passports/read` route before the root MCP mount and registers
`cepio_read_passports` on the existing MCP server. The host continues to own one
MCP actor provider, authentication middleware and session manager per lifespan.
It does not mount the standalone Passport application inside another MCP app.

The shared server retains its existing governed tools, including action tools.
The added Passport tool is read-only; its output grants no authority to invoke
those other tools. Their existing policy and approval requirements still apply.

The public API's `/api/v1` OpenAPI contract remains separate from the reference
qualification route. Existing application and Management operations do not gain
Passport authority. This configuration API mutates the existing host assembly;
it is not a factory for independently isolated copies of its global runtime.

For a separately owned host, `build_passport_router` and
`register_passport_mcp_tool` in `cepio.passport_transport` provide the same route
and tool registration. The composing host owns authentication and lifecycle and
must supply the verified request actor. The original
`build_passport_qualification_app` remains available for standalone reference
qualification.

## Identity, authorization and limits

Both Core surfaces use the existing signed-token validator and request-local
actor binding. Caller input remains only `{"decision_id":"existing-id"}`. Tenant,
actor, source URLs, repositories, authorizers, registry callbacks and qualification
claims cannot be selected by request fields. There is no environment flag that
creates a missing trusted session or grants broad default rights.

The injected session factory must retain all obligations in the
[integrated runtime contract](passport-runtime-qualification-v0.1.md): complete
current object/property/relationship/source-purpose/Capability disclosure rights,
exact original records, retained evidence, tenant partitioning and stable data
and authorization throughout the read. Missing support must refuse disclosure.
The generic boundary cannot infer these authorities from a database URL.

The REST route enforces its request-byte limit before body parsing. The standalone
Passport application also retains its whole-request limit for MCP. On the shared
MCP endpoint, the selected Passport tool's parameters are bounded before the
boundary executes, but the MCP SDK must parse the generic request before tool
selection. This is not a per-tool raw transport limit before SDK parsing. Existing
generic tools keep their own request behavior; a deployment still owns ingress
body and duration limits. Passport failures are normalized without changing the
generic tools' error contracts.

The existing boundary still limits responses, evidence count, concurrent reads
and per-process admission. These limits do not establish distributed availability
or revocation guarantees. Outputs remain `REFERENCE_HOST_ONLY`, authority `NONE`,
and method/runtime assessment `NOT_ASSESSED`.

## Persistence and deployment boundary

This increment does not install schemas at read startup or migrate a database.
An existing Decision without authentic first-save origin and original input
manifest remains unavailable. Current data must not be used to backfill history.
The generic callbacks do not relax the SQLite capture type checks.

The next persistence increment must establish equivalent original-record,
manifest, provenance, rollback and restart behavior in the selected PostgreSQL
adapter. One checked database transaction must span the aggregate. A revision
read twice inside an old repeatable-read snapshot cannot detect newly committed
revocation; a reviewed protocol shared with authorization writers is required.

A deployer must separately qualify the exact image, startup, principal mapping,
tenant/source grants, backend/schema, network posture, rollback and actual
REST/MCP/Studio journeys. Importing the package, configuring a synthetic session,
or merging this source is not that deployment evidence. The protected adapter
and source-specific authority remain outside public Core.

## Acceptance evidence

The qualification receipt identifies the exact source and executed results.
Required acceptance covers:

- Existing example imports and guarded Skill capture use the installed
  implementations; unsupported adapters still fail closed.
- The wheel is installed and run outside the checkout in isolated mode. A probe
  forbids `examples` and test-helper imports, checks installed module paths, and
  exercises entity/Capability projection, original Decision replay after a later
  mutable edit, reconnect, and missing-source denial.
- The default host has no Passport route/tool. Explicit configuration exposes
  equivalent REST/MCP reads through the existing authenticated principal.
- Current denial and revocation, malformed/oversized inputs, generic-tool
  compatibility, repeated lifespans and concurrent identities remain covered.
- Existing full CI, coverage, compatibility, architecture, static security and
  governance gates pass on the candidate being admitted.

The installed probe is `tests/passport_installed_probe.py`; the existing package
lane executes it with the built wheel. It uses synthetic records and local
SQLite only. No paid inference, cloud deployment, external industrial action,
product-release qualification or scorecard promotion follows from these checks.

Architecture rationale: [ADR-0064](adr/ADR-0064-installed-passport-host-composition.md).
