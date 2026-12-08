# ADR 0006 — Hermes foundation and runtime boundary

**Status:** Proposed — pending explicit owner ratification in WHF-002 #223.
**Scope:** D01–D04, D09 and D10.
**Normative source:** migration package v1.0, SHA-256 `3c6893345bbba7ba1d2cab223419d9de8f64f57c87e8296fb0eb5c09e1eba8fc`.
**Evidence base:** WHF-001 report; Woobe `master` merge commit `133e306a7f05c049b74950bd0ae3da136cdf0201`; Hermes investigation snapshot `eb2fe3489fef89981649a559d784ef6098e5e4d4`.

This ADR records proposals for review. It does not authorize runtime behavior changes, establish Hermes compatibility, or approve a distribution pin. The Hermes snapshot is an investigation reference only.

## Context

Woobe already owns Agent and Network identity, immutable Releases, execution contracts, authorization, durable state and public APIs. The baseline locates the Agent entry point at `packages/woobe-core/src/modules/agent/entrypoint.py`, HTTP composition in `packages/woobe-api/src/runtime_composition.py`, worker composition in `packages/woobe-workers/src/woobe_workers/consumers/agent/ask_job_worker.py`, and Network dispatch through `NetworkExecutor` and the `AgentInvoker` port. It also records that static path inspection does not prove behavioral compatibility.

The Woobe project requires Python `>=3.14`; the investigated Hermes `pyproject.toml` allows `>=3.11,<3.15`. This overlap is metadata only. Concurrency, native wheels, cancellation, process globals and runtime dependencies remain unproven. PR #220 is still open and `DIRTY`, with changes overlapping Agent/Network runtime, Compose and tests; recheck its state and affected paths for each implementation ticket.

## Options considered

| Option | Benefits | Risks / evidence needed | Proposal |
| --- | --- | --- | --- |
| Import Hermes as a library in the Woobe process | Lowest IPC and packaging overhead; direct Python composition | Shared globals, `os.environ`, threads, async loops, cancellation and library version compatibility can cross runs | Defer unless concurrency, isolation and compatibility tests prove it safe |
| Run an isolated Hermes worker per execution/scope behind a Woobe adapter | Separate process boundary; if selected, the worker may use a separately pinned Python runtime | Startup/IPC cost, worker cleanup, protocol versioning, crash recovery and cross-runtime compatibility need proof; process separation alone guarantees none of these | Preferred boundary for the POC, pending D02 ratification and measured evidence |
| Maintain a broad Woobe fork or parallel runtime | Allows local changes without upstream constraints | Duplicates upstream behavior, obscures provenance and increases upgrade burden | Reject as default; consider only a minimal documented patch after upstream options fail and owner approval |
| Use public upstream extension points behind a narrow adapter | Reuses upstream structure while preserving Woobe contracts | Extension points, signatures and licenses must be verified at the pinned revision | Preferred reuse path under D01, subject to the distribution review in WHF-003 |

## Proposed boundaries and ownership

| Fact / capability | Owner proposal | Hermes role proposal |
| --- | --- | --- |
| Agent definition, Agent identity and immutable Release | Woobe domain and release pipeline | Deterministic input to a managed runtime projection |
| Acceptance, Run/Session identity, authorization and terminal state | Woobe Core and its existing durable stores | Receives opaque handles and returns normalized events/results |
| Canonical Run event journal and sequence | Woobe journal boundary (Mongo journal; PostgreSQL projections; Redis coordination/buffering) | Emits derived events/checkpoint references; never writes a second canonical journal |
| Provider/model policy and credential resolution | Woobe ModelSpec, environment and credential handles | Uses an authorized provider adapter; no portable raw credential values |
| External Context and visibility policy | Woobe acceptance and scoped projection contracts | Receives only the explicitly authorized projection; protected context stays outside model-visible fields |
| Network DAG, node/release binding, budget and invocation identity | Woobe Network domain and `AgentInvoker` boundary | Executes a governed child invocation; cannot create authority or widen scope |
| Profile/SOUL/configuration materialization | Woobe Agent + Release + authorized scope | Derived, deterministic files or in-memory configuration; not a second durable owner |
| Execution location | Woobe target contract and policy | Local isolated worker first; a Node is a location/execution contract, not a remote deployment requirement |

The proposed adapter contract is `Invoke v1`, `Result v1` and `Event v1`, derived from `specs/01-FOUNDATION.md` and `specs/06-NETWORKS.md`. These are Woobe–Hermes boundary proposals, not APIs confirmed at the investigated Hermes revision. Any implementation must use opaque, server-resolved context/credential handles, versioned schemas and bounded payloads. Woobe assigns canonical event sequence and validates terminal results.

| Proposed schema ID | Conceptual v1 fields | Constraints pending owner review |
| --- | --- | --- |
| `woobe.hermes.invoke/v1` | `schema_version`, `invocation_id`, `parent_invocation_id?`, `run_id`, `session_id`, `project_id`, `agent_id`, `release_id`, `target_node_ref?`, `task{objective,inputs,artifact_refs,expected_output_schema_ref}`, `mode`, `idempotency_key`, `attempt`, `engine_revision`, `config_digest`, `capability_digest`, `deadline`, typed `budget{acceptance_budget_ref,reservation_ref,reservation_idempotency_key,network{remaining_depth,max_invocations_remaining,remaining_timeout_seconds,max_result_chars,max_concurrent_children},token_budget_ref?,cost_budget_ref?}`, `protected_context_handle?`, `credential_handle?`, `trace_correlation_id` | `target_node_ref` is required only for Network children. `task` and artifact refs are bounded, typed and authorized. Woobe resolves budget refs and atomically reserves before child dispatch; the worker cannot mint/enlarge a reservation. Missing/unreadable/expired budget or reservation data fails closed; token/cost-consuming work also fails closed without its measurable budget ref. Handles are opaque/server-resolved; never raw secrets, protected values, unrestricted paths or authority claims. Exact schema/limits remain pending owner review. |
| `woobe.hermes.result/v1` | `schema_version`, `invocation_id`, `status`, bounded `result`, optional `structured_result`, typed `artifact_refs[]`, `error_code?`, `usage`, `checkpoint_ref?` | `status` maps to existing Woobe Run/Invocation states; it does not create public status values. Structured output and artifact ACLs are validated. No raw chain-of-thought or unbounded output. |
| `woobe.hermes.event/v1` | `schema_version`, stable `event_id`, `invocation_id`, `parent_invocation_id?`, `source`, `source_sequence`, `event_kind`, `occurred_at`, sanitized `payload`, `visibility_scope`, `usage_delta?`, `trace_correlation_id` | `source_sequence` is worker-local; Woobe deduplicates and assigns canonical journal sequence. Model, user-stream, trace and audit visibility stay separate. |

Exact types, enum mappings, payload limits and compatibility rules remain open. The complete field matrix and budget proposal are recorded in [WHF-002's decision matrix](../agents/hermes-foundation/WHF-002-DECISION-MATRIX.md).

## Proposed decisions

| ID | Proposal — still pending owner ratification | Required evidence before dependent behavior |
| --- | --- | --- |
| D01 | Pin an upstream Hermes revision for each distribution; prefer public extensions and narrow adapters; permit only a minimal, inventoried fork if necessary | SBOM, license review, lock and reproducible build, POC, upstream patch ledger |
| D02 | Isolate the worker per execution/scope by default; permit in-process use only after proving concurrent isolation and compatibility | Concurrent sessions, globals, `HOME`/environment, signals, cancellation, timeout and no late side effects |
| D03 | Woobe remains the only authority for identity and durable Woobe state; Hermes state is derived/checkpointed through a versioned adapter | Ownership map, crash/recovery and replay evidence; one writer per fact |
| D04 | Materialize a profile from Agent + immutable Release + authorized scope; retain stable session identity; never store raw credentials in portable assets | Deterministic lifecycle, storage, safe-path, revocation and cross-scope tests |
| D09 | Reuse compute backends only behind isolation; model Nodes as a location/execution contract; local worker and fake Node are sufficient for this sprint | Threat model, fake-node routing and evidence that context/authorization remain scoped |
| D10 | Cut over only through a new immutable candidate Release that pins runtime/config/state; preserve safe legacy read/replay and rollback to a compatible Release/state | Restore, migration, compatibility and rollback rehearsal before any cutover decision |

## Consequences if ratified

- No downstream ticket may treat the Hermes investigation commit or the current `master` pins as a distribution decision.
- Failure to prove isolation or an upstream capability gap becomes an explicit blocking decision with evidence and options; it is not permission to invent a substitute.
- Worker IPC, checkpoint format, ownership tables and release pins must be additive and versioned. Woobe Core remains transport-neutral; API and Workers compose through Core boundaries.
- No deploy, production Node, external provider, real credential or runtime default change is authorized by this ADR.

## Owner disposition

**Pending.** The owner must record `ratified`, `amended` (with the affected D IDs), or `rejected/deferred` for each proposal in #223. Until then, this ADR is not accepted and creates no implementation authorization.

## Normative references

- `specs/00-DECISOES.md`: D01–D04, D09–D10.
- `specs/01-FOUNDATION.md`: reuse-first, process boundary, materialization and conceptual envelope/result.
- `specs/05-DURABILITY.md`: Woobe ownership, checkpoint and recovery.
- `specs/06-NETWORKS.md`: Woobe DAG, invocation and fake Node boundary.
- [WHF-001 baseline](../agents/HERMES_FOUNDATION_BASELINE.md): observed source paths, state map, evidence limits and #220 intersection.
