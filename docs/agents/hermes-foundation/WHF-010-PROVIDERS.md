# WHF-010 — Hermes provider, credential, and fallback bridge

This ticket routes one Hermes turn through Woobe's existing Agent execution
boundary while preserving Woobe's provider identity, credential authority,
ModelSpec snapshot, attempt metering, and explicit fallback policy. It keeps
the Standard catalog, provider routing, and default unchanged, while adding
authority checks to the shared Standard fallback preparation path. Hermes does
not become the default.

## Verified Hermes surface

The supported source is `NousResearch/hermes-agent` v1.0.0 at commit
`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`. The isolated worker calls the
public `run_agent.AIAgent` constructor and
`AIAgent.run_conversation(user_message, conversation_history=...)`. It uses
`max_tokens` and `request_overrides={"temperature": ...}`. No private gateway,
provider registry, database, or RPC module is imported by Woobe's adapter.

The frozen Woobe provider set for this adapter is `openai` and
`openai_compatible`; the legacy Woobe `custom` identity is accepted only where
the existing canonical provider mapping resolves it to `openai_compatible`.
Hermes receives the OpenAI wire transport name and an explicit loopback
`base_url`; ModelSpec, usage records, and fallback decisions retain Woobe's
provider identity. Other provider families and unsupported model operations
fail before worker launch.

## Credentials and snapshots

Woobe resolves every primary and fallback credential reference. Before use it
checks Project ownership, active status, provider identity, and the explicit
credential ID. A frozen primary or fallback ModelSpec must match the Agent's
provider/model binding; a recorded ModelSpec hash must match the spec itself.
No current catalog lookup or environment credential is used to replace a
snapshot binding. A missing or mismatched prepared fallback fails before its
model factory is called.

Plain API keys are passed to the child only through its private environment;
the JSONL frame, Hermes profile, diagnostics, and metering omit them. Callback
backed `BoundConfigurationCredential` values remain supported by Woobe's
existing Standard transport. Hermes fails closed for such a credential because
the callback must stay in the Woobe process and cannot cross worker IPC.

## Retry, fallback, and metering

The immutable Hermes profile sets `agent.api_max_retries: 1` and
`agent.auto_recovery_cycles: 0`; the child environment also sets the supported
`HERMES_STREAM_RETRIES=0`. The profile's documented `model_overrides` disables
`stream_options` for the exact `openai` model while leaving streaming enabled,
so a rejection cannot trigger Hermes' compatibility reissue. The OpenAI SDK
client is pinned with `max_retries=0`.

The pinned code also has inference retries in its stream error handler, turns a
failed partial stream into a continuation stub, and runs pre-classification,
classified-error, overflow, generic retry, and Hermes fallback recovery. Those
paths can send a second request even with the public retry settings above.

The isolated worker applies patch `whf-010-hermes-v1-single-provider-request`
in memory, only for Hermes commit `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`
and only after the source revision, every target file, every target method, and
the imported `conversation_loop.handle_api_error` binding match registered
SHA-256 values. The stream handler saves the original error and stops; a
partial-stream failure propagates the original error instead of becoming a
continuation. The error wrapper classifies once, preserves fallback-trigger
recording and the request-error hook, respects shutdown/cancel handling, and
uses Hermes' terminal retryable/non-retryable result helpers. It skips all
inference recovery, overflow recovery, retry, and Hermes fallback so Woobe can
decide whether to start another worker. A pin, source, or handler-binding change
fails closed. The verified upstream hashes are:

| Target | File SHA-256 | Method source SHA-256 |
| --- | --- | --- |
| `agent/chat_completion_helpers.py` / `_StreamingCall._handle_stream_error` | `e86cb4b8471a4201c4f3426692226024b4b164844726db21def10a62f1b2c9a3` | `74a0bf7261b10d5524706945b425d854205be2bd6dbab21ee3fb95c9e5de9d83` |
| `agent/chat_completion_helpers.py` / `_StreamingCall._partial_stream_stub` | `e86cb4b8471a4201c4f3426692226024b4b164844726db21def10a62f1b2c9a3` | `a07b32f46be7d9e1c5b4f6b37a93ec49e7f96e01c484f42e0efeec2696815211` |
| `agent/turn_api_error.py` / `handle_api_error` | `29e06b0cea4fcd10bafbe11de6315e8879a7a27a002c807c28c689a6bb409463` | `96b5d1fb0493c432a9d1ee401e9c246e45848dfd414a7fee705c0e57a760334e` |
| `agent/conversation_loop.py` / imported `handle_api_error` binding | `169dac4f33497d43495189c92f386d137a16eac9392457f3a9fd7fb2d7a87dca` | `96b5d1fb0493c432a9d1ee401e9c246e45848dfd414a7fee705c0e57a760334e` |

Woobe's version gate and replacements are isolated in
`hermes_worker_poc/pinned_hermes_patch.py` (SHA-256
`5e96fde724070731b5d5bd962d664f54b339b2d28432c79c95418f108b3af9bc`).

These controls make one **chat-completion inference request** per isolated
worker. Hermes' endpoint metadata probes remain and are separately recorded by
the loopback smoke. Woobe owns a maximum of two primary worker attempts,
followed by one fallback attempt only when the Agent snapshot
explicitly contains fallback provider, model, and credential bindings. The
fallback uses the same Project/status/provider checks and its frozen
ModelSpec. A callback or implicit fallback is never inferred from environment
state.

Retryable results are selected only from HTTP 429/5xx status, typed OpenAI SDK
connection/timeout errors, typed `httpx` transport errors, or the pinned
Hermes `failure_reason` plus `failure_retryable=true` allowlist
(`rate_limit`, `upstream_rate_limit`, `overloaded`, `server_error`, `timeout`).
Exception text is not inspected or returned. Every worker attempt has a unique
usage record with `call_index`, Woobe provider/model, `model_spec_hash`, and
engine ID/version/revision/config-schema version. The bridge does not expose
provider token usage, so tokens and cost stay explicitly unknown.

Attempt deltas are sent through Woobe's stream as Hermes emits them, preserving
the existing live-stream and cancellation behavior. If an attempt publishes a
delta and later fails, the adapter stops without retry or fallback; this avoids
repeating already-visible content. Retry and fallback continue only when the
provider fails before publishing a delta. Retried provider requests can incur
repeated provider cost; they are bounded and individually metered.

## Evidence

Focused coverage exercises provider A then B using fake runners, credential
revocation and Project/provider denial, strict snapshot/hash checks, bounded
retry, per-attempt usage, no key/callback serialization, and the pinned
OpenAI/httpx/Hermes retry classification. It also proves that an attempt which
emits a delta is not repeated, while preserving live streaming and cancellation.
Standard regression coverage checks the legacy strategy/catalog/default and the
prepared fallback authority binding.

Run the real pinned worker and provider/fallback smoke using only the two
temporary loopback fake servers:

```sh
PYTHONPATH=packages/woobe-core/src:packages/woobe-api/src \
  /workspace/woobe-whf-230/.venv/bin/python \
  scripts/ci/smoke_hermes_worker_poc.py \
  --hermes-source /tmp/hermes-upstream \
  --hermes-python /tmp/hermes-whf230-venv/bin/python
```

The smoke completed two fixed-response profile turns against a fake endpoint
that rejects `stream_options` if present; both turns streamed successfully and
sent no `stream_options`. Separate pinned workers each made exactly one chat
completion POST for billing 402 (`provider_error`), context overflow 400
(`provider_error`), rate limit 429 (`provider_retryable_error`), pre-delta HTTP
500 (`provider_retryable_error`), read timeout (`provider_retryable_error`),
connection drop (`provider_retryable_error`), and a stream failure after one
visible delta (`provider_retryable_error`). The partial-stream case delivered
its delta once, then terminated without continuation. A/B tests observed two
primary 429 completion requests (one in each Woobe retry worker) and one
approved fallback completion request; a separate connection-drop A/B path
observed the same 2+1 Woobe-owned attempt pattern. Each sequence returned the
fallback response and metered call indexes 1/2/3. All fake-provider HTTP traffic
stayed on declared loopback endpoints; output omits authorization values and
hashes.

The smoke timeout case sets Hermes' documented API and stream read timeouts to
0.25 seconds through a test-only runner subclass; production child environment
allowlists remain unchanged.

The integration is still opt-in and limited to Hermes' OpenAI-compatible,
single-turn path. The stock Woobe runtime does not bundle the pinned Hermes
environment, and the smoke does not contact any real provider or deploy a
runtime.
