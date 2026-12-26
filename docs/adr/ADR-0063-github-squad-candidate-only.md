# ADR-0063 — GitHub Squad candidate-only engineering evaluation

- **Status:** Proposed; pending protected governance review and required CI
- **Date:** 2026-11-28
- **Risk:** HIGH — protected strategic OSS register
- **Publication:** PUBLIC — minimal provider identity and governance boundary; no proprietary competence, customer information, internal implementation or protected evaluation assets

## Context

[ADR-0061](ADR-0061-open-source-dependency-resilience.md) requires replaceable external capabilities and explicit admission. GitHub Squad is being considered as an optional software-engineering tool. Candidate registration is inventory and evaluation intent, not dependency approval.

## Decision

1. Register GitHub Squad at the exact upstream source revision 26654f0c4dadb2625d764c1c69ec61da6c518094 as `candidate`, with ownership, security, licensing and qualification still subject to review. No packages, adapters or executables are introduced by this change.
2. Keep engineering tooling outside CEPIO's product build and runtime. Microsoft Agent Harness remains the default industrial agent runtime; CEPIO retains canonical evidence, capability contracts, decisions, authorization and audit. No new industrial orchestration authority or runtime coupling is established.
3. Candidate status does not approve installation, connected model execution, redistribution, customer-data access, hosted automation or deployment. Any executable evaluation or promotion requires the separately applicable review, evidence and authorization under ADR-0061.
4. Preserve the historical direct dependency baseline and all existing admission, security, quality and governance controls. The public record contains only the minimum provider-level metadata; detailed evaluation remains outside the public repository.

## Validation and reversibility

The existing checker must accept the candidate-only addition without changing the 29 direct-package declarations or package admissions. Duplicate IDs, unsupported promotion and baseline mutation must remain rejected. Run the existing OSS contract tests and all mandatory hosted governance, quality, compatibility and security checks before merge. A candidate record must not be treated as an approval or scorecard increment.

Removal or retirement uses the existing governed register process. CEPIO builds and runs without Squad; the existing engineering process and Microsoft Agent Harness remain the fallback. No API, semantic, release, deployment, storage or runtime dependency change.
