from __future__ import annotations

from copy import deepcopy
from typing import cast
from uuid import uuid4

import pytest

from modules.agent.application.interfaces.engine_registry import (
    HERMES_ENGINE_ID,
    HERMES_ENGINE_REVISION,
    EngineRegistryError,
    build_engine_registry,
    canonicalize_engine_runtime_config,
)
from modules.agent.application.interfaces.execution_strategy import (
    STANDARD_EXECUTION_COMPATIBILITY,
)
from modules.agent.application.interfaces.model_compatibility import (
    CompatibilityMode,
    ExecutionStrategySpec,
)
from modules.agent.application.interfaces.model_runtime_plan import (
    IncompatibleModelRuntimePlanError,
)
from modules.agent.application.interfaces.repositories import AgentReleaseRepository
from modules.agent.application.interfaces.model_runtime_plan import (
    ModelRuntimePlanBuilder,
)
from modules.agent.application.use_cases.auto_compatible_release_lifecycle import (
    AutoCompatibleReleaseLifecycleUseCase,
)
from modules.agent.domain.entities import AgentRelease
from modules.agent.domain.enums import ReleaseStatus
from modules.agent.domain.model_spec import (
    ModelInteractionSpec,
    ModelModalities,
    ModelOperations,
    ModelSpec,
    ModelTypes,
)
from modules.agent.domain.release_snapshot import release_snapshot_hash


class _ReleaseRepository:
    def __init__(self, item: AgentRelease) -> None:
        self.items = {item.id: item}

    async def get_by_id(self, item_id):
        return self.items.get(item_id)

    async def get_active_production(self, agent_id):
        return next(
            (
                item
                for item in self.items.values()
                if item.agent_id == agent_id and item.status == ReleaseStatus.production
            ),
            None,
        )

    async def save(self, item):
        self.items[item.id] = item
        return item

    async def list_by_status(self, agent_id, status):
        return [
            item
            for item in self.items.values()
            if item.agent_id == agent_id and item.status == status
        ]

    async def list_by_agent(self, agent_id):
        return [item for item in self.items.values() if item.agent_id == agent_id]


def _model(
    input_modalities: frozenset[str] = frozenset({ModelModalities.TEXT}),
) -> ModelSpec:
    return ModelSpec(
        provider="fake",
        model_id="fixture-language",
        display_name="Fixture language model",
        model_type=ModelTypes.LANGUAGE,
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        input_modalities=input_modalities,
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


def _release(runtime_config: dict) -> AgentRelease:
    return AgentRelease(
        project_id=uuid4(),
        agent_id=uuid4(),
        version="draft",
        status=ReleaseStatus.draft,
        provider="fake",
        model="fixture-language",
        session_mode="stateless",
        runtime_config=runtime_config,
    )


def _fake_staging_call(
    *, runtime_config: dict, model: ModelSpec, calls: list[str]
) -> str:
    """Fake, in-process staging probe: resolve and validate before the fake provider."""

    engine = build_engine_registry().resolve_runtime_config(runtime_config)
    plan = ModelRuntimePlanBuilder().build(
        model=model,
        execution=(
            STANDARD_EXECUTION_COMPATIBILITY
            if engine.engine_id == "legacy"
            else _fixture_execution_spec()
        ),
        engine=engine,
        engine_config=runtime_config.get("engine_config", {}),
        output_strategy="text",
        context_strategy=("configured" if engine.engine_id == "legacy" else None),
        required_input_modalities=frozenset({ModelModalities.TEXT}),
        required_output_modalities=frozenset({ModelModalities.TEXT}),
    )
    assert plan.engine_id == engine.engine_id
    assert plan.execution_strategy == (
        "standard" if engine.engine_id == "legacy" else "fixture_single_turn"
    )
    calls.append("fake-provider")
    return "fixture answer"


@pytest.mark.asyncio
async def test_legacy_and_pinned_hermes_drafts_stage_with_frozen_hash_and_fake_answer() -> (
    None
):
    hermes_draft_config = {
        "engine_id": HERMES_ENGINE_ID,
        "engine_version": "1.0.0",
        "engine_revision": HERMES_ENGINE_REVISION,
        "engine_config_schema_version": "1",
        "engine_config": {},
    }
    snapshots: list[AgentRelease] = []
    drafts: list[AgentRelease] = []
    for draft_config in (
        deepcopy(hermes_draft_config),
        {"execution_strategy": "standard"},
    ):
        draft = _release(draft_config)
        drafts.append(draft)
        repo = _ReleaseRepository(draft)
        staging = await AutoCompatibleReleaseLifecycleUseCase(
            cast(AgentReleaseRepository, repo)
        ).execute(
            draft.agent_id,
            draft.id,
            target_status="staging",
        )
        snapshots.append(staging)

    hermes_snapshot, legacy_snapshot = snapshots
    hermes_hash = release_snapshot_hash(hermes_snapshot)
    assert isinstance(drafts[0].runtime_config, dict)
    drafts[0].runtime_config["engine_config"]["draft_change"] = "not in snapshot"
    assert isinstance(hermes_snapshot.runtime_config, dict)
    assert isinstance(legacy_snapshot.runtime_config, dict)
    assert release_snapshot_hash(hermes_snapshot) == hermes_hash
    assert "draft_change" not in hermes_snapshot.runtime_config["engine_config"]
    assert (
        build_engine_registry()
        .resolve_runtime_config(hermes_snapshot.runtime_config)
        .revision
        == HERMES_ENGINE_REVISION
    )
    assert "engine_id" not in legacy_snapshot.runtime_config
    assert (
        build_engine_registry()
        .resolve_runtime_config(legacy_snapshot.runtime_config)
        .engine_id
        == "legacy"
    )

    calls: list[str] = []
    assert (
        _fake_staging_call(
            runtime_config=hermes_snapshot.runtime_config,
            model=_model(),
            calls=calls,
        )
        == "fixture answer"
    )
    assert (
        _fake_staging_call(
            runtime_config=legacy_snapshot.runtime_config,
            model=_model(),
            calls=calls,
        )
        == "fixture answer"
    )
    assert calls == ["fake-provider", "fake-provider"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("runtime_change", "model", "error_type"),
    [
        ({"engine_revision": "unrecognized"}, _model(), EngineRegistryError),
        ({"engine_config_schema_version": "99"}, _model(), EngineRegistryError),
        (
            {},
            _model(frozenset({ModelModalities.IMAGE})),
            IncompatibleModelRuntimePlanError,
        ),
    ],
)
async def test_staging_rejects_unknown_pin_or_modality_before_fake_provider(
    runtime_change: dict,
    model: ModelSpec,
    error_type: type[Exception],
) -> None:
    config = canonicalize_engine_runtime_config(
        {
            "engine_id": HERMES_ENGINE_ID,
            "engine_version": "1.0.0",
            "engine_revision": HERMES_ENGINE_REVISION,
            "engine_config_schema_version": "1",
            "engine_config": {},
        }
    )
    config.update(runtime_change)
    calls: list[str] = []

    with pytest.raises(error_type):
        _fake_staging_call(runtime_config=config, model=model, calls=calls)

    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"engine_revision": "unrecognized"},
        {"engine_config_schema_version": "99"},
    ],
)
async def test_release_staging_rejects_unknown_pin_before_fake_provider(
    change: dict,
) -> None:
    runtime_config = {
        "engine_id": HERMES_ENGINE_ID,
        "engine_version": "1.0.0",
        "engine_revision": HERMES_ENGINE_REVISION,
        "engine_config_schema_version": "1",
        "engine_config": {},
    }
    runtime_config.update(change)
    draft = _release(runtime_config)
    calls: list[str] = []
    repo = _ReleaseRepository(draft)

    async def stage_then_call_fake() -> str:
        staging = await AutoCompatibleReleaseLifecycleUseCase(
            cast(AgentReleaseRepository, repo)
        ).execute(
            draft.agent_id,
            draft.id,
            target_status="staging",
        )
        assert isinstance(staging.runtime_config, dict)
        return _fake_staging_call(
            runtime_config=staging.runtime_config,
            model=_model(),
            calls=calls,
        )

    with pytest.raises(EngineRegistryError):
        await stage_then_call_fake()

    assert calls == []
