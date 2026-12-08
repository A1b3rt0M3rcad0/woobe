# WHF-002 — decision and evidence matrix

**Status:** Owner ratified D01–D12 exactly as proposed on 2026-12-08. The chosen directions and numeric values are decisions; implementation details and evidence gates remain with their dependent tickets.
**Issue:** [#223 — Ratificar arquitetura, escopo e decisões D01–D12](https://github.com/A1b3rt0M3rcad0/woobe/issues/223).
**Source:** `v1.0/Woobe-Hermes-Foundation-Migration-v1.0.zip`, SHA-256 `3c6893345bbba7ba1d2cab223419d9de8f64f57c87e8296fb0eb5c09e1eba8fc`.

## Decision status and evidence

| ID | Ratified decision | Normative evidence | Alternatives / unresolved risk | Evidence required before behavior changes | Owner |
| --- | --- | --- | --- | --- | --- |
| D01 | Pin upstream Hermes; use public extensions/narrow adapter first; allow only minimal documented fork | SPEC-00 D01; SPEC-01 “Reuse-first”; baseline §§ provenance/licensing | Broad fork or parallel runtime duplicates behavior; investigated pin is not a distribution pin | License/SBOM, pinned lock, reproducible package/build, test and patch ledger in #224 | **Ratified — 2026-12-08** |
| D02 | Isolated worker per execution/scope by default; in-process only after proof | SPEC-00 D02; SPEC-01 “Integração” | Shared globals/env/threads, Python overlap and cancellation behavior are unproven | Concurrent sessions, HOME/env, signals, cancellation/deadline and no-late-effects POC in #225 | **Ratified — 2026-12-08** |
| D03 | Woobe owns durable identity and application state; Hermes state is derived/checkpointed | SPEC-00 D03; SPEC-05 | Two writers or treating local Hermes persistence as canonical can fork recovery state | Owner map, storage version, crash/replay and journal evidence in #245–#247 | **Ratified — 2026-12-08** |
| D04 | Profile is a deterministic Agent + Release + authorized-scope projection; no portable raw credentials | SPEC-00 D04; SPEC-01 “Materialização” | Global mutable profiles, arbitrary slugs/paths or credentials in assets cross scopes | Deterministic lifecycle, safe path, session identity, storage and revocation tests in #227 | **Ratified — 2026-12-08** |
| D05 | New/dangerous capabilities default OFF; OFF blocks discovery, init, dispatch, callbacks and alternate paths | SPEC-00 D05; SPEC-02 “Catálogo mínimo e comportamento OFF/ON” | UI-only/hidden-tool toggles leave bypass paths | Unknown schema fails closed; direct invoke, plugin, child and disabled-path tests in #228–#233 | **Ratified — 2026-12-08** |
| D06 | Protected External Context stays outside model-visible prompt/diagnostics except explicitly authorized projection | SPEC-00 D06; SPEC-01 envelope; SPEC-02 visibility; SPEC-03 | Treating all context as prompt-safe or silently dropping existing declared projections | Distinct synthetic canaries across prompt, child, logs, traces, SSE, export and memory in #232 | **Ratified — 2026-12-08** |
| D07 | Woobe-authorized delegation DAG; children inherit NetworkLimits, strict capability subset, no independent Woobe key/Release, and bounded structured result. Ratified max fan-out: 4 active temporary children per parent | SPEC-00 D07; SPEC-01 envelope; SPEC-06 request/output; observed Woobe NetworkLimits below | Generic child creation can lose Release, node edge, context authorization or shared budget; no aggregate token/cost baseline observed | Chain/root denial, fan-out, dedup, repeated distinct task, atomic inherited budget, cancellation in #250–#252 | **Ratified — 2026-12-08** |
| D08 | Goals/Kanban/Scheduling are opt-in verified Hermes adapters; each finite Run enters Acceptance. Ratified limits: 5 cycles, 24 hours per activation, 1 active Run per Goal | SPEC-00 D08; SPEC-07; no observed Goal/Scheduling numeric baseline | Infinite loops, second scheduler, duplicate claims or external job dispatch; numeric caps were ratified without claiming an observed baseline | Upstream inventory/license, leases, finite bounds, idempotent fake clock, revocation in #255–#257 | **Ratified — 2026-12-08** |
| D09 | Reuse isolated compute backends; Nodes describe location/execution, not mandatory remote deployment | SPEC-00 D09; SPEC-08 | Host access, remote fleet or raw External Context transfer expands scope | Threat model and local/fake Node contract only in #258/#263 | **Ratified — 2026-12-08** |
| D10 | Candidate Release pins runtime/config/state; legacy read/replay and compatible rollback gate cutover | SPEC-00 D10; SPEC-09 | In-place mutation or rollback to incompatible state risks historical Runs | Synthetic migration/restore, digest, version compatibility and rollback rehearsal in #268–#270 | **Ratified — 2026-12-08** |
| D11 | Agree numeric SLOs before benchmarking; no savings claim | SPEC-00 D11; SPEC-10 benchmark protocol | SPEC gives a protocol/example but no concrete latency, quality or cost values | The owner ratified the thresholds below before #270 measurements | **Ratified — 2026-12-08** |
| D12 | Preserve current public UI/API/CLI/SDK/Embed contracts; catalog/diagnostics are server-side and additive | SPEC-00 D12; SPEC-02 interfaces; SPEC-09 compatibility | Hermes-native public surface or UI-only policy breaks clients/security boundaries | Contract fixtures, old-client compatibility and additive API tests in #237/#264–#267 | **Ratified — 2026-12-08** |

## D11 numeric thresholds ratified by owner — 2026-12-08

SPEC-10 sets the experimental controls and gives acceptance examples, but does not set these numeric limits. The owner explicitly ratified the following thresholds as the D11 decision on 2026-12-08. They are thresholds, not an observed baseline or a performance claim:

1. 100% of applicable deterministic regression/security tests pass.
2. Zero capability bypasses and zero unexpected side effects in the synthetic idempotent fixtures.
3. Task-success and structured-schema-pass rates may be at most 1.0 percentage point below the legacy runtime on the same frozen scenarios.
4. p95 time-to-first-token and p95 end-to-end latency may regress by at most 10% against the matching legacy scenario.
5. Cost per successful Run may increase by at most 10% when provider pricing is known; if pricing is unknown, report it as unavailable and make no savings claim.
6. At least 30 repetitions per scenario, randomized legacy/Hermes order, same hardware, model/version, fixtures, prompts/context, concurrency, limits and deadlines. Report p50/p95/p99, failures, usage and resource measures listed in SPEC-10.

Owner ratification recorded: all six values above were accepted exactly as proposed in an explicit reply on 2026-12-08. Thresholds cannot change after observing results without a new recorded decision and a new comparable experiment.

## Architecture option review

| Option | Evidence from v1.0 and Woobe baseline | Ratified direction; evidence gates remain |
| --- | --- | --- |
| Hermes library in the Woobe process | Python metadata overlaps but does not prove runtime/native-wheel compatibility; Hermes lists globals, threads, context and cancellation surfaces that need tests | Not the default. Keep open only after the #225 concurrency/isolation POC passes |
| Hermes worker isolated per execution/scope | SPEC-01 explicitly asks to compare process isolation and recommends explicit envelope, versioned RPC and opaque handles; a worker may use a separately pinned runtime if chosen, with no compatibility guarantee | Ratified default POC boundary; cost and startup overhead must be measured before production behavior |
| Broad fork or Woobe-owned replacement | SPEC-01 prefers public extension > narrow adapter > minimal patch > replacement only with approved decision | Reject as default; every necessary patch needs an upstream revision and patch inventory |

No Hermes code or runtime API is reused by WHF-002. Investigation reference: `eb2fe3489fef89981649a559d784ef6098e5e4d4`. The baseline records candidate paths such as `run_agent.py`, `agent/conversation_loop.py`, `tools/registry.py`, `agent/context_engine.py`, `agent/runtime_session_store.py`, `agent/delegation_registry.py` and `agent/delegation_backends.py`; these are navigation leads, not confirmed callable APIs or compatibility proof. `tools/delegate_tool.py` returned 404 in the baseline search and must not be fabricated. Profiles/SOUL, hooks, Goals, Kanban, Bot Mode, Computer Use and Curator remain candidates to locate at the pinned tree.

## Conceptual boundary-schema proposals — not API definitions

SPEC-01 defines the engine invocation envelope, result and event responsibilities; SPEC-06 defines the Network request and bounded output contract. The owner ratified the Woobe authority and safety direction at this adapter boundary. The field sets below remain conceptual examples, not separate owner-approved API schemas and not Hermes APIs. No Hermes runtime behavior or schema validation is claimed by WHF-002. Exact field types/enums, requiredness, compatibility rules and payload bounds remain implementation details to close in the relevant tickets before runtime use.

| Conceptual schema candidate | Illustrative fields derived from SPEC-01/06 | Required invariants; implementation details / evidence gates |
| --- | --- | --- |
| `woobe.hermes.invoke/v1` | `schema_version`; `invocation_id`; optional `parent_invocation_id`; `run_id`, `session_id`, `project_id`, `agent_id`, `release_id`; optional `target_node_ref`; `task{objective,inputs,artifact_refs,expected_output_schema_ref}`; `mode`; `idempotency_key`; `attempt`; `engine_revision`; `config_digest`; `capability_digest`; `deadline`; typed `budget`; optional opaque `protected_context_handle` and `credential_handle`; `trace_correlation_id` | SPEC-01 envelope + SPEC-06 request. Network children require Woobe-authorized target/edge. Task and refs are bounded, typed and authorized; handles are opaque/server-resolved. No raw secret, protected value, unrestricted path or authority claim. Exact types and limits remain open. |
| `woobe.hermes.result/v1` | `schema_version`; `invocation_id`; `status`; bounded `result`; optional `structured_result`; typed `artifact_refs[]`; optional `error_code`; `usage`; optional `checkpoint_ref` | SPEC-01 EngineResult + SPEC-06 output. Map to existing Woobe Run/Invocation states; do not add a public status enum. Validate structured output, artifact ACLs and bounds. No unbounded output or raw chain-of-thought. Exact fields and maximum sizes remain open. |
| `woobe.hermes.event/v1` | `schema_version`; stable `event_id`; `invocation_id`; optional `parent_invocation_id`; `source`; `source_sequence`; `event_kind`; `occurred_at`; sanitized `payload`; `visibility_scope`; optional `usage_delta`; `trace_correlation_id` | SPEC-01 event responsibility. Worker sequence is provisional; Woobe deduplicates and assigns canonical journal sequence. Keep model-visible, user-stream, trace and audit visibility distinct. Event taxonomy, ordering/replay and payload bounds remain open. |

### Conceptual Invoke v1 budget-object proposal

The Invoke `budget` field is a proposed typed, bounded envelope, not an authority granted to Hermes or a separately ratified schema. Candidate shape: `budget{acceptance_budget_ref, reservation_ref, reservation_idempotency_key, network{remaining_depth,max_invocations_remaining,remaining_timeout_seconds,max_result_chars,max_concurrent_children}, token_budget_ref?, cost_budget_ref?}`. The ratified D07 policy requires Woobe to resolve budget authority, reserve atomically against the parent Accepted Run before child dispatch, and prevent a worker from minting or enlarging a reservation. If no canonical measurable budget source exists, budget-consuming dispatch fails closed. Exact field names, numeric serialization and whether token/cost references are mandatory for each engine must be closed by the relevant implementation tickets. Missing, unreadable, expired or inconsistent Acceptance budget/reservation data fails closed before dispatch. SPEC-01 and SPEC-06 support these boundary responsibilities; the baseline does not establish a common aggregate budget schema.

## Observed NetworkLimits and ratified child-budget policy

The WHF-001 Woobe baseline defines `NetworkLimits` defaults in `packages/woobe-core/src/modules/network/domain/entities.py`: depth `4`, total invocations `16`, timeout `90` seconds, tool result `16,000` characters. `packages/woobe-core/src/modules/network/domain/graph.py` validates hard maxima of depth `8`, invocations `64`, timeout `300` seconds, and result `64,000` characters. `tests/modules/network/unit/test_graph.py` covers defaults and rejection above hard limits. These are observed Woobe values, not Hermes limits and not runtime validation in WHF-002.

| Rule | Observed baseline | Ratified D07/D08 policy |
| --- | --- | --- |
| Delegation depth | Default 4; hard cap 8 | Preserve; child depth counts against the parent graph and cannot reset it |
| Total invocations | Default 16; hard cap 64 | Preserve; count root, Managed Agents and temporary children together |
| Timeout | Default 90 seconds; hard cap 300 seconds | Preserve; children inherit the parent deadline and cannot extend it |
| Result size | Default 16,000 characters; hard cap 64,000 | Preserve for child result and materialized summary |
| Temporary-child concurrency | No default found | Maximum 4 active children per parent; still count against total invocations |
| Token budget | Model context/input policy and provider usage exist; no uniform aggregate Accepted Run ceiling found | Child may reserve only from the remaining parent Accepted Run budget atomically; no reset or child-local grant. If no canonical, measurable parent ceiling exists, fail closed. The owner ratified this fallback; the implementation ticket must identify the actual measurable source when one exists. |
| Cost budget | Provider usage/cost reporting exists; no generic Accepted Run cost ceiling found | Child may reserve only from the declared/measurable remaining parent Accepted Run cost ceiling. Unknown pricing is not zero; if absent or unmeasurable, fail closed. The owner ratified this fallback; the implementation ticket must identify the actual measurable source when one exists. |
| Goal concurrency/lifetime | No Goal/Scheduling limits found | Ratified: 1 active Run per Goal via durable lease/idempotency; stop at 5 cycles or 24 hours per activation, whichever occurs first. |

No numeric token or cost ceiling is asserted without a baseline. The owner ratified fail-closed inherited budgeting when no canonical measurable Acceptance budget exists; implementation must identify a canonical field/unit when one is available. D11's relative cost comparison threshold is a separate benchmark gate and does not establish an absolute execution budget.

## Authority and contract boundary

| Area | Woobe authority observed in WHF-001 | Proposed Hermes contribution |
| --- | --- | --- |
| Agent and Release | `Agent`, `AgentRelease`, immutable execution snapshot and release provenance in Core | Materialized runtime config keyed by pinned Release digest |
| Acceptance / Run / Session | Woobe acceptance and durable Agent/Network records | Engine-level working state behind a versioned checkpoint reference |
| Event journal | Woobe `RunEventJournalPort`, Mongo journal, Redis buffer and canonical sequence | Derived sanitized events; never a second canonical writer |
| Providers | Woobe `ModelSpec`, provider adapters, environment and credential authorization | Model/tool execution using opaque authorized handles |
| Tools / capabilities | Woobe `AgentToolRuntimeGateway` and effective policy | Hermes registry/backend candidates behind required Woobe enforcement |
| External Context | Woobe accepted scoped snapshot and existing projection contracts | Consume only explicitly authorized projection; no raw protected context |
| Network | Woobe DAG, node/release bindings, budgets, `AgentInvoker`, run identity | Execute bounded child work and return schema-checked output |
| Nodes | Woobe target/location authority | Local worker or fake Node seam in this sprint; no remote infrastructure requirement |
| Public clients | Current Woobe UI/API/CLI/SDK/Embed contracts | No replacement; future additions are additive and versioned |

## DAG review and deferred gaps

The canonical dependency list remains the 52-node, 14-wave DAG in issue #221 and the package manifest. The topological gate checked for this ADR set is:

```text
#222 -> #223 -> #224 -> #225 -> (#226, #227)
#226 -> #228 -> #229
(#226, #227) -> #230 -> #231
(#229, #230) -> #232 -> #233
#233 + provider/context prerequisites -> #234/#235 -> #236
runtime/capability foundations -> skills/memory/context -> durability/recovery/observer
durability + capability foundations -> delegation/subagents -> goals/kanban/scheduling/sandbox
portable ASaC/client/UI and synthetic migration/acceptance -> benchmark -> default -> cleanup -> closeout
```

D01–D12 were ratified in #223 on 2026-12-08. A downstream ticket becomes eligible only after #223 is merged and its own issue-specific dependencies are merged and verified; the DAG does not permit bundling dependent tickets into one package. PR #220 remains open and `DIRTY`, with overlapping Agent/Network runtime, migrations, Compose and test paths. Recheck `master` and that PR before each affected implementation; it is not imported by this sprint.

Candidate gaps that remain unverified and must become explicit decision records if confirmed: public Hermes profile/SOUL API, exact plugin/middleware hooks, Goals/Kanban/scheduler contracts, delegate entry point at the investigation pin, hardened browser/terminal/computer backends, and licensing/redistribution of optional plugins and transitive dependencies. No absence is resolved by inventing a parallel API.

## Synthetic contract walkthrough — paper contract only

These rows document expected invariants for independent review. **Observed behavior is “not exercised” for every row**: WHF-002 changes documentation only and cannot claim runtime behavior, passing product tests or a smoke result. Later tickets must implement and execute each contract with local fakes and synthetic data.

| Scenario / fixture | Expected | Observed in WHF-002 |
| --- | --- | --- |
| Envelope: synthetic `tenant-A`, `agent-A`, immutable `release-A`, accepted `run-A`; separate `tenant-B` canary | Woobe validates identity/scope/release/policy, passes opaque handles and deadline; protected canary is absent from prompt/tool metadata/trace; Hermes result has stable event IDs and bounded payload | Not exercised — contract walkthrough only |
| Tool denied: catalog entry `filesystem`, effective binding `OFF`; attempt direct executor and plugin path | No discovery, init, dispatch, callback or side effect; explicit denied/unavailable result is recorded under Woobe policy | Not exercised — contract walkthrough only |
| Child delegation: parent `node-A -> node-B` with one allowed edge and subset capability; then repeat with edge absent | Allowed invocation keeps parent/run/release/budget correlation and returns validated bounded result; missing edge/root target/capability OFF rejects before child execution | Not exercised — contract walkthrough only |
| Recovery: fake idempotent tool receipt, then simulated worker crash after dispatch but before engine checkpoint | Woobe journal/receipt decides whether to resume; same logical invocation does not duplicate the fake side effect; ambiguous non-idempotent case remains uncertain, not false success | Not exercised — contract walkthrough only |
| Rollback: synthetic candidate `release-B` with pinned engine/config/state; prior `release-A` remains immutable | Restore/replay is permitted only when the selected reader and state format are compatible; otherwise block and preserve evidence | Not exercised — contract walkthrough only |

No secrets, real providers, external network, production identifiers or persistent product state are used by this walkthrough. It is a contract artifact, not a test run.

## Approval and validation record

- Owner approval: **recorded** — D01–D12 and all proposed values ratified exactly as written in the owner's explicit reply on 2026-12-08.
- Dependent work: owner decision is recorded; implementation remains blocked until #223 is merged and each ticket's own dependencies are merged and verified.
- Tests/benchmark/runtime smoke: not run and not claimed; this ticket's deliverable is architecture decision documentation.
- Reproducible documentation checks to record in the PR: `git diff --check`; archive `tools/validate.py` (structural validation only); independent review of all D IDs, references, ratified labels and paper walkthrough.
