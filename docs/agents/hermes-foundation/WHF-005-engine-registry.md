# WHF-005 Engine Registry Evidence

## Boundary

The app-owned registry contract lives in `packages/woobe-core/src/modules/agent/application/interfaces/engine_registry.py`, alongside the existing provider registry contract. It records the Hermes v1.0.0 candidate at upstream commit `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`; this ticket uses that commit only as immutable engine identity and does not import or execute Hermes modules. The `ExecutionStrategyRegistry` remains the algorithm catalog and retains `standard` as its only default.

Release staging canonicalizes explicit engine pins in `release_lifecycle_use_cases_v2.py`. Existing release snapshots already persist the complete `runtime_config`, so the engine identity and empty config are included in their existing snapshot hash without a database migration. Legacy snapshots without engine fields stay unchanged and resolve to `legacy`.

Registry entries are keyed by the full engine/version/revision/config-schema tuple. A future Hermes release must be registered alongside any revisions still referenced by immutable releases; an unknown or removed pin fails closed instead of resolving to a newer build. The current baseline has no earlier Hermes release to retain.

WHF-005 did not edit `packages/woobe-core/src/modules/agent/application/execution_snapshot.py` or `packages/woobe-core/src/modules/agent/domain/model_spec.py`, which overlap the open WHF-003/#220 work. The current snapshot envelope and ModelSpec already carry the information this registry needs.

## Fail-closed behavior

`ModelRuntimePlanBuilder` checks the selected engine's operation, conversation and text modality requirements in addition to the existing execution strategy compatibility. `prepare_execution()` resolves the exact engine pin and rejects an incompatible ModelSpec before any provider factory call. A compatible explicit Hermes selection still fails closed because the executable Agent Loop adapter belongs to WHF-009.

## Reproducible evidence

The synthetic staging smoke is `tests/unit/agent/test_engine_registry_release_staging.py`. It creates Hermes and legacy Draft Releases, stages both through the real release lifecycle, resolves the frozen pins, checks the Hermes release hash after the Draft changes, and returns only the fixed in-process fake response `fixture answer`. No network or real provider is used. Unknown revision/schema and incompatible modalities fail before the fake provider function; unit tests also assert the real preparation path never constructs its provider factory for invalid pins or model semantics.

Run from the repository root:

```bash
PYTHONPATH=packages/woobe-core/src pytest -q \
  tests/unit/agent/test_engine_registry.py \
  tests/unit/agent/test_engine_registry_release_staging.py
```
