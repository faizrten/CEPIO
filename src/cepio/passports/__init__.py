"""Installed Passport readers and capture adapters for a reference host.

These generic components compose existing CEPIO Decisions, evidence, capability
registry views and temporal object reads. The server supplies every binding:
authenticated actor and tenant context, tenant storage routing, current object,
property and source disclosure rights, approved Skill dispatch, registry access,
and exact-revision source resolution. Callers and model tools must not provide
those bindings or manufacture permission, approval or qualification from data.
The host must hold relevant policy and source revisions stable during each read
or capture and use exclusive request-local runtime/repository connections.

DecisionHost, InvocationRepository, PassportInvocationRepository and
AtomicSourceRepository are SQLite reference adapters. Their strict adapter
checks, first-save origin capture, evidence manifests, temporal history and
source receipts retain the existing SQLite transaction semantics. Atomic source
ingestion/reconciliation requires the original tenant SQLite file and its SQLite
provenance ledger. This package does not qualify PostgreSQL or another adapter
for those operations and does not weaken the concrete adapter checks.

Scope remains REFERENCE_HOST_ONLY. Declared registry identity and captured
observations establish traceability, not industrial method qualification,
source authority, human approval or execution authority. Reader projections
continue to report NOT_ASSESSED where applicable and execution authority NONE.
The package registers no public transport, tool or default-host capability.

The corresponding examples modules are compatibility imports of these same
objects. Installed runtime code imports neither examples nor test fixtures.
Use the individual cepio.passports modules for server composition.
"""
