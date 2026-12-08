# ADR 0008 — Compatibility, benchmark and migration gates

**Status:** Owner-ratified compatibility, benchmark and migration direction — 2026-12-08, WHF-002 #223.
**Scope:** D10–D12; D11 thresholds ratified as proposed on 2026-12-08.
**Normative source:** migration package v1.0, SHA-256 `3c6893345bbba7ba1d2cab223419d9de8f64f57c87e8296fb0eb5c09e1eba8fc`.

No benchmark, cutover, public-contract change or cleanup is performed by this ADR. The owner ratified the numeric thresholds below before WHF-049/#270 measures any comparison; they are acceptance gates, not observed performance.

## D11 — ratified pre-measurement thresholds

SPEC-10 requires thresholds to be fixed before experiments, using the same hardware/model/workload, randomized order, at least 30 repetitions per scenario and reporting distributions/failures. It provides examples but no numeric latency, quality or cost limit. The owner explicitly ratified the following proposed thresholds on 2026-12-08; they are not observations or measured results.

| Measure | Ratified threshold | Acceptance gate |
| --- | --- | --- |
| Deterministic regression/security | 100% of applicable deterministic tests pass | Any failure blocks the benchmark/cutover gate |
| Capability bypass and unauthorized side effects | 0 bypasses; 0 unexpected side effects in the synthetic idempotent fixtures | Any observed bypass or unexpected effect blocks |
| Task success and structured-output schema pass | Hermes may be at most 1.0 percentage point below legacy on the same frozen scenarios | A lower result blocks unless the owner explicitly dispositions it |
| p95 TTFT and end-to-end latency | No more than 10% regression vs the same-scenario legacy baseline | Exceeding either threshold blocks unless the owner explicitly dispositions it |
| Cost per successful Run | No more than 10% overhead vs legacy, measured only when provider pricing is known | Exceeding the cap blocks; unknown pricing is reported as unavailable, never as savings |
| Repetitions and comparison control | At least 30 repetitions per scenario; same hardware, model/version, fixtures, prompts, context, concurrency, deadlines and max tokens; randomize legacy/Hermes order | A non-comparable run is invalid and must be repeated under the ratified protocol |

The owner ratified all thresholds above exactly as proposed before any experiment. Thresholds must not be changed after results are observed; a changed threshold requires a new explicit decision and a new comparable run. No saving, latency improvement or quality parity is claimed before evidence exists.

The ratified 10% cost comparison is a relative benchmark gate, not an absolute execution budget. D07/D08's child token and cost authorization is recorded in [ADR 0007](0007-hermes-capability-governance.md): inherit and reserve atomically from the measurable remaining Accepted Run budget and fail closed if no canonical measurable budget exists. The baseline has no uniform aggregate Acceptance token/cost ceiling; no absolute ceiling was introduced.

## D12 — ratified public compatibility direction

Preserve existing Woobe UI, API, CLI, SDK, Embed and documentation contracts. Add server-side capability catalog and diagnostic operations only as additive, versioned contracts. Do not rely on frontend-only enforcement. Portable definitions contain no credential values or protected context. Existing clients and old Release snapshots must continue to work through explicit compatibility adapters or a documented versioned error; new/unknown capability schemas fail closed.

Alternatives rejected for this proposal: replacing public interfaces with Hermes-native APIs, adding new runtime-only fields without server-side authorization, and making a frontend toggle the source of effective policy. Compatibility fixtures and client tests belong to the downstream issue that changes each surface.

## D10 — migration gate reminder

A cutover can only be considered through a new immutable candidate Release that pins runtime/config/state. Keep legacy read/replay paths where compatibility evidence requires them; rollback only to a Release and state format proven compatible. Migration, rollback and historical restore must be rehearsed with synthetic state before any production change. This sprint does not authorize deployment.

## Owner disposition

**Ratified by the owner on 2026-12-08:** D10–D12 were accepted exactly as proposed in the explicit reply recorded for #223. D11 is the pre-measurement threshold set in this ADR; D10/D12 authorize no cutover, cleanup or public-contract change without the dependent-ticket evidence and approvals required by their issues.

## Normative references

- `specs/00-DECISOES.md`: D10–D12.
- `specs/09-MIGRATION.md`: immutable candidate, compatibility and rollback.
- `specs/10-VALIDATION.md`: benchmark controls, >=30 repetitions as the ratified minimum, reporting and no post-result threshold changes.
- Woobe [runtime identity contract](../runtime/ASAC_RUNTIME_IDENTITY.md), package v1/v2 specs, and [CLI deployment contract](../CLI_DEPLOYMENT.md): compatibility surfaces to preserve and verify in later tickets.
