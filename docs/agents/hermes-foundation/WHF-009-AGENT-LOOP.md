# WHF-009 — Hermes Agent Loop adapter

This ticket connects the pinned Hermes loop to Woobe's existing outer
`ExecutionStrategyResolver`. It does not add a Hermes item to the selectable
ExecutionStrategy catalog or change the Standard default.

## Upstream surface and ownership

The pinned source is `NousResearch/hermes-agent` v1.0.0 at
`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`. The worker uses the direct public
Python entry point `run_agent.AIAgent`, calls
`AIAgent.run_conversation(user_message, conversation_history=...)`, supplies
`stream_delta_callback` at construction, and closes the Agent synchronously.
The worker does not import gateway, RPC, persistence or tool-dispatch internals.

Woobe owns Agent/Release identity, provider credential resolution, the Run and
Session lifecycle, canonical stream sequencing, terminal state, durable output
and persistence. Hermes owns only the one conversational turn inside the worker
process. The worker has `max_iterations=1` and empty toolsets. There is no Hermes
Session persistence or second Woobe loop.

## Dispatch and inputs

The resolver inspects the complete frozen engine pin. Legacy Agents keep the
existing Standard runner. A Hermes pin is dispatched only when both runtime
paths are explicitly configured:

- `WOOBE_HERMES_SOURCE_DIR`: clean source tree matching the registered source
  fingerprint for the engine revision.
- `WOOBE_HERMES_PYTHON`: interpreter containing the pinned Hermes dependencies.

The stock Woobe Core image does not bundle either path. If they are absent,
Hermes selection returns the existing 501 runtime-unavailable outcome before
the Standard provider factory can run. Configuring these paths does not change
the default or authorize a deploy.

The Agent's frozen ModelSpec is checked against the engine manifest before the
worker starts. This bounded adapter accepts only the `openai` provider name and
an explicit loopback HTTP(S) base URL. The worker receives a typed, size-limited
history of user/assistant text messages and the current user prompt. Agent
instructions are materialized through the existing profile materializer. It
rejects Tool history, non-text conversation, JSON output, active Woobe Tools or
Knowledge, non-empty External Context, Skills, and other unmapped system
context. Enabled Skill bindings are checked directly in frozen `runtime_config`
before checking any prepared invocation context, so an absent `skill_context`
does not bypass the guard. These paths return an explicit unsupported outcome;
no fallback to Standard occurs for a Hermes-pinned Agent.

## Protocol, streaming and usage

The internal JSONL protocol is schema v2. It accepts only exact typed fields,
bounded user/assistant history, the fixed provider/model fields and a loopback
endpoint. The provider API key remains in the isolated child's environment and
callbacks remain in the parent. `assistant.delta` frames are produced by the
upstream stream callback and mapped to Woobe `token` events. Woobe assigns the
canonical stream event IDs/sequences and emits the terminal event after the
adapter returns. Cancellation is re-raised through the existing run path; the
worker runner terminates its process group and removes its temporary directory.

Hermes usage is not exposed through this bridge. The adapter records a model
call with unknown token and cost values rather than inventing counts. A future
provider ticket may add a versioned usage mapping.

Each execution materializes its profile under a temporary directory. The
existing runner gives the worker unique, allowlisted HOME/HERMES_HOME/cwd and
environment values, verifies the exact Hermes source fingerprint, enforces the
deadline, and removes the worker group after terminal output. The profile and
Hermes state are deleted when the invocation finishes. This process isolation
does not provide an OS sandbox or production network policy.

## Evidence

The new unit tests cover resolver dispatch while preserving the Standard
catalog, minimal ModelRuntimePlan binding (`fixture_minimal_loop_binding` is
separate from `engine_id=hermes`), history and output mapping, assistant delta
mapping, unknown usage, fail-closed unsupported capabilities and protocol
output while Hermes logs are redirected. Existing process/profile tests cover
strict frames, child isolation, deadlines, cancellation and process-group
cleanup. A worker-entrypoint test imports a fake `run_agent.AIAgent` and verifies
the worker sets empty toolsets, a one-iteration bound, and context/memory guards
before returning a fixed answer.

`tests/unit/agent/test_hermes_agent_loop_api_lifecycle.py` sends requests through
the existing FastAPI stream and run-reattach controllers. Its in-memory
acceptance fixture verifies token and answer delivery, one terminal event,
same-ID reattach, cancellation and no post-cancel completion. It uses only a
fake runner/materializer and synthetic IDs; it is not evidence that the external
Hermes package or provider client ran.

The pinned-worker smoke script is configured to use only a loopback fake
OpenAI-compatible server and to check the exact host, fixed response, history,
empty tools and deltas. It passed on this head using Hermes commit
`2e0157dd930767521e3f9ed1a7f61a7b59a0576d` and the isolated interpreter
`/tmp/hermes-whf230-venv/bin/python`: both turns completed with the fixed fake
answer, and all 20 observed HTTP requests used the same local fake provider at
`127.0.0.1:<ephemeral port>` (including 2 chat-completion requests). No
external provider, production service, real
customer data or deploy was used. Compose/build and package-build checks remain
for exact-head CI.
