from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from modules.agent.application.interfaces.engine_registry import (
    DEFAULT_ENGINE_ID,
    HERMES_ENGINE_ID,
    HERMES_ENGINE_REVISION,
    EngineRegistryError,
    build_engine_registry,
    canonicalize_engine_runtime_config,
)
from modules.agent.application.interfaces.model_runtime_plan import (
    IncompatibleModelRuntimePlanError,
    ModelRuntimePlanBuilder,
)
from modules.agent.application.interfaces.model_compatibility import (
    CompatibilityMode,
    ExecutionStrategySpec,
)
from modules.agent.domain.model_spec import (
    ModelInteractionSpec,
    ModelModalities,
    ModelOperations,
    ModelSpec,
    ModelTypes,
)
from modules.agent.application.interfaces.execution_strategy import (
    ExecutionStrategyRequest,
)
from modules.agent.infra.execution.capabilities.preparation import (
    EngineRuntimeUnavailableError,
    IncompatibleEngineModelError,
    prepare_execution,
)


def _model(*, input_modalities: frozenset[str] | None = None) -> ModelSpec:
    return ModelSpec(
        provider="fake",
        model_id="fixture-language",
        display_name="Fixture language model",
        model_type=ModelTypes.LANGUAGE,
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        input_modalities=input_modalities or frozenset({ModelModalities.TEXT}),
        output_modalities=frozenset({ModelModalities.TEXT}),
        interaction=ModelInteractionSpec(
            mode="conversation",
            supports_conversation=True,
        ),
    )


def _fixture_execution_spec() -> ExecutionStrategySpec:
    return ExecutionStrategySpec(
        name="fixture_single_turn",
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        requires_conversation=True,
        allowed_input_modalities=frozenset({ModelModalities.TEXT}),
        allowed_output_modalities=frozenset({ModelModalities.TEXT}),
        context_mode=CompatibilityMode.UNSUPPORTED,
        knowledge_mode=CompatibilityMode.UNSUPPORTED,
        tools_mode=CompatibilityMode.UNSUPPORTED,
    )


def _hermes_draft() -> dict:
    return {
        "engine_id": HERMES_ENGINE_ID,
        "engine_version": "1.0.0",
        "engine_revision": HERMES_ENGINE_REVISION,
        "engine_config_schema_version": "1",
        "engine_config": {},
    }


def _snapshot_hash(value: dict) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _execution_request(runtime_config: dict, model_spec: ModelSpec, factory):
    return ExecutionStrategyRequest(
        llm_factory=factory,
        execute_single_tool=lambda *_args: None,  # type: ignore[arg-type]
        clean_json_answer=lambda value: value,
        agent=SimpleNamespace(
            provider="fake",
            model="fixture-language",
            temperature=0.2,
            max_output_tokens=64,
            settings={
                "model_spec": model_spec.as_dict(),
                "runtime_config": runtime_config,
            },
        ),  # type: ignore[arg-type]
        api_key="fixture-only",
        base_url=None,
        response_format={},
        json_enabled=False,
        has_tools=False,
        agent_tools=[],
        tool_name_to_id={},
        messages=[{"role": "user", "content": "fixture"}],
        context_assembler=None,
    )


def test_engine_registry_keeps_legacy_default_and_hermes_opt_in() -> None:
    registry = build_engine_registry()

    assert registry.current_default().engine_id == DEFAULT_ENGINE_ID
    assert registry.resolve_runtime_config({}).engine_id == DEFAULT_ENGINE_ID
    hermes = registry.get(HERMES_ENGINE_ID)
    assert hermes.is_default is False
    assert hermes.revision == HERMES_ENGINE_REVISION
    assert hermes.compatibility.operations == frozenset(
        {ModelOperations.LANGUAGE_GENERATE}
    )
    assert hermes.compatibility.allowed_input_modalities == frozenset(
        {ModelModalities.TEXT}
    )
    assert hermes.compatibility.allowed_output_modalities == frozenset(
        {ModelModalities.TEXT}
    )


def test_engine_registry_resolves_historic_release_by_full_snapshot_pin() -> None:
    registry = build_engine_registry()
    current = registry.get(HERMES_ENGINE_ID)
    historic = replace(
        current,
        version="0.9.0",
        revision="historic-fixture-revision",
    )
    registry.register(historic)

    old_snapshot = {
        "engine_id": HERMES_ENGINE_ID,
        "engine_version": "0.9.0",
        "engine_revision": "historic-fixture-revision",
        "engine_config_schema_version": current.config_schema_version,
        "engine_config": {},
    }
    new_snapshot = _hermes_draft()

    assert registry.resolve_runtime_config(old_snapshot) is historic
    assert registry.resolve_runtime_config(new_snapshot) is current
    with pytest.raises(EngineRegistryError, match="multiple releases"):
        registry.get(HERMES_ENGINE_ID)


def test_unpinned_legacy_keeps_fixed_default_when_older_pin_is_registered() -> None:
    registry = build_engine_registry()
    legacy_default = registry.current_default()
    historic = replace(
        legacy_default,
        version="0.9.0",
        revision="historic-legacy-fixture",
        is_default=False,
    )
    registry.register(historic)

    pinned_historic = {
        "engine_id": DEFAULT_ENGINE_ID,
        "engine_version": "0.9.0",
        "engine_revision": "historic-legacy-fixture",
        "engine_config_schema_version": legacy_default.config_schema_version,
        "engine_config": {},
    }

    assert registry.resolve_runtime_config({}) is legacy_default
    assert registry.resolve_runtime_config(pinned_historic) is historic


def test_old_runtime_config_resolves_legacy_without_backfilling_engine_fields() -> None:
    old_snapshot = {"execution_strategy": "standard", "temperature": 0.1}

    canonical = canonicalize_engine_runtime_config(old_snapshot)

    assert canonical == old_snapshot
    assert not any(key.startswith("engine_") for key in canonical)
    assert (
        build_engine_registry().resolve_runtime_config(canonical).engine_id == "legacy"
    )


def test_hermes_pin_is_frozen_and_resolved_from_snapshot_after_draft_changes() -> None:
    draft = {"runtime_config": _hermes_draft()}
    snapshot = canonicalize_engine_runtime_config(draft["runtime_config"])
    pinned_hash = _snapshot_hash(snapshot)
    draft["runtime_config"]["engine_config"]["draft_only"] = "changed"
    registry = build_engine_registry()

    assert registry.resolve_runtime_config(snapshot).revision == HERMES_ENGINE_REVISION
    assert _snapshot_hash(snapshot) == pinned_hash
    assert "draft_only" not in snapshot["engine_config"]


@pytest.mark.parametrize(
    "change",
    [
        {"engine_revision": "deadbeef"},
        {"engine_config_schema_version": "99"},
        {"engine_config": {"unrecognized": True}},
    ],
)
def test_unknown_hermes_revision_schema_or_config_is_rejected(change: dict) -> None:
    runtime_config = {**_hermes_draft(), **change}

    with pytest.raises(EngineRegistryError):
        canonicalize_engine_runtime_config(runtime_config)


def test_partial_engine_pin_is_rejected_but_explicit_legacy_strategy_stays_legacy() -> (
    None
):
    with pytest.raises(EngineRegistryError):
        canonicalize_engine_runtime_config({"engine_id": HERMES_ENGINE_ID})

    config = {"execution_strategy": "standard"}
    assert canonicalize_engine_runtime_config(config) == config


def test_model_runtime_plan_freezes_engine_identity_and_model_compatibility() -> None:
    registry = build_engine_registry()
    config = canonicalize_engine_runtime_config(_hermes_draft())
    engine = registry.resolve_runtime_config(config)

    plan = ModelRuntimePlanBuilder().build(
        model=_model(),
        execution=_fixture_execution_spec(),
        engine=engine,
        engine_config=config["engine_config"],
        output_strategy="text",
        required_input_modalities=frozenset({ModelModalities.TEXT}),
        required_output_modalities=frozenset({ModelModalities.TEXT}),
    )

    assert plan.engine_id == HERMES_ENGINE_ID
    assert plan.execution_strategy == "fixture_single_turn"
    assert plan.engine_version == "1.0.0"
    assert plan.engine_revision == HERMES_ENGINE_REVISION
    assert plan.engine_config_schema_version == "1"
    assert plan.engine_config == {}


def test_hermes_plan_rejects_context_tools_and_knowledge_marked_unsupported() -> None:
    engine = build_engine_registry().resolve_runtime_config(
        canonicalize_engine_runtime_config(_hermes_draft())
    )

    with pytest.raises(IncompatibleModelRuntimePlanError):
        ModelRuntimePlanBuilder().build(
            model=_model(),
            execution=_fixture_execution_spec(),
            engine=engine,
            context_strategy="configured",
            output_strategy="text",
            required_input_modalities=frozenset({ModelModalities.TEXT}),
            required_output_modalities=frozenset({ModelModalities.TEXT}),
        )


def test_incompatible_engine_modality_fails_before_fake_provider_construction() -> None:
    model_spec = _model(input_modalities=frozenset({ModelModalities.IMAGE}))

    class FakeProviderFactory:
        def __init__(self) -> None:
            self.constructions: list[str] = []

        def create_chat_model(self, **_kwargs) -> str:
            self.constructions.append("constructed")
            return "fixture answer"

    fake_provider = FakeProviderFactory()
    request = _execution_request(
        canonicalize_engine_runtime_config(_hermes_draft()),
        model_spec,
        fake_provider,
    )

    with pytest.raises(IncompatibleEngineModelError):
        prepare_execution(request)

    assert fake_provider.constructions == []


@pytest.mark.parametrize(
    "change",
    [
        {"engine_revision": "unknown"},
        {"engine_config_schema_version": "99"},
    ],
)
def test_unknown_engine_pin_fails_before_fake_provider_construction(
    change: dict,
) -> None:
    class FakeProviderFactory:
        def __init__(self) -> None:
            self.constructions: list[str] = []

        def create_chat_model(self, **_kwargs) -> str:
            self.constructions.append("constructed")
            return "fixture answer"

    config = {**_hermes_draft(), **change}
    fake_provider = FakeProviderFactory()

    with pytest.raises(EngineRegistryError):
        prepare_execution(_execution_request(config, _model(), fake_provider))

    assert fake_provider.constructions == []


def test_compatible_hermes_selection_fails_closed_before_provider_until_adapter_exists() -> (
    None
):
    class FakeProviderFactory:
        def __init__(self) -> None:
            self.constructions: list[str] = []

        def create_chat_model(self, **_kwargs) -> str:
            self.constructions.append("constructed")
            return "fixture answer"

    fake_provider = FakeProviderFactory()

    with pytest.raises(
        EngineRuntimeUnavailableError, match="no executable Woobe adapter"
    ):
        prepare_execution(
            _execution_request(
                canonicalize_engine_runtime_config(_hermes_draft()),
                _model(),
                fake_provider,
            )
        )

    assert fake_provider.constructions == []


def test_legacy_and_hermes_staging_smoke_uses_only_fixed_fake_response() -> None:
    registry = build_engine_registry()
    legacy = canonicalize_engine_runtime_config({"execution_strategy": "standard"})
    hermes = canonicalize_engine_runtime_config(_hermes_draft())
    calls: list[str] = []

    def fake_provider_factory() -> str:
        calls.append("invoked")
        return "fixture answer"

    legacy_engine = registry.resolve_runtime_config(legacy)
    hermes_engine = registry.resolve_runtime_config(hermes)
    assert legacy_engine.engine_id == "legacy"
    assert hermes_engine.revision == HERMES_ENGINE_REVISION

    plan = ModelRuntimePlanBuilder().build(
        model=_model(),
        execution=_fixture_execution_spec(),
        engine=hermes_engine,
        output_strategy="text",
        required_input_modalities=frozenset({ModelModalities.TEXT}),
        required_output_modalities=frozenset({ModelModalities.TEXT}),
    )
    assert plan.engine_id == HERMES_ENGINE_ID
    assert plan.execution_strategy == "fixture_single_turn"
    assert fake_provider_factory() == "fixture answer"
    assert calls == ["invoked"]
