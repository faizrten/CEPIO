# Decision Passport — unverified outcome addendum v0.1

## Why an addendum, not a new Decision system

CEPIO already has a first-save **original Decision Record**, exact Evidence Pins,
an atomic original input manifest, and integrated Industrial Entity / Capability /
Decision Passport readers under `cepio.passports`. Those remain the authoritative
reference-runtime components. We **must not** create a competing canonical Decision
schema or a second approval/Action runtime.

The new `cepio.passports.decision_outcome_addendum` contract supplies only
**owner-authored, non-authoritative follow-up observations** for one exact saved
professional work revision. It can record assumptions, compared alternatives,
human intent notes, later observations and additive corrections. It does not
rewrite the original Decision, infer an approval, or ascribe impact to an AI.

## Immutable anchor and provenance

The host selects an exact owner/tenant passport, saved work ID and revision,
Objective-to-Capability plan ID and revision, plan projection digest,
Performance Contract revision, objective and KPI IDs. Optional case/assessment
and original Decision-origin references are accepted only as *pairs*. A real
host must independently authorize and verify the original Decision's retained
origin before populating the original Decision fields; their presence is not
automatically proof in this development contract.

Every saved claim is explicitly `USER_AUTHORED_UNVERIFIED`.
Forecast/baseline/observed values have different immutable kinds, metric IDs,
units and measurement windows. Observations cannot masquerade as verified
outcomes; a user's intent note cannot become a governance approval. A
correction references an earlier sequence and appends a new record instead of
overwriting it.

A deterministic SHA-256 chain covers the immutable anchor, ordered entries,
request IDs, author and timestamp. It supports audit and accidental/tamper
detection **relative to a trusted external checkpoint**. It is **not** a
cryptographic source signature, immutable object storage or protection against
a database administrator who can rewrite the entire chain and its head.

## Trust and operation boundary

- Core is a pure strict validation, append and replay contract. It is not a
  database and has no API/MCP transport. Authenticated host components must
  enforce tenant, owner, source-purpose rights and revision continuity **before
  replay, append or disclosure**. Request IDs are idempotent and cannot be
  reused for different content. The record is capped at 100 events.
- Creation, append and replay revalidate supplied model instances, including
  their nested fields. A Python model created with unchecked construction or
  copying cannot introduce an approval, verified outcome, invalid measure or
  changed anchor schema. Frozen objects alone do not provide this guarantee.
- Malformed and noncanonical request identifiers share a canonical-UUID
  rejection. Timestamps must be aware, and corrections must refer to an existing
  event without preceding the recorded history. An exact authorized retry can
  return its original entry even when the journal has reached its event limit.
- All v0.1 entries explicitly report decision approval **not established**,
  source attestation **not established**, external action **not executed**,
  operational authority **false** and outcome verified **false**.
- The follow-up Labs proof stores such notes in a separate tenant/owner-scoped
  SQLite reference store and tests restart, concurrency, revocation and
  authorization. A production PostgreSQL migration and independently protected
  audit-root storage remain unqualified.

## Measured value is a distinct future admission gate

Three values must never be collapsed into a single claimed financial uplift:

1. **Baseline**: the stated measurement and period before intervention.
2. **Forecast**: an estimated change under specific scenarios and assumptions.
3. **Observation**: what someone later reports happened, still unverified.

A production-grade verified outcome additionally requires a *currently
authorized source-backed actual*, reconciled KPI definition and measurement
window, evidence of controls and attributable contribution (including a
counterfactual or bounded attribution statement), handling for adverse impacts,
human review, durable audit provenance and validity/rights checks. A true
source-attested qualified outcome is **not available** in v0.1.

## Integration with Objective Integrity and professional home

The additive record follows Core #376 host-scoped Objective-to-Capability plans
and Core #375 complete impact checks. The Studio "What else matters?" form
remains a user preference, not company-policy evidence. A future Studio reader
must use a newly authorized server-to-server route; it may display a saved
**unverified** journal only after revalidating the current actor, company/work
scope and source rights. No public route or view is enabled by the Core contract.

## Release gate

Qualify the exact customer-owned source rights and approved policy/KPI
provenance, stable identity and applicable scope, current original Decision
source disclosure, durable production store and protected audit anchors,
approved workflow/action boundary, outcome evidence and counterfactuals,
independent industrial review, and authorized client acceptance before a
product may display "approved", "executed", "verified impact" or a percentage
of realized economic benefit.

No live ARO/DATUM access, MAI/model inference, operational action, production
deployment, merge or capability maturity promotion is part of this slice.
