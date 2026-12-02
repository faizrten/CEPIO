# ADR-0064 — Installed Passport closure and explicit existing-host composition

Status: proposed for bounded source qualification; production admission remains open.

## Context

ADR-0063 qualified an explicit reference application, but its reader and capture
closure still lived under `examples/`. A production wheel did not contain that
closure, and the default host had no intentional Passport composition point.
Mounting the standalone app under the existing host would create competing root
MCP mounts and ambiguous ownership of its single-use session manager.

The existing public REST application also shares the legacy runtime. Copying its
routes into a nominal new factory would not establish independent tenant/runtime
isolation. Host composition must describe its actual ownership.

## Decision

Install the already reviewed generic readers, evidence helpers and SQLite
capture adapters under `cepio.passports`. Keep example import compatibility by
re-exporting the same definitions. Preserve the existing capture guards and
persistence semantics; package extraction is not PostgreSQL qualification.

Expose reusable Passport REST and MCP registration and a one-time, pre-start
configuration hook on the existing host. Configuration requires a server-owned
`PassportQualificationBoundary`; no request or automatic environment selection
can manufacture one. Seal configuration when the first lifespan starts. Repeated
lifespans rebuild the existing MCP server/session manager with the same bound
Passport configuration. The default host has no new Passport operation.

REST and MCP continue to use existing verified identity and ContextVar actor
binding. Only Passport errors are normalized. The shared MCP endpoint must parse
the generic request before tool selection; enforce bounded Passport parameters
before its boundary executes without imposing a new limit on unrelated tools.
Document this distinction from the standalone application's eager raw-body cap.

## Security and compatibility

This changes authentication-adjacent host and protocol composition and is high
risk under existing governance. Full required checks, the architecture record,
coverage ratchet, compatibility and security review remain mandatory. Adding an
installed-wheel probe strengthens the existing package lane and changes no gate,
threshold, permission, workflow trigger or release rule.

Source/tenant/field rights, exact archives and stable authorization remain trusted
host obligations. Runtime guards reject unsupported capture repositories. There
is no permissive production authorizer, schema initializer on a read route,
automatic feature activation, credential proxy, or new generic agent framework.
Execution authority remains NONE and method/runtime assessment NOT_ASSESSED.

Existing examples retain definition identity and behavior. The public `/api/v1`
contract remains distinct from the opt-in `/qualification` route. Public generic
source and synthetic acceptance are suitable for publication; protected adapter
code, proprietary industrial methods and customer evidence are not included.

## Consequences and evidence

Installed-wheel execution can now validate the actual dependency closure without
the source checkout. Existing-host tests can validate one authenticated runtime
and lifecycle rather than a second isolated reference app. These are bounded
engineering improvements, not evidence that the current deployment runs this
artifact or that production PostgreSQL/source authorities have been qualified.

Production capture parity, multi-worker revocation, current deployment posture,
Studio acceptance, industrial outcome evidence, CONNECT and the governed maturity
score remain open. The [host composition contract](../passport-host-composition-v0.1.md)
defines the acceptance cases and remaining work; the qualification receipt must
identify actual tests and the exact source under review.
