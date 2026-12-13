# Objective Integrity Assurance v0.1 — development contract

**Doctrine:** Purpose governs optimization. KPIs measure progress; they do not, by themselves, define what is right. The model may recommend options; it cannot waive obligations, establish acceptable risk, or grant execution authority.

## Purpose and architecture

Reuse existing Core Performance Contracts and their explicit objectives, KPI definitions, guardrail nodes, accountability and contribution relationships. Do **not** replace the performance engine, change its version, introduce a global ontology for an individual customer, or equate a user's stated OKR with a verified corporate objective.

The additive `cepio.objective_integrity` module provides a pure, read-only preflight. Its output is `cepio.objective-integrity/0.1`, never an authorized industrial Decision. A host must authenticate the actor, select a current approved organization contract, validate policy sources, and verify source rights, record versions and evidence applicability before passing findings into this module.

## Invariants

1. Resolve an objective and KPI against the **same scoped Performance Contract** and an explicit direct contribution relationship. KPI drift, unknown or non-comparable definitions cannot support a verified gain.
2. Apply every registered guardrail at the objective's subject and its ancestor subjects. A guardrail scoped only to another sibling unit is not automatically applicable. Unregistered or out-of-scope findings are rejected.
3. A violated mandatory guardrail yields **excluded**, regardless of projected KPI benefit. Missing/unknown guardrails or unsupported `satisfied` findings yield **unresolved**; they never count as a pass.
4. No registered guardrails or no trusted purpose reference yields **unresolved**, not permission to optimize without constraints. Real-world obligations omitted from the contract still require separate human/process review; a `review_candidate` is not evidence of legal compliance.
5. Material cross-objective impacts are evaluated separately from the primary KPI. The conservative development screen requires an explicit record for **safety, asset integrity, environment, workforce, customers, finance and resilience**. Each must have an evidence reference or be recorded as `not_applicable` with rationale and reference. A missing, unknown or unsupported dimension yields **unresolved** and is listed in `missing_impact_dimensions`. An adverse evidenced dimension yields **tradeoff_review**, never silently weighted away. These evidence IDs are host-supplied claims, not independently verified sources.
6. `review_candidate` is a planning classification only. Every result has `qualified_decision=false`, `operational_authority=false`, `verified_outcome=false`; no model call, external action, production recommendation or value realization is established.
7. Development evidence references are host-bound claims, not source signatures. Arbitrary browser text, inferred company policy, synthetic benchmark outputs and model explanations cannot prove compliance or safety.
8. No personal/company secrets or customer-specific case records are promoted to the global capability registry. Customer model improvements and policy adaptations require independently reviewed rights.

## Status semantics

| Disposition | Meaning |
| --- | --- |
| `excluded` | One or more explicit mandatory guardrails are violated. Cannot be repaired by projected KPI benefit. |
| `unresolved` | Purpose, requirements, comparability, forecasts or stakeholder impact evidence are absent/unknown. Request evidence or proper review. |
| `tradeoff_review` | No known violated requirements, but an adverse non-compensatory material impact requires accountable comparison. |
| `review_candidate` | All currently configured preflight checks passed; **not a qualified or authorized industrial decision**. |

These dispositions do **not** replace enterprise approval, legal or HSE compliance gates. In v0.1, a positive finding with an evidence reference still depends on host verification, which is not implemented by this pure Core function.

## Reference scenarios and qualification

Use one synthetic drilling contractor fleet-utilization scenario (maintenance deferral vs scheduling improvement) and one synthetic refinery throughput scenario (emissions constraint vs process optimization). The Labs test compares a **naive maximum-KPI baseline**, not an actual frontier model, against the Core integrity preflight. The first is excluded even with a higher forecast if it violates an applicable mandatory requirement. Also test unknown obligations, altered metric definitions, no purpose, adverse tradeoffs, cross-scope findings, absent policy, unexamined safety/environment/workforce/resilience, unsupported assessments and justified non-applicability.

Future qualification must use host-verified evidence, independent industrial reviewers, policy drift, prompt injection, adverse impacts, changed operating conditions, counterfactual evidence, human approval, and actual outcome monitoring. Do not promote maturity or claim business value on these synthetic tests.

## Connection to the professional home

Studio may provide a short, optional, **user-authored** set of planning considerations in its existing W1 objective context. It does not create corporate guardrails or waive mandatory requirements. The host's Objective Integrity result and policy provenance are intentionally **not yet wired** into the professional-home BFF. A real company mission/KPI mapping and source-backed policy resolution must be independently qualified before displaying compliant/approved or objective-aligned statuses.

## Rollout

Core contract and tests -> Labs two-domain adversarial replay -> Studio stated-consideration review -> trusted host policy and KPI mapping -> model-specific independent evaluation -> explicit human release review. No merge, deploy, runtime activation, source grants or autonomous action are included in this slice.
