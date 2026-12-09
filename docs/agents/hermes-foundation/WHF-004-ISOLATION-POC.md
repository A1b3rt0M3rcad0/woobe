# WHF-004 — Hermes process isolation POC

**Status:** bounded proof of concept; not registered as an Agent runtime and not
enabled by default. **Hermes pin:** `NousResearch/hermes-agent` v1.0.0,
`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`.

## Entry point and host decision

At the pinned source, `run_agent.AIAgent` is the documented direct Python API.
`AIAgent.run_conversation(prompt)` returns a dictionary containing
`completed` and `final_response`; `AIAgent.close()` is synchronous. The POC
imports only that public entry point. It does not call the CLI, gateway,
`agent.managed_worker.execute`, or other private gateway/RPC modules.

The chosen POC host is one fresh subprocess per invocation. The in-process
alternative was not selected: Hermes and Woobe still have unproven interactions
around process globals, environment, threads, caches, persistence and
cancellation, while D02 ratifies the isolated worker boundary for the POC.
This is a design decision, not an empirical in-process benchmark or a claim
that the subprocess is an OS sandbox.

The worker uses the pinned `AIAgent` with `max_iterations=1`, empty enabled and
disabled toolsets, no context-file/SOUL/memory/background-review loading, and
quiet logging. It checks that `agent.tools` is empty and fails closed if the
pinned tool surface changes. `HERMES_SAFE_MODE=1` is set in the child; at this
pin it skips plugin discovery, MCP server loading and shell-hook registration.
It is an upstream troubleshooting switch, not an authorization boundary.

## Bridge and isolation

`HermesExecutionEnvelope`, `HermesExecutionEvent` and
`HermesExecutionResult` are Woobe dataclasses in the POC infrastructure
package. They do not expose Hermes types. Schema version 1 uses strict JSONL
frames, exact field sets, duplicate-key rejection, bounded payloads, monotonic
worker-source-sequence checks and request/scope identity checks. These source
sequences are not canonical Woobe event sequences. The request only
accepts the OpenAI-compatible provider and an explicit HTTP(S) loopback
endpoint. Unknown fields and sensitive field names (credentials, callbacks,
tokens, secrets and protected context) are rejected.

The API key is passed separately as `OPENAI_API_KEY` in the child process
environment. It is never serialized into JSON; the runner also rejects a key
that appears in a request, event or result frame. Callbacks stay in the parent
process. There is no protected-context field or Woobe context adapter in this
POC; the smoke uses only a synthetic prompt.

Every invocation receives unique, mode-0700 `HOME`, `HERMES_HOME` and working
directories. The child environment is built from an allowlist, with a fixed
`PATH`, locale and timezone; ambient proxy, cloud, database and provider
credentials are omitted. The runner starts a new process group, enforces the
envelope deadline, translates caller cancellation to a worker-cancelled result,
and terminates the group with TERM then KILL before removing the run directory.
It also terminates child processes left behind after a terminal result.

The isolation has important limits: a process can still access any host files
and network destinations permitted by the operating system. A process group
does not contain descendants that deliberately create a new session. This POC
does not provide a sandbox, network policy, durable session/checkpoint support,
canonical Woobe event sequencing, or tool authorization. It must not be wired
into a production runtime until those contracts and controls are implemented.

## Reproduction and observed evidence

The Hermès dependencies were installed from the pinned checkout's frozen lock
into a disposable directory outside the repository, with no optional/dev
groups. The upstream checkout remained clean at the exact pin.

```sh
UV_PROJECT_ENVIRONMENT=/tmp/hermes-whf225-venv \
UV_CACHE_DIR=/tmp/uv-cache-hermes-whf225 \
uv sync --locked --no-dev --no-install-project \
  --project /tmp/hermes-upstream \
  --python /tmp/uv-python/cpython-3.14.10-linux-x86_64-gnu/bin/python3.14

.venv/bin/python scripts/ci/smoke_hermes_worker_poc.py \
  --hermes-source /tmp/hermes-upstream \
  --hermes-python /tmp/hermes-whf225-venv/bin/python

strace -f -e trace=connect -s 200 -o /tmp/whf225-smoke-connect.log \
  .venv/bin/python scripts/ci/smoke_hermes_worker_poc.py \
    --hermes-source /tmp/hermes-upstream \
    --hermes-python /tmp/hermes-whf225-venv/bin/python
```

The fake server binds `127.0.0.1` on an ephemeral port. In the recorded
strace run, its address was `127.0.0.1:41979`. Hermes made these metadata
probes against that same fake server: `GET /api/v1/models`, `GET /api/tags`,
`GET /v1/props`, `GET /props`, `GET /version`, `GET /v1/models` twice,
`GET /models`, and `POST /api/show`. Each probe intentionally received 404;
the endpoint-discovery checks therefore could not reach an Ollama, OpenAI
catalog or other local service. Hermes then made one `POST
/v1/chat/completions` to the same address and received the fixed synthetic
completion. The smoke asserts the exact method/path multiset, identical
loopback Host/port for every request, an empty tool list, one chat completion,
and the exact final text. The strace log showed all AF_INET connects to that
same loopback port; the only other connects were AF_UNIX lookups to the local
nscd socket. No other local service, external IP, real provider or customer
data was used.

Focused checks on Python 3.14.10:

- `.venv/bin/python -m pytest -q tests/unit/agent/test_hermes_process_poc.py` — 14 passed.
- `.venv/bin/ruff check packages/woobe-core/src/modules/agent/infra/execution/hermes_worker_poc tests/unit/agent/test_hermes_process_poc.py scripts/ci/smoke_hermes_worker_poc.py` — passed.
- `.venv/bin/pyright packages/woobe-core/src/modules/agent/infra/execution/hermes_worker_poc scripts/ci/smoke_hermes_worker_poc.py` — 0 errors.
- The real Hermes fake-provider smoke above — passed; output was `Hermes fake-provider single turn passed.`

The tests also run two isolated synthetic scopes with different fake keys,
verify clean child environments and distinct home/cwd paths, and prove that
cancellation and deadline expiry stop the process group without a delayed
local HTTP effect. A separate completed-result case checks that background
children are stopped after the result frame.
