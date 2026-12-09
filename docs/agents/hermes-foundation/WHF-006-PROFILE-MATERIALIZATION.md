# WHF-006 — Hermes profile materialization

## Scope and upstream boundary

This implementation is an internal adapter in `modules.agent.infra.execution.hermes_worker_poc`; it does not add a public Woobe `Profile` entity. It consumes a frozen Agent/Release snapshot mapping, reuses `canonicalize_behavior_spec` and `assemble_canonical_system_instructions`, and writes Hermes-native `config.yaml` and `SOUL.md` assets. If `behavior_spec` is absent, the existing legacy `system_prompt` is retained. No Release snapshot/hash contract is changed.

The worker targets the `HERMES_ENGINE_REVISION` registered by the Agent engine registry (`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`). `source_pin.py` binds that commit to a fixed SHA-256 fingerprint of its runtime Python sources and pinned dependency manifests (`flake.lock`, `pyproject.toml`, `uv.lock`, and `pm/lock.json`). The runner recalculates and compares this fingerprint before each profiled worker spawn; it does not rely on Git at runtime. The smoke separately checks the clean Git checkout and reports the verified source fingerprint.

The worker uses upstream `run_agent.AIAgent` directly and passes the materialized SOUL through the supported `ephemeral_system_prompt` parameter. Safe worker mode continues to disable ambient context files, SOUL auto-loading, memory, tools, and other background features. The bridge does not start Hermes CLI or gateway services.

## Materialization contract

- Canonical JSON bytes make the profile identity and asset digest deterministic. Manifest provenance includes schema version, engine revision and registered source fingerprint, environment, provider/model/endpoint, hashed Project/Agent/Release references, a hashed credential-handle reference, and config/SOUL digests.
- `assets/<digest>` stores immutable native config, SOUL, and manifest with read-only file/directory modes. Each `scopes/<digest>` home has private config/SOUL copies plus a distinct `.local/state`; scope identity includes project, agent, release, session, environment, and asset digest. User-controlled IDs are SHA-256 path components, never raw path fragments.
- Materialization stages complete directories and atomically renames them while holding a process-shared `flock`. Verification rejects symlinked managed roots/files, changed digests, unexpected immutable files, and relaxed permissions. Cleanup removes only the validated scope directory; immutable assets are retained.
- The child receives `HERMES_HOME` and `XDG_STATE_HOME` from the selected scope, while `HOME`, config/cache directories, and temporary work are fresh for each worker. The runner constructs an allowlisted environment and never mutates the parent process environment.
- Credentials are not stored in the snapshot, manifest, YAML, SOUL, or protocol frame. The materializer accepts an opaque handle and records only its hash; Woobe-side resolution remains an explicit caller responsibility. The current POC receives the resolved provider key separately in the child environment and permits only a loopback OpenAI-compatible endpoint.

Hermes config is materialized and verified as a native asset, but this POC does not invoke Hermes' global config loader: provider/model/endpoint are passed explicitly in the worker envelope and checked against the materialized profile, while SOUL is passed using the supported public constructor argument. This keeps profile choice and authorization under the Woobe caller while leaving a materializer port for the next runtime integration ticket.

## Reproduction

Focused profile and worker tests:

```sh
TMPDIR=/dev/shm/whf227-pytest PYTHONDONTWRITEBYTECODE=1 \
  /workspace/woobe/.venv/bin/pytest -p no:cacheprovider -q \
  tests/unit/agent/test_hermes_profile_materializer.py \
  tests/unit/agent/test_hermes_process_poc.py
```

Worker lifecycle smoke uses a local fake OpenAI-compatible HTTP server, two fresh Hermes worker processes, and synthetic Release/Draft snapshots. It materializes a Release v1 and Draft v1, updates only the Draft to v2, then asserts the frozen Release digest/SOUL remain unchanged, the old Draft marker is absent, and each restarted worker sends the correct marker to the fake provider. `strace` confirmed all AF_INET connections were to the ephemeral `127.0.0.1` fake-provider address; no real provider or credentials are used.

The smoke script is `scripts/ci/smoke_hermes_worker_poc.py`; use Hermes source at the pin above and the separate compatible Hermes Python environment. Profile directories are temporary and removed at the end of the smoke.

## Limits and follow-up

This POC supports only the pinned Hermes revision, OpenAI-compatible providers, and loopback endpoints. The materializer is an internal infra adapter, not the final public runtime port; the caller must supply a trusted frozen snapshot, resolve credential handles server-side, and choose the authorized scope/environment. It does not enable persistent Hermes state features or change deployed runtime selection. Independent review, independent QA, CI, and post-merge validation remain outstanding.
