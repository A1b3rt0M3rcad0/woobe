# ADR 0008 — Compatibility, benchmark and migration gates

**Status:** Proposed — pending explicit owner ratification in WHF-002 #223.
**Scope:** D10–D12; this ADR proposes candidate D11 thresholds only.
**Normative source:** migration package v1.0, SHA-256 `3c6893345bbba7ba1d2cab223419d9de8f64f57c87e8296fb0eb5c09e1eba8fc`.

No benchmark, cutover, public-contract change or cleanup is performed by this ADR. The numbers below are a strawman for the owner to accept or change before WHF-049/#270 measures any comparison.

## D11 — proposed pre-measurement thresholds

SPEC-10 requires the owner to ratify thresholds before experiments, use the same hardware/model/workload, randomize order, repeat each scenario at least 30 times as a proposed minimum, and report distributions and failures. It provides examples but no numeric latency, quality or cost limit. The following candidate values make the decision reviewable; they are not observations or approved SLOs.

| Measure | Strawman proposal for owner review | Gate if ratified |
| --- | --- | --- |
| Deterministic regression/security | 100% of applicable deterministic tests pass | Any failure blocks the benchmark/cutover gate |
| Capability bypass and unauthorized side effects | 0 bypasses; 0 unexpected side effects in the synthetic idempotent fixtures | Any observed bypass or unexpected effect blocks |
| Task success and structured-output schema pass | Hermes may be at most 1.0 percentage point below legacy on the same frozen scenarios | A lower result blocks unless the owner explicitly dispositions it |
| p95 TTFT and end-to-end latency | No more than 10% regression vs the same-scenario legacy baseline | Exceeding either threshold blocks unless the owner explicitly dispositions it |
| Cost per successful Run | No more than 10% overhead vs legacy, measured only when provider pricing is known | Exceeding the cap blocks; unknown pricing is reported as unavailable, never as savings |
| Repetitions and comparison control | At least 30 repetitions per scenario; same hardware, model/version, fixtures, prompts, context, concurrency, deadlines and max tokens; randomize legacy/Hermes order | A non-comparable run is invalid and must be repeated under the ratified protocol |

The relative limits above are intentionally proposed before any experiment. The owner may replace any value or measure. Once ratified, thresholds must not be changed after results are observed; a changed threshold requires a new explicit decision and a new comparable run. No saving, latency improvement or quality parity is claimed before evidence exists.

The proposed 10% cost comparison is a relative benchmark gate, not an absolute execution budget. D07/D08's child token and cost authorization is separately proposed in [ADR 0007](0007-hermes-capability-governance.md): inherit the measurable remaining Accepted Run budget atomically and fail closed if no canonical measurable budget exists. The baseline has no uniform aggregate Acceptance token/cost ceiling; its field, units and fallback remain pending owner ratification.

## D12 — public compatibility proposal

Preserve existing Woobe UI, API, CLI, SDK, Embed and documentation contracts. Add server-side capability catalog and diagnostic operations only as additive, versioned contracts. Do not rely on frontend-only enforcement. Portable definitions contain no credential values or protected context. Existing clients and old Release snapshots must continue to work through explicit compatibility adapters or a documented versioned error; new/unknown capability schemas fail closed.

Alternatives rejected for this proposal: replacing public interfaces with Hermes-native APIs, adding new runtime-only fields without server-side authorization, and making a frontend toggle the source of effective policy. Compatibility fixtures and client tests belong to the downstream issue that changes each surface.

## D10 — migration gate reminder

A cutover can only be considered through a new immutable candidate Release that pins runtime/config/state. Keep legacy read/replay paths where compatibility evidence requires them; rollback only to a Release and state format proven compatible. Migration, rollback and historical restore must be rehearsed with synthetic state before any production change. This sprint does not authorize deployment.

## Owner disposition

**Pending.** The owner must ratify or amend D11's numeric values before WHF-049/#270 benchmarks and ratify D12 before compatibility changes. D10 remains a proposal until the owner records a disposition in #223.

## Normative references

- `specs/00-DECISOES.md`: D10–D12.
- `specs/09-MIGRATION.md`: immutable candidate, compatibility and rollback.
- `specs/10-VALIDATION.md`: benchmark controls, >=30 repetitions as the proposed minimum, reporting and no post-result threshold changes.
- Woobe [runtime identity contract](../runtime/ASAC_RUNTIME_IDENTITY.md), package v1/v2 specs, and [CLI deployment contract](../CLI_DEPLOYMENT.md): compatibility surfaces to preserve and verify in later tickets.
