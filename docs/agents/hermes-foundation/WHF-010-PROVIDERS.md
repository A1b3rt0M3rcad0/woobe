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

The pin also contains two retry paths without supported configuration switches:
the pre-delta 5xx non-streaming probe in
`agent/chat_completion_helpers.py::_StreamingCall._unmask_server_error_with_nonstreaming`
and the primary transport rebuild in `agent/turn_api_error.py::_rebuild_primary_once`.
The isolated worker applies patch `whf-010-hermes-v1-single-provider-request`
in memory, only for Hermes commit `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`
and only after both target files and methods match registered SHA-256 digests.
The patch returns `False` from those two reissue decisions, propagating the
original typed error to Woobe's bounded retry/fallback policy. A pin or source
change fails closed. The verified upstream file and method hashes are:

| Target | File SHA-256 | Method source SHA-256 |
| --- | --- | --- |
| `agent/chat_completion_helpers.py` / `_unmask_server_error_with_nonstreaming` | `e86cb4b8471a4201c4f3426692226024b4b164844726db21def10a62f1b2c9a3` | `b5fea5e7cbbcbd6f0f738f6484497d6a9424f46c6f42cc3880ef5f8e8edfc4a2` |
| `agent/turn_api_error.py` / `_rebuild_primary_once` | `29e06b0cea4fcd10bafbe11de6315e8879a7a27a002c807c28c689a6bb409463` | `22defefc0d7da0e90a68ef7067902b5acbfb10a3ecfa70ea117f203b268f6cdd` |

Woobe's version gate and replacements are isolated in
`hermes_worker_poc/pinned_hermes_patch.py` (SHA-256
`1d5509ffff902b6b99c6bfe7c6b3cc1496ec03f9bdaa770afaa1174db5314d2b`).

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
sent no `stream_options`. Separate real workers observed exactly one completion
POST for a pre-delta HTTP 500 and exactly one for a dropped connection, each
returning `provider_retryable_error`. The A/B path observed two primary 429
completion requests (one in each Woobe retry worker) and one approved fallback
completion request; a separate connection-drop A/B path observed the same
2+1 Woobe-owned attempt pattern. Each sequence returned the fallback response
and metered call indexes 1/2/3. All fake-provider HTTP traffic stayed on the
declared loopback endpoints; output omits authorization values and hashes.

The integration is still opt-in and limited to Hermes' OpenAI-compatible,
single-turn path. The stock Woobe runtime does not bundle the pinned Hermes
environment, and the smoke does not contact any real provider or deploy a
runtime.
