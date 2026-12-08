# WHF-001 — Hermes Foundation inventory and baseline

**Status:** baseline report for review; it does not ratify D01–D12, authorize
runtime behavior changes, or establish Hermes compatibility.
**Scope:** Woobe master snapshot `ed4a5ee09a1b290e60e5a0009cab4d998409a749`
and Hermes investigation pin `eb2fe3489fef89981649a559d784ef6098e5e4d4`.
**Normative input:** [migration v1.0 package](hermes-foundation/README.md),
SHA-256 `3c6893345bbba7ba1d2cab223419d9de8f64f57c87e8296fb0eb5c09e1eba8fc`.

## Evidence and limits

The supplied ZIP is archived byte-for-byte at
[`hermes-foundation/v1.0/Woobe-Hermes-Foundation-Migration-v1.0.zip`](hermes-foundation/v1.0/Woobe-Hermes-Foundation-Migration-v1.0.zip).
Its SHA-256 matches the value recorded in the migration issue, every entry in
its internal `SHA256SUMS` passed, and its `tools/validate.py` returned PASS for
52 ticket IDs, 14 waves, 11 linked specs and topological dependency order. The
validator explicitly covers package structure only, not product code or
upstream compatibility.

The Woobe checkout was clean at the starting commit. Its local branch was
`work`; GitHub's protected integration/PR target is `master`. The original
checkout and isolated ticket worktree both started at
`ed4a5ee09a1b290e60e5a0009cab4d998409a749`, the `origin/master` observed at
setup. The ticket worktree is `whf/222-baseline`; `AGENTS.md` gains an index
link and the report and source archive are the WHF-001 deliverables. The independent
Hermes checkout was clean at the exact investigation commit shown above. This
report records repository paths and symbols inspected at those commits. It
does not claim every path below has been behaviorally validated.

The inventory source snapshot remains the original `master` commit
`ed4a5ee09a1b290e60e5a0009cab4d998409a749`. After the first validation run,
PR #276 (separate blocker issue #275) merged a dependency-only security fix to
`master` as `aa0d08cd8fe24089e75612e941cedace559649f0`. It updated vulnerable
Python dependency constraints, the lock and Dockerfile lower bound; it did not
change Agent/Network source code or the symbols inventoried here. The final
Compose and local container scans below used the corrected dependencies, and
PR #276's required checks passed on that code. At the time this report was
written, PR #274's exact-head checks remained the final WHF-001 merge gate;
that pre-merge status is superseded by the post-merge update below.

The Hermes reference was fetched and checked out at the exact investigation
commit in the package, `eb2fe3489fef89981649a559d784ef6098e5e4d4`. The package
had earlier observed `main` at `5c2fee9c53c12539dfe3c08782337b83984a98fb`; a
fresh `git ls-remote` during this audit returned `5e95aac3ffa133fafd07de71fa87acb4faa4dde8`.
Neither newer `main` observation replaces the v1.0 investigation pin or
approves a distribution pin. Hermes root `LICENSE` at the investigation pin
identifies MIT, copyright Nous Research (2025). Transitive dependency and
optional plugin licenses still need a separate distribution review.

`woobe` supports Python `>=3.14`; Hermes v1.0 investigation `pyproject.toml`
declares `>=3.11,<3.15`. This is metadata overlap only, not proof that the
runtime, native wheels, concurrency model, or dependencies are compatible.

## Runtime and ownership map

The following is a source navigation map for the pinned Woobe tree, not an
approved target architecture.

| Concern | Woobe source of truth and relevant symbols |
| --- | --- |
| Agent definitions and releases | `packages/woobe-core/src/modules/agent/domain/entities.py`: `Agent`, `AgentPrompt`, `AgentContract`, `AgentModelConfig`, `AgentRelease`; `domain/execution_definition.py`: `AgentExecutionDefinition`, `AgentExecutionSnapshot`. |
| Agent execution planning | `application/execution_strategy_registry.py`: `ExecutionStrategyRegistry`; `application/interfaces/execution_strategy.py`: `ExecutionStrategyRequest`, `ExecutionStrategy`, `ExecutableExecutionStrategy`, `ExecutionStrategyResolver`; `application/execution_snapshot.py`: `AgentExecutionSnapshotResolver`. |
| Agent entry and composition | `modules/agent/entrypoint.py` exports `build_internal_agent_runtime` and related public builders. `modules/agent/background_boundary.py` exposes worker-facing boundaries. `modules/agent/infra/execution/agent_tool_runtime_gateway.py`: `AgentToolRuntimeGateway`. |
| HTTP runtime | `packages/woobe-api/src/runtime_composition.py`: `RuntimeHttpComposition`; transport controllers live below `packages/woobe-api/src/woobe_api/http/agent/` and `.../http/network/`. HTTP is a host, not the persistence owner. |
| Worker runtime | `packages/woobe-workers/src/woobe_workers/consumers/agent/ask_job_worker.py` composes Agent work through Core boundaries. `composition/network_agent_runtime.py`: `ProjectRAIAgentInvoker` adapts the Network-owned `AgentInvoker` protocol to the Agent runtime. |
| Network graph and execution | `modules/network/domain/entities.py`: `NetworkDefinition`, `Network`, `NetworkVersion`, `NetworkSession`, `NetworkExecution`, `NetworkInvocation`; `domain/graph.py` validates graph structure. `application/runtime.py`: `AgentInvoker`, `NetworkExecutionStore`, `NetworkExecutor`, `InternalDelegationTool`. |
| Model and provider contracts | `modules/agent/domain/model_spec.py`: `ModelSpec`; `application/model_runtime.py` and `application/interfaces/model_runtime.py`; `infra/adapters/model_provider_registry.py` contains provider adapters. Model semantics are not restricted to chat LLMs. |
| Tools and skills | `application/interfaces/tool_runtime.py`: `ToolRuntimeRegistry`; `infra/execution/agent_tool_runtime_gateway.py`: `AgentToolRuntimeGateway`; `infra/adapters/tool_executor.py`: `HttpToolExecutor`; `domain/skills.py`: `Skill`, `SkillVersion`; `application/skill_runtime.py`: `SkillRuntime`; `application/context_managers/standard_skills.py`: `StandardSkillsContextManager`. |
| Context and knowledge | Agent `domain/external_context_contract.py` defines scoped resolution; `application/context_managers/standard.py`: `StandardContextManager`; `application/context_assembler_registry.py`; `application/rag/knowledge_strategy.py`. External Context and Knowledge/RAG have existing Woobe contracts. |
| Durable execution state | Agent `infra/database/models.py`, `run_models.py`, `runtime_session_repository.py`, and `agent_run_repository.py` store domain records; Network `infra/database/models.py` and repositories store Network records. PostgreSQL owns durable application state. |
| Event journal and coordination | `shared/contracts/run_event_journal.py`: `RunEventJournalPort`, `DurableRunEvent`, `RunCheckpoint`; `shared/infra/mongodb_run_event_journal.py`: `MongoDBRunEventJournal`; `shared/infra/redis_execution_state.py` and `redis_run_event_buffer.py` support hot coordination/buffering. RabbitMQ is the async delivery mechanism. |
| Public compatibility and evidence | `docs/runtime/ASAC_RUNTIME_IDENTITY.md`, `docs/runtime/STREAMING.md`, `docs/runtime/UNIFIED_OBSERVER.md`, package v1/v2 specs, release and portable-definition implementations. Agent Runs and Network Runs remain distinct; Releases are immutable snapshots. |

The actual Woobe entry surface is separated across Core module entrypoints,
API process composition, and Workers process composition. The canonical event
journal and run identity remain Woobe-owned. No implementation change in this
ticket transfers a table, writer, authorization decision, release identity or
public contract to Hermes.

## Observed dispatch and ownership paths

Graphify 0.9.128 extracted the checked-out repository with
`graphify extract . --code-only --no-cluster --max-workers 4 --out /tmp/whf-222-graph`.
The AST graph contained 29,155 nodes and 81,181 edges from 3,020 code files;
182 classified code files produced no symbols. Graphify skipped four
potentially sensitive image files and the ignored `.test-artifacts/` tree.
Extraction did not use an LLM or clustering. The graph was temporary and is
not committed.

All query/path commands below used
`--graph /tmp/whf-222-graph/graphify-out/graph.json`.
The seeded query
`graphify query "HTTP runtime composition routes Agent and Network runs to their execution and persistence components" --seed packages_woobe_api_src_runtime_composition_runtimehttpcomposition_run --depth 3 --budget 1000`
found the Agent/Network dispatch split, `run_network_http`, the public runtime
environment guard, request/response adapters and streaming/re-attach
entrypoints; it traversed 156 nodes. The seeded query
`graphify query "NetworkExecutor invokes Agent runtime and stores its completion" --seed packages_woobe_core_src_modules_network_application_runtime_networkexecutor_execute --depth 3 --budget 1200`
found `invoke_node`, delegation and budget handling across 47 nodes. The path
`graphify path packages_woobe_core_src_modules_network_application_runtime_networkexecutor_execute packages_woobe_workers_src_woobe_workers_composition_network_agent_runtime_projectraiagentinvoker_invoke --undirected`
returned two `references` hops through `AgentInvocationResult`; Graphify labels
the path `EXTRACTED` with a weak reference relation. It is navigation evidence,
not proof of a dynamic call. `graphify callers MongoDBRunEventJournal.write_batch`
reported the worker's injected journal-port call as a graph miss. The source
code below confirms that boundary directly. Dependency injection, protocol
dispatch and cross-process queues limit static call-graph completeness.

| Dispatch surface | Source path cross-checked against the graph and nearby tests | State and terminal ownership |
| --- | --- | --- |
| Public Agent run / stream | `RuntimeHttpComposition.run()` calls Core `public_run_composer()` and adapts `PublicRunController.handle`; stream uses `build_public_stream_components()` and `PublicRuntimeStreamController`. | Agent runtime, Release and Session records are Core/PostgreSQL-owned. Public Run observation uses Woobe runtime observers and the shared journal boundary. |
| Background Agent job | Core `public_create_job_composer()` writes `AskJob`; `AskJobWorker._process_job()` constructs the transaction-bounded Agent runtime and records job completion through the Agent repository. | PostgreSQL is authoritative for Agent/Job records; worker delivery remains in Woobe. |
| Public Network run / stream | `RuntimeHttpComposition` checks the authenticated target, enforces Network environment policy, then calls `run_network_http()` / `stream_network_http()`. `_submit()` resolves the session and submits through the Network boundary service. | Network execution/version/session/invocation records belong to Core/PostgreSQL. Redis carries execution ownership, leases, event ingress and cancellation coordination; RabbitMQ delivers worker jobs. |
| Network Agent dispatch | `NetworkExecutionProcessor.process()` loads the durable execution, acquires its Redis lease, then calls Core `NetworkExecutor.execute()`. Its `AgentInvoker` is composed by `ProjectRAIAgentInvoker`, which calls `build_internal_agent_runtime()` and forwards invocation context. | Network keeps DAG, immutable binding, depth/invocation/time budgets, parent/child IDs and finalization authority. The Network finalizer writes terminal state; Agent Run identity remains Woobe-owned. |
| Durable Run events | `RunEventPersistenceWorker._persist_batch()` calls the injected journal port, advances the Mongo durable sequence, projects Agent/Network read models, and only then acknowledges Redis entries. `worker_main.py` composes `MongoDBRunEventJournal`, Redis buffer, and Agent/Network projectors. | MongoDB is the durable event journal; PostgreSQL owns projected Agent/Network state; Redis is ingress/buffer and coordination, not canonical history. |
| Agent tool dispatch | `AgentToolRuntimeGateway.build_tool_definitions()` and `execute_tool()` mediate runtime tools; the Agent runtime receives the gateway executor. Network internal delegation is separately created and budgeted inside `NetworkExecutor`. | Woobe capability, credential, and context authorization stays at the gateway and Network boundary. Hermes tool/plugin dispatch is not currently an authority. |

The inspected fixture for Network acceptance is
`test_network_runtime_executes_real_agent_against_fake_custom_provider_with_two_commits`
in `tests/integration/network/test_network_runtime_fake_provider_postgres.py`
(four configuration modes). It asserts the successful fake-provider modes
make one request, return the expected output and token counts, persist one
completed Network invocation and Agent Run with matching identities, and
finalize through two commits; the missing-config mode asserts zero provider
calls. The adjacent bridge fixture
`test_network_invoker_uses_public_transaction_bounded_agent_runtime` covers
context propagation, delegation/tool execution, streaming and cleanup. Neither
fixture is described as a completed smoke run until executed successfully.

Profiles, Skills, goals, Kanban, scheduling, plugins and environments were
checked as distinct Woobe authorities rather than inferred from similarly
named features. Woobe has Agent/Prompt/Contract/ModelConfig entities and frozen
Release execution snapshots, but no Agent `Profile` entity was found in the
Agent domain. `shared.security.control_plane.system_profiles()` is a control
plane authorization map, not an Agent profile. Skills are first-class Woobe
records (`Skill`, immutable `SkillVersion`, `SkillCatalog`, `SkillRuntime`) with
project/version/hash and run-local activation; Hermes profile/skill mechanisms
can only be considered as materialization or loader candidates. No first-class
Agent Goal, Kanban or scheduler service, nor an Agent plugin authority, was
located in Core/Workers. Existing AskJob processing and Network execution are
not those capabilities. Runtime environment policy is represented by Woobe
snapshot validation, `AgentRuntimeEnvironmentGuard`, and
`AgentRuntimeEnvironmentStateModel`; Hermes browser/terminal/code providers
remain deferred behind explicit Woobe decisions and an isolated broker.
Graphify's `def Goal`, `def Kanban`, `def Plugin` and `def ContextProfile`
returned no symbol in the Woobe graph; this is scoped inventory evidence, not
a claim about every external package or product module.

## Hermes source candidates at the investigation pin

Paths and symbols below were located in the sparse checkout of the pinned
Hermes revision. Their presence is not a compatibility or isolation claim.

| Capability | Hermes candidate | Initial evidence-only direction |
| --- | --- | --- |
| Agent loop | `run_agent.py`: `AIAgent`; `agent/conversation_loop.py`: `run_conversation` | Candidate for loop reuse behind a Woobe adapter; compatibility, cancellation and event mapping are unproven. |
| Profiles and SOUL | `hermes_cli/config.py` profile/config lifecycle; `agent/coding_context.py`: `ContextProfile`; root `SOUL.md` | Candidate materialization substrate. Hermes user profile files and global configuration must not become Woobe authority or carry ported credentials. |
| Providers | `agent/provider_registry.py`: `ProviderRegistry`; `agent/provider_route_hooks.py`: routing hooks | Compare against Woobe `ModelSpec`, frozen release binding, credential scope and non-LLM operations before reuse. |
| Tools | `tools/registry.py`: `ToolEntry`, `ToolRegistry`; `agent/tool_executor.py`; `tools/managed_tool_gateway.py`: `ManagedToolGatewayConfig` | Candidate registry/executor behind mandatory Woobe authorization and deny-by-default capability gates. |
| Skills | `agent/skill_utils.py`, `agent/skill_bundles.py`; `tools/skills_hub_models.py`: `SkillSource`; `tools/skills_hub.py` | Candidate loader/catalog. Woobe skill version, project scope, release snapshot and provenance remain authoritative. No automatic hub/plugin download. |
| Context and compression | `agent/context_engine.py`: `ContextEngine`; `agent/context_compressor.py`: `ContextCompressor` | Candidate context engine; Woobe External Context projection, run budgets, immutable snapshots and Knowledge binding must remain governed. |
| Memory | `agent/memory_provider.py`: `MemoryProvider`; `agent/memory_manager.py`: `MemoryManager` | Potential provider reuse; this audit did not find a first-class Agent memory-provider module under Woobe Core. Scope, retention, tenancy and secret handling are open design work. |
| Plugins and hooks | `hermes_cli/plugins.py`, `agent/provider_route_hooks.py`, plugin middleware/hooks in `hermes_cli/` | Defer until allowlisting, deterministic materialization, capability-off enforcement and licensing are specified. Do not auto-enable plugins. |
| Delegation and subagents | `agent/delegation_registry.py`, `agent/delegation_backends.py`: `DelegationBackends`; `agent/subagents/worker_ledger.py`: `WorkerDelegationLedger` | Candidate execution primitives. Woobe DAG, principal, child scope, idempotency and budget remain authoritative. |
| Goals, Kanban and scheduling | `cron/jobs.py`: `create_job`, `compute_next_run`, `load_jobs`; `cron/scheduler.py`; Hermes CLI Kanban modules | Candidate persistence/dispatch primitives only. The Woobe repo has no matching first-class Agent goal/Kanban/scheduler module found in this audit. Acceptance, opt-in, leases and run identity require explicit Woobe contracts. |
| Browser, terminal and code environments | `agent/browser_provider.py`: `BrowserProvider`; `agent/terminal_env_provider.py`: `TerminalEnvironmentProvider`; `tools/code_kernel.py`: `KernelRegistry` | Defer behind an isolated execution broker and explicit per-release policy; no unrestricted runtime shell or implicit external side effects. |
| Session state and recovery | Hermes `agent/runtime_session_store.py`: `RuntimeSessionStore`; `agent/session_persistence.py` | Derived/cache state only if a later decision proves it safe; Woobe Run/Session identity, journal, recovery and terminal state remain canonical. |

Hermes v1.0 provides an implementation surface broad enough to justify further
reuse tests. This snapshot alone does not prove that each candidate exists in
the desired form, is stable public API, is license-safe with optional
components, or can meet Woobe concurrency/identity/security contracts.

## Capability disposition matrix (proposals, not approvals)

The table is a review aid requested by WHF-001. `Adapt` and `defer` entries
are provisional. No D01–D12 decision is marked accepted by this baseline.

| Capability / WHF tickets | Inventory evidence | Provisional disposition |
| --- | --- | --- |
| Profiles, SOUL, materialized config — WHF-006, 043 | Woobe Agent/Release configuration in `domain/entities.py`, `execution_definition.py`; Hermes `ContextProfile` and config profile flow. | **Adapt** Hermes materialization; retain Agent/Release and scoped Woobe configuration as source of truth. |
| Loop, models, providers, structured output — WHF-005, 009, 010, 016 | Woobe `ModelSpec`, execution-strategy registry and frozen snapshot resolver; Hermes `AIAgent`, `run_conversation`, provider registry. | **Adapt/replace conditionally** the conversational loop only after a compatibility and cancellation POC; **retain** ModelSpec, provider credential ownership and release pinning. |
| Capability catalog and native tools — WHF-007, 008, 012 | Woobe ToolRuntimeRegistry, `AgentToolRuntimeGateway`, `ToolRuntimeRegistry`; Hermes `ToolRegistry`/`ToolEntry`. | **Adapt** registry behind Woobe policy; **retain** enforcement and capability-off checks at every dispatch path. |
| External Context — WHF-011 | Woobe field-scoped External Context contract and Network child projection. | **Retain** Woobe resolution/protection; use only a narrow bridge if a later POC proves safe. |
| HTTP and MCP tools, approvals — WHF-013–015 | Woobe HTTP/MCP execution ports, credential scope, approvals and runtime gateway; Hermes tool executor surface. | **Retain/adapt** existing Woobe integrations; Hermes may execute only through the existing governed boundary. |
| Plugins and middleware — WHF-017 | Hermes hooks/plugin support; no matching general Woobe Agent plugin authority located in this audit. | **Defer** until allowlist, provenance, deterministic release capture, disable/bypass tests and license review are approved. |
| Skills and Skill Hub — WHF-018, 019 | Woobe `Skill`, `SkillVersion`, `SkillRuntime`; Hermes skill bundles and `SkillSource`. | **Adapt** loader mechanisms; **retain** Woobe version, Project scope and Release identity. Hub learning remains opt-in/deferred. |
| Memory and search — WHF-020, 021 | Hermes `MemoryProvider`/`MemoryManager`; Woobe persistent Session history and event journal, but no equivalent scoped memory provider found. | **Defer/adapt** provider only after an explicit Woobe namespace, retention and authorization model; **retain** session and journal ownership. |
| Context, compression and Knowledge — WHF-022, 023 | Woobe context assembly, External Context, Knowledge strategy and vector snapshots; Hermes `ContextEngine`/`ContextCompressor`. | **Adapt** compression/context engine behind Woobe budget/context ports; **retain** Knowledge snapshots and protected-context handling. |
| Session, Run, journal, recovery and observer — WHF-024–028 | Woobe Agent/Network entities, PostgreSQL repositories, Mongo journal, Redis coordination and observer events; Hermes runtime session store. | **Retain** Woobe identity, durability, journal and terminal evidence; use Hermes state only as derived state after recovery proof. |
| Managed delegation, subagents, Network messaging/artifacts — WHF-029–033 | Woobe Network DAG, `AgentInvoker`, `NetworkExecutor`, persisted invocation and event records; Hermes delegation and worker ledger. | **Adapt** Hermes dispatch; **retain** Woobe Network release, DAG authorization, parent/child run IDs, budgets and artifact projection. |
| Goals, Kanban, cron — WHF-034–036 | Hermes goal/task/scheduler candidates; no first-class Woobe runtime goal or scheduler subsystem found here. | **Defer** until Acceptance entry, persistence authority, leases, opt-in and finite-cycle limits are decided. |
| Browser, terminal, filesystem, code, computer use and Nodes — WHF-037–042 | Hermes browser/terminal/code providers; Woobe has governed HTTP/MCP and application runtime boundaries. | **Defer** behind a local fake broker/threat model and per-capability tests. **Remove** no Woobe capability in WHF-001. |
| Portable definitions, ASaC, clients and UI — WHF-043–046 | Woobe schemas, immutable release provenance, API/runtime-client/frontend and Embed contracts. | **Retain** public Woobe contracts; add only backward-compatible projections once approved. |
| Migration, benchmark, cutover and cleanup — WHF-047–052 | Woobe immutable Releases and historical runtime evidence; Hermes pin/version still undecided. | **Defer** migration/cutover/removal until ratified D01–D12, compatibility evidence, rollback rehearsal and benchmark thresholds. |

`Remove` is deliberately empty: this baseline contains no proof that any Woobe
implementation is safely redundant. Cleanup belongs to WHF-051 after the
specified acceptance and cutover evidence.

## Pending PR #220 intersection

At audit time, PR [#220](https://github.com/A1b3rt0M3rcad0/woobe/pull/220)
was open, based on `master`, with head
`6318f632bf315f61924df25fe2c96539cda28f6f`; it was not a merged dependency of
WHF-001. Its paginated file listing contains 1,387 changed paths. It overlaps
the areas this report inventories, including `docs/agents/DOMAIN_INDEX.md`,
`docs/testing/COMPOSE_TESTS.md`, `compose.test.yaml`, Agent and Network Core,
API and Worker runtime code, and unit/integration tests. In particular, its
diff touches Agent runtime contracts and Network bridges, so conclusions below
describe the pinned `master` base only and must be rechecked if #220 merges
before review/merge.

The chosen report and archive paths do not occur in the #220 file listing. This
allows the baseline artifact to be kept separate while preserving the warning
that runtime inventory, test fixtures and Compose observations can change when
the pending PR lands. No #220 changes are included in this report's Woobe
source commit.

## Validation record

These are actual observations so far; no unrun check is presented as passing.

| Check | Result | Evidence / next action |
| --- | --- | --- |
| Migration archive integrity | PASS | ZIP SHA-256 matches v1.0 and GitHub issue record; all entries in archive `SHA256SUMS` passed. |
| Migration package structure | PASS | `python3 tools/validate.py` from extracted archive: 52 unique IDs, 14 waves, 11 specs, valid topological order. Script labels itself structural validation only. |
| Woobe branch and tree | PASS | Protected integration branch `master`; clean initial tree at `ed4a5ee09a1b290e60e5a0009cab4d998409a749`. For final validation, the WHF-001 worktree merged `origin/master` after blocker PR #276; resulting pre-merge master HEAD was `aa0d08cd8fe24089e75612e941cedace559649f0`. |
| Hermes reference | PASS | Checked out exact v1.0 investigation commit `eb2fe3489fef89981649a559d784ef6098e5e4d4`; root LICENSE is MIT. |
| Graphify graph/query/path | PASS WITH LIMITS | Graphify 0.9.128 generated the 29,155-node/81,181-edge code-only graph. The API dispatch and Network executor queries ran; one NetworkExecutor→ProjectRAIAgentInvoker path returned a weak `references` path. Dynamic journal injection had no graph path and was verified against source. Graphify output was temporary and not committed. |
| Python install and quality gate | PASS | `uv sync --frozen --all-groups --extra test` passed on Python 3.14.10. `UV_CACHE_DIR=/tmp/uv-cache uv run --no-sync pytest -q tests/quality_gate`: 85 passed. `--no-sync` and the task-local cache were needed after the default uv cache path proved read-only. |
| Runtime architecture tests | PASS | `UV_CACHE_DIR=/tmp/uv-cache uv run --no-sync pytest -q tests/architecture/test_chat_surface_runtime_boundary.py tests/architecture/test_context_assembler_boundary.py tests/architecture/test_execution_strategy_boundary.py tests/architecture/test_execution_strategy_ownership.py tests/architecture/execution_strategy/test_strategy_import_quality_gate.py tests/architecture/test_runtime_client_boundary.py tests/architecture/test_runtime_observer_boundary.py tests/architecture/test_runtime_process_composition_packaging.py tests/architecture/test_primary_release_units.py`: 79 passed. |
| Release state-machine tests | PASS | `UV_CACHE_DIR=/tmp/uv-cache uv run --no-sync pytest -q tests/unit/test_release_orchestrator.py tests/unit/test_release_workflow_graph.py tests/unit/test_release_registry_state_machine.py tests/architecture/test_automatic_platform_release.py`: 71 passed, 10 subtests passed. |
| Architecture policy | PASS | `PYTHONPATH=tooling/quality-gate/src UV_CACHE_DIR=/tmp/uv-cache uv run --no-sync python -m quality_gate.architecture.checker --policy-dir tooling/quality-gate/src/quality_gate/architecture/policies`: zero violations for Agent, Chat Surface, Core, Identity, Metering, Network, Observability and Package. Python emitted a `runpy` import-order warning; the checker completed with PASS. |
| Go/CLI validation | PASS | `.github/workflows/tests.yml` pins Go 1.27.1 for CLI commits (`a44c0804143a86576479c5c5e83836c595a496b4`, `813b2d88d5ff2891ca4f9d49b3ffb460264da563`); its `go mod verify` and `go build -trimpath -ldflags ...` steps passed locally with checksum-verified Go 1.27.1. Version JSON reported the pinned Woobe CLI commit. `.github/workflows/quality-gate.yml` separately uses Go 1.25.x for actionlint; `go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.7 -shellcheck= -color` passed locally. |
| Compose contract and backend mocked suite | PASS | `docker compose -f compose.test.yaml config --quiet` passed. `docker compose -p whf-222-mocked -f compose.test.yaml -f /tmp/whf-dockerfix/compose.override.yaml run --build --rm backend-mocked`: exit 0, 3,175 tests, 10 subtests, 6 warnings in 40.14s. The temporary Docker build override installed the host CA bundle and enabled system certificates for uv; repository Docker/Compose files were unchanged. |
| Canonical backend Compose after #275 dependency fix | PASS | Independent QA ran `docker compose --parallel 1 -p whf-275-qa -f compose.test.yaml -f /tmp/whf275-qa-compose.override.yaml up --build --abort-on-container-exit --exit-code-from tests tests`: exit 0. `backend-mocked.xml`: 3,175 passed, 0 failed/skipped. `backend-integration.xml`: 475 total, 391 passed, 84 explicit skips, 0 failed. Skips: 72 CLI E2E tests require a compiled/configured CLI binary; 12 billing/tools cases do not exist in this repository. The image runtime versions were certifi 2026.11.20, dnspython 2.9.2, pymongo 4.20.2 and pypdf 6.21.4. JUnit hashes: mocked `3ecc3a34fb3a2543b5fa464ecfd2bd148518a7cedfc943c7faf72ae054e434c1`; integration `0db0aebe95b8882fc42a16657028ef24b27a9077cfb0614f307cd8b9838f4b77`. |
| Compose setup limitations (resolved) | PASS ON SERIAL RETRY | Initial build hit Cloud proxy `UnknownIssuer`; retry with only a temporary trusted CA and `UV_SYSTEM_CERTS=true` retained TLS verification. The first parallel VFS build ran out of space before tests started; serial `--parallel 1` retry completed as above. Local service fake-provider routing used `NO_PROXY` in `/tmp` only. The isolated project was removed with `down -v --remove-orphans`. |
| Additional replay from WHF-001 worktree | BLOCKED BEFORE TESTS | A later replay after merging #276 could not create its isolated Compose stack: Docker VFS exhausted the host disk (77 MB free). Migrations/tests did not start and no artifact was produced. No global Docker cleanup was run. The PASS above is the independent full Compose QA on the same runtime source and corrected lock from merged #276; at report time, remote exact-head PR #274 checks remained mandatory (pre-merge status, superseded below). |
| Independent fake Agent/Network + journal smoke | PASS | The integration JUnit includes `test_network_runtime_executes_real_agent_against_fake_custom_provider_with_two_commits` in legacy/remote/missing/migrated modes, `test_network_invoker_uses_public_transaction_bounded_agent_runtime`, and `test_redis_buffer_is_persisted_to_mongodb_with_contiguous_watermark`. Assertions verify one fake-provider request, matching invocation/Agent Run identity and two commits (missing config asserts zero calls); the separate Redis/Mongo test checks contiguous journal sequences and terminal watermark. Tests do not print literal UUIDs; no UUIDs are copied into the report. |
| Container security scan / PR #276 | PASS | The resolved baseline scan found fixed Python dependency findings; separate blocker PR #276 updated constraints, lock and Dockerfile's duplicate pypdf lower bound. Required CI `containers` run `48081853957` built/scanned API, Workers, Web and ChatSurface and passed, including multiarch builds. Local Trivy v0.70.0 with `CRITICAL,HIGH`, `ignore-unfixed` and exit code 1 found no fixable HIGH/CRITICAL in API/Workers. JSON SHA-256: API `8c248a58444c97fc6195a279cf9d1952b32f62b35dc292fb7bc756d1d8bc852`; Workers `ca996a06d6fed44ca2f3989a2d33b14639f12580013018f78fa93dec5c022c31`. At report time, PR #274's post-sync checks remained the final gate; see post-merge update below. |
| Independent code review | PASS | The independent reviewer raised and rechecked the Go-version, Compose-error and Graphify query-count findings. All were corrected; the final review reported no remaining content findings. |
| PR #220 | OPEN / overlap found | Head `6318f632bf315f61924df25fe2c96539cda28f6f`; not merged. Revalidate affected source/test observations if it merges. |
| Kanban board | NOT CONFIGURED | GitHub issue #222 has no project item, labels or milestone. No board was created; use the canonical issue and PR evidence unless the owner configures a project. |

## Decisions and remaining gates

The migration archive is now versioned in the repository, so future workers
can resolve the normative input without relying on a temporary attachment
path. The package itself states issue creation is not approval. No evidence of
owner ratification for D01–D12 was found while preparing this report. WHF-001
can inform those decisions, but the report must not be interpreted as their
approval. WHF-002 remains blocked until the owner records the required
ratifications.

### Historical pre-merge status

When this baseline was first written, WHF-001 was incomplete pending PR #274's
merge and post-merge smoke verification. The exact-head CI, independent fake
Agent/Network smoke, final review, target-base recheck against open PR #220,
and original TLS/disk setup retry described above record that pre-merge state.
This status is retained as history and superseded by the update below. No
behavior change, deployment, cutover or migration was authorized by this
inventory.

### Post-merge update

PR #274 merged with merge commit
`133e306a7f05c049b74950bd0ae3da136cdf0201`; the merged PR head was
`d80e83cb07230b4e81fcdef14bf1c18ce9d66ad3`. Post-merge acceptance run `48104309095` and tests run
`48104309550` passed. This closes the WHF-001 merge and post-merge validation
gate. D01–D12 remain pending owner ratification; this merge and its validation
do not approve those architecture decisions.

### Owner ratification update — 2026-12-08

After this WHF-001 baseline and its post-merge update were recorded, the owner
explicitly replied in the #223 decision review: “Ratifico D01–D12 e os valores
propostos”. This is a later decision record and does not alter the observations
or historical statements above. The owner accepted the D01–D12 directions as
written in the WHF-002 matrix, including D07's maximum four concurrent temporary
children per parent and inherited, atomic parent Accepted Run budgeting that
fails closed when no canonical measurable budget exists; D08's five-cycle,
24-hour-per-activation and one-active-Run-per-Goal limits; and D11's numeric
thresholds (100% applicable deterministic tests, zero bypasses/unauthorized
effects, at most 1.0 percentage-point quality/schema drop, at most 10% p95 and
known-price cost regressions, and at least 30 controlled repetitions per
scenario). No absolute token/cost ceiling, exact Hermes distribution revision,
implementation-level schema types, runtime behavior or production activation
was selected or proven by this decision. The dependent issues still require
implementation evidence and their own dependency/acceptance gates.
