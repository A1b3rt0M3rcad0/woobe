from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from modules.agent.application.interfaces.engine_registry import (
    HERMES_ENGINE_ID,
    HERMES_ENGINE_REVISION,
    build_engine_registry,
    canonicalize_engine_runtime_config,
)
from modules.agent.application.interfaces.execution import (
    InstrumentedExecution,
    InstrumentedExecutionError,
)
from modules.agent.application.interfaces.execution_context import (
    RequestExecutionContext,
    current_execution,
)
from modules.agent.application.interfaces.model_compatibility import (
    CompatibilityMode,
    ExecutionStrategySpec,
)
from modules.agent.application.interfaces.model_runtime_plan import ModelRuntimePlanBuilder
from modules.agent.domain.model_spec import (
    ModelInteractionSpec,
    ModelModalities,
    ModelOperations,
    ModelSpec,
    ModelTypes,
    model_spec_hash,
)
from modules.agent.application.interfaces.provider_runtime_binding import (
    ResolvedProviderBinding,
)
from modules.agent.infra.execution.hermes_worker_poc.protocol import (
    HermesExecutionEnvelope,
    HermesExecutionEvent,
    HermesExecutionResult,
)
from modules.agent.infra.execution.runtime_streaming import (
    RuntimeStreamChannel,
    current_runtime_stream,
)
from modules.agent.infra.execution.strategies.resolver import (
    EngineAwareExecutionAdapter,
    build_execution_strategy_resolver,
)
from modules.agent.infra.execution.hermes_agent_loop_adapter import (
    HermesAgentLoopUnsupportedError,
    HermesAgentLoopAdapter,
)
from modules.agent.infra.execution.capabilities.preparation import (
    EngineRuntimeUnavailableError,
)
from modules.agent.infra.execution.hermes_worker_poc.protocol import HermesProtocolError


def _model() -> ModelSpec:
    return ModelSpec(
        provider="openai",
        model_id="fixture-language",
        display_name="Fixture language model",
        model_type=ModelTypes.LANGUAGE,
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        input_modalities=frozenset({ModelModalities.TEXT}),
        output_modalities=frozenset({ModelModalities.TEXT}),
        interaction=ModelInteractionSpec(
            mode="conversation",
            supports_conversation=True,
        ),
    )


def _fixture_execution_spec() -> ExecutionStrategySpec:
    return ExecutionStrategySpec(
        name="fixture_minimal_loop_binding",
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        requires_conversation=True,
        allowed_input_modalities=frozenset({ModelModalities.TEXT}),
        allowed_output_modalities=frozenset({ModelModalities.TEXT}),
        context_mode=CompatibilityMode.UNSUPPORTED,
        knowledge_mode=CompatibilityMode.UNSUPPORTED,
        tools_mode=CompatibilityMode.UNSUPPORTED,
    )


def _runtime_config() -> dict:
    return canonicalize_engine_runtime_config(
        {
            "engine_id": HERMES_ENGINE_ID,
            "engine_version": "1.0.0",
            "engine_revision": HERMES_ENGINE_REVISION,
            "engine_config_schema_version": "1",
            "engine_config": {},
        }
    )


def _request(*, runtime_config: dict | None = None, messages=None, **overrides):
    agent = SimpleNamespace(
        id=uuid4(),
        project_id=uuid4(),
        provider_credential_id=uuid4(),
        provider="openai",
        model="fixture-language",
        temperature=0.2,
        system_prompt="Be concise.",
        behavior_spec=None,
        name="Fixture Agent",
        description="Test only",
        settings={
            "model_spec": _model().as_dict(),
            "runtime_config": runtime_config or _runtime_config(),
        },
    )
    values = dict(
        llm_factory=object(),
        execute_single_tool=lambda *_args: None,
        clean_json_answer=lambda value: value,
        agent=agent,
        api_key="fixture-only-secret",
        base_url="http://127.0.0.1:43121/v1",
        response_format={},
        json_enabled=False,
        has_tools=False,
        agent_tools=[],
        tool_name_to_id={},
        messages=messages
        or [
            SystemMessage(content="Be concise."),
            HumanMessage(content="first question"),
            AIMessage(content="first answer"),
            HumanMessage(content="fixture prompt"),
        ],
        context_assembler=None,
        knowledge_retrieve=None,
        knowledge_strategy=None,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


@dataclass
class _FakeRunner:
    result: HermesExecutionResult
    events: tuple[HermesExecutionEvent, ...] = ()
    envelope: object | None = None
    api_key: str | None = None
    profile: object | None = None

    async def execute(self, envelope, *, provider_api_key, on_event=None, profile=None):
        self.envelope = envelope
        self.api_key = provider_api_key
        self.profile = profile
        for event in self.events:
            if on_event is not None:
                await on_event(event)
        return self.result


@dataclass
class _SequencedRunner:
    outcomes: list[tuple[str, str | None, str]]
    calls: list[tuple[HermesExecutionEnvelope, str]] | None = None

    async def execute(self, envelope, *, provider_api_key, on_event=None, profile=None):
        if self.calls is None:
            self.calls = []
        self.calls.append((envelope, provider_api_key))
        status, error_code, output = self.outcomes.pop(0)
        if output and on_event is not None:
            await on_event(
                HermesExecutionEvent(
                    request_id=envelope.request_id,
                    event_id=f"{envelope.request_id}:delta:2",
                    source_sequence=2,
                    name="assistant.delta",
                    data={"text": output},
                )
            )
        return HermesExecutionResult(
            request_id=envelope.request_id,
            scope_id=envelope.scope_id,
            status=status,
            output=output,
            error_code=error_code,
        )


def _patch_fake_profile_materializer(monkeypatch):
    from modules.agent.infra.execution import hermes_agent_loop_adapter as adapter_module

    class _Profile:
        engine_revision = HERMES_ENGINE_REVISION

        def __init__(self, provider, model, base_url):
            self.provider = provider
            self.model = model
            self.base_url = base_url

        def verify(self):
            return True

    class _Materializer:
        def __init__(self, _root):
            pass

        def materialize(self, snapshot, **_kwargs):
            return _Profile(
                snapshot["provider"],
                snapshot["model"],
                snapshot["base_url"],
            )

    monkeypatch.setattr(adapter_module, "HermesProfileMaterializer", _Materializer)


@pytest.mark.asyncio
async def test_agent_loop_adapter_maps_history_stream_and_result(monkeypatch, tmp_path) -> None:
    from modules.agent.infra.execution import hermes_agent_loop_adapter as adapter_module

    class _FakeMaterializedProfile:
        provider = "openai"
        model = "fixture-language"
        base_url = "http://127.0.0.1:43121/v1"
        engine_revision = HERMES_ENGINE_REVISION

        def verify(self) -> bool:
            return True

    class _FakeMaterializer:
        def __init__(self, _root):
            pass

        def materialize(self, snapshot, **kwargs):
            assert snapshot["system_prompt"] == "Be concise."
            assert kwargs["environment"] == "staging"
            return _FakeMaterializedProfile()

    monkeypatch.setattr(adapter_module, "HermesProfileMaterializer", _FakeMaterializer)
    run_id = uuid4()
    session_id = uuid4()
    request_id = str(run_id)
    scope_id = str(session_id)
    runner = _FakeRunner(
        result=HermesExecutionResult(
            request_id=request_id,
            scope_id=scope_id,
            status="completed",
            output="fixture answer",
            error_code=None,
        ),
        events=(
            HermesExecutionEvent(
                request_id=request_id,
                event_id=f"{request_id}:delta:2",
                source_sequence=2,
                name="assistant.delta",
                data={"text": "fixture "},
            ),
        ),
    )
    stream = RuntimeStreamChannel()
    stream_token = current_runtime_stream.set(stream)
    execution_context = RequestExecutionContext(
        started_at=0.0,
        request_received_at="2026-12-09T00:00:00+00:00",
        execution_started_at="2026-12-09T00:00:00+00:00",
        run_id=run_id,
        session_id=session_id,
        trace_id=uuid4(),
        agent_release_id=uuid4(),
    )
    request = _request()
    request.agent.temperature = 0.75
    request.agent.max_output_tokens = 512
    context_token = current_execution.set(execution_context)
    try:
        adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)
        execution = await adapter.execute(request)
    finally:
        current_execution.reset(context_token)
        current_runtime_stream.reset(stream_token)

    assert isinstance(execution, InstrumentedExecution)
    assert execution.result.content == "fixture answer"
    assert execution.llm_calls[0]["usage_complete"] is False
    assert execution.llm_calls[0]["input_tokens"] is None
    assert execution.llm_calls[0]["cost_status"] == "unknown_tokens"
    assert runner.api_key == "fixture-only-secret"
    assert runner.envelope.prompt == "fixture prompt"
    assert runner.envelope.temperature == 0.75
    assert runner.envelope.max_output_tokens == 512
    assert tuple(
        message.to_mapping() for message in runner.envelope.conversation_history
    ) == (
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
    )
    assert runner.envelope.request_id == request_id
    assert runner.envelope.scope_id == scope_id
    assert stream.public_output == "fixture "
    assert stream.terminal_emitted is False
    token_event = stream.queue.get_nowait()
    assert token_event.event_type == "token"
    assert token_event.payload["visibility"] == "assistant"
    assert token_event.payload["channel"] == "final"
    assert token_event.payload["phase"] == "response_generation"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_agent_loop_adapter_fails_closed_for_tools_json_and_unsupported_history(
    monkeypatch, tmp_path
) -> None:
    from modules.agent.infra.execution import hermes_agent_loop_adapter as adapter_module

    class _FakeMaterializer:
        def __init__(self, _root):
            pass

        def materialize(self, _snapshot, **_kwargs):
            return object()

    monkeypatch.setattr(adapter_module, "HermesProfileMaterializer", _FakeMaterializer)
    request_id = str(uuid4())
    scope_id = str(uuid4())
    runner = _FakeRunner(
        result=HermesExecutionResult(
            request_id=request_id,
            scope_id=scope_id,
            status="completed",
            output="unused",
            error_code=None,
        )
    )
    context = RequestExecutionContext(
        started_at=0.0,
        request_received_at="2026-12-09T00:00:00+00:00",
        execution_started_at="2026-12-09T00:00:00+00:00",
        run_id=uuid4(),
        session_id=uuid4(),
        trace_id=uuid4(),
        agent_release_id=uuid4(),
    )
    token = current_execution.set(context)
    try:
        adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)
        with pytest.raises(HermesAgentLoopUnsupportedError):
            await adapter.execute(_request(has_tools=True))
        with pytest.raises(HermesAgentLoopUnsupportedError):
            await adapter.execute(_request(json_enabled=True))
        with pytest.raises(HermesProtocolError):
            await adapter.execute(
                _request(messages=[HumanMessage(content="first"), SystemMessage(content="protected")])
            )
        with pytest.raises(HermesProtocolError, match="current user message to be last"):
            await adapter.execute(
                _request(
                    messages=[
                        SystemMessage(content="Be concise."),
                        HumanMessage(content="first"),
                        AIMessage(content="not a current request"),
                    ]
                )
            )
    finally:
        current_execution.reset(token)

    assert runner.envelope is None


@pytest.mark.asyncio
async def test_enabled_runtime_skill_fails_before_runner_without_execution_context(
    tmp_path,
) -> None:
    request = _request()
    request.agent.settings["runtime_config"]["skills"] = {
        "bindings": [
            {
                "skill_id": str(uuid4()),
                "skill_version_id": str(uuid4()),
                "enabled": True,
            }
        ]
    }
    request_id = str(uuid4())
    scope_id = str(uuid4())
    runner = _FakeRunner(
        result=HermesExecutionResult(
            request_id=request_id,
            scope_id=scope_id,
            status="completed",
            output="must-not-run",
            error_code=None,
        )
    )
    context_token = current_execution.set(None)
    try:
        adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)
        with pytest.raises(HermesAgentLoopUnsupportedError, match="enabled Skills"):
            await adapter.execute(request)
    finally:
        current_execution.reset(context_token)

    assert runner.envelope is None


def test_minimal_execution_strategy_binding_keeps_engine_identity_separate() -> None:
    engine = build_engine_registry().resolve_runtime_config(_runtime_config())
    plan = ModelRuntimePlanBuilder().build(
        model=_model(),
        execution=_fixture_execution_spec(),
        engine=engine,
        output_strategy="text",
        required_input_modalities=frozenset({ModelModalities.TEXT}),
        required_output_modalities=frozenset({ModelModalities.TEXT}),
    )

    assert plan.execution_strategy == "fixture_minimal_loop_binding"
    assert plan.engine_id == HERMES_ENGINE_ID
    assert plan.execution_strategy != plan.engine_id


@pytest.mark.parametrize(
    ("agent_provider", "spec_provider", "agent_model", "spec_model"),
    [
        ("openai", "openrouter", "fixture-language", "fixture-language"),
        ("openai", "openai", "other-model", "fixture-language"),
    ],
)
def test_frozen_model_identity_must_match_provider_binding_before_worker(
    agent_provider, spec_provider, agent_model, spec_model, tmp_path
) -> None:
    request = _request()
    request.agent.provider = agent_provider
    request.agent.model = agent_model
    request.agent.settings["model_spec"]["provider"] = spec_provider
    request.agent.settings["model_spec"]["model_id"] = spec_model
    adapter = HermesAgentLoopAdapter(
        runner=object(),  # type: ignore[arg-type]
        profile_storage_root=tmp_path,
    )

    with pytest.raises(HermesAgentLoopUnsupportedError, match="frozen ModelSpec identity"):
        adapter._resolve_bindings(request)


@pytest.mark.parametrize(
    ("agent_provider", "spec_provider"),
    [
        ("openai", "openai"),
        ("openai_compatible", "openai_compatible"),
        ("custom", "openai_compatible"),
    ],
)
def test_openai_wire_transport_keeps_woobe_provider_identity(
    agent_provider, spec_provider, tmp_path
) -> None:
    request = _request()
    request.agent.provider = agent_provider
    request.agent.settings["model_spec"]["provider"] = spec_provider
    adapter = HermesAgentLoopAdapter(
        runner=object(),  # type: ignore[arg-type]
        profile_storage_root=tmp_path,
    )

    resolved = adapter._resolve_bindings(request)

    assert resolved[2] == agent_provider
    assert resolved[3] == "openai"


@pytest.mark.asyncio
async def test_transient_provider_retry_is_bounded_and_metered_per_attempt(
    monkeypatch, tmp_path
) -> None:
    _patch_fake_profile_materializer(monkeypatch)
    runner = _SequencedRunner(
        outcomes=[
            ("failed", "provider_retryable_error", ""),
            ("failed", "provider_retryable_error", ""),
            ("completed", None, "must-not-run"),
        ]
    )
    adapter = HermesAgentLoopAdapter(
        runner=runner,
        profile_storage_root=tmp_path,
    )

    with pytest.raises(InstrumentedExecutionError) as error:
        await adapter.execute(_request())

    assert runner.calls is not None
    assert len(runner.calls) == 2
    assert [call["call_index"] for call in error.value.llm_calls] == [1, 2]
    assert [call["status"] for call in error.value.llm_calls] == ["error", "error"]
    assert error.value.failure_context["code"] == "provider_retryable_error"
    assert "fixture-only-secret" not in repr(error.value.llm_calls)


@pytest.mark.asyncio
async def test_retry_does_not_repeat_attempt_after_delta_has_been_published(
    monkeypatch, tmp_path
) -> None:
    _patch_fake_profile_materializer(monkeypatch)
    runner = _SequencedRunner(
        outcomes=[
            ("failed", "provider_retryable_error", "partial must not escape"),
            ("completed", None, "single final answer"),
        ]
    )
    adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)
    stream = RuntimeStreamChannel()
    token = current_runtime_stream.set(stream)
    try:
        with pytest.raises(InstrumentedExecutionError) as error:
            await adapter.execute(_request())
    finally:
        current_runtime_stream.reset(token)

    assert runner.calls is not None
    assert len(runner.calls) == 1
    assert stream.public_output.count("partial must not escape") == 1
    assert [call["call_index"] for call in error.value.llm_calls] == [1]
    assert [call["status"] for call in error.value.llm_calls] == ["error"]


@pytest.mark.asyncio
async def test_retry_meters_each_attempt_and_emits_only_completed_attempt_deltas(
    monkeypatch, tmp_path
) -> None:
    _patch_fake_profile_materializer(monkeypatch)
    runner = _SequencedRunner(
        outcomes=[
            ("failed", "provider_retryable_error", ""),
            ("completed", None, "single final answer"),
        ]
    )
    adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)
    stream = RuntimeStreamChannel()
    token = current_runtime_stream.set(stream)
    try:
        execution = await adapter.execute(_request())
    finally:
        current_runtime_stream.reset(token)

    assert execution.result.content == "single final answer"
    assert stream.public_output == "single final answer"
    assert [call["call_index"] for call in execution.llm_calls] == [1, 2]
    assert [call["status"] for call in execution.llm_calls] == ["error", "success"]
    assert [call["model_spec_hash"] for call in execution.llm_calls] == [
        model_spec_hash(_model()),
        model_spec_hash(_model()),
    ]


@pytest.mark.asyncio
async def test_fallback_uses_only_explicit_frozen_binding_and_meters_both_providers(
    monkeypatch, tmp_path
) -> None:
    _patch_fake_profile_materializer(monkeypatch)
    fallback_credential_id = uuid4()
    runner = _SequencedRunner(
        outcomes=[
            ("failed", "provider_error", ""),
            ("completed", None, "approved fallback answer"),
        ]
    )
    request = _request()
    request.agent.fallback_provider = "custom"
    request.agent.fallback_model = "fixture-fallback"
    request.agent.fallback_credential_id = fallback_credential_id
    fallback_spec = _model().as_dict()
    fallback_spec.update(
        provider="openai_compatible",
        model_id="fixture-fallback",
        display_name="Fixture fallback model",
    )
    request.agent.settings["fallback_model_spec"] = fallback_spec
    fallback_model_spec = ModelSpec.from_dict(fallback_spec)
    request.agent.settings["fallback_model_spec_hash"] = model_spec_hash(
        fallback_model_spec
    )

    async def resolve_fallback_binding():
        return ResolvedProviderBinding(
            provider="custom",
            model="fixture-fallback",
            base_url="http://127.0.0.1:43122/v1",
            credential_id=fallback_credential_id,
            api_key="fixture-only-fallback-secret",
        )

    request.resolve_fallback_provider_binding = resolve_fallback_binding
    adapter = HermesAgentLoopAdapter(
        runner=runner,
        profile_storage_root=tmp_path,
    )

    execution = await adapter.execute(request)

    assert execution.result.content == "approved fallback answer"
    assert execution.fallback_used is True
    assert execution.fallback_info == {
        "primary_provider": "openai",
        "primary_model": "fixture-language",
        "primary_error": "provider_error",
        "fallback_provider": "custom",
        "fallback_model": "fixture-fallback",
        "fallback_credential_id": str(fallback_credential_id),
    }
    assert runner.calls is not None
    assert [key for _, key in runner.calls] == [
        "fixture-only-secret",
        "fixture-only-fallback-secret",
    ]
    assert [envelope.model for envelope, _ in runner.calls] == [
        "fixture-language",
        "fixture-fallback",
    ]
    assert [call["provider"] for call in execution.llm_calls] == [
        "openai",
        "openai_compatible",
    ]
    assert [call["call_index"] for call in execution.llm_calls] == [1, 2]
    assert [call["status"] for call in execution.llm_calls] == ["error", "success"]
    assert [call["model_spec_hash"] for call in execution.llm_calls] == [
        model_spec_hash(_model()),
        model_spec_hash(fallback_model_spec),
    ]
    assert [call["engine_revision"] for call in execution.llm_calls] == [
        HERMES_ENGINE_REVISION,
        HERMES_ENGINE_REVISION,
    ]
    fallback_frame = runner.calls[1][0].to_json_line()
    assert "fixture-only-fallback-secret" not in fallback_frame
    assert "api_key" not in fallback_frame
    assert "callback" not in fallback_frame


@pytest.mark.asyncio
async def test_primary_model_spec_hash_mismatch_fails_before_runner_call(tmp_path):
    runner = _SequencedRunner(outcomes=[("completed", None, "must-not-run")])
    request = _request()
    request.agent.settings["model_spec_hash"] = "0" * 64
    adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)

    with pytest.raises(HermesAgentLoopUnsupportedError, match="ModelSpec hash"):
        await adapter.execute(request)

    assert runner.calls is None


@pytest.mark.asyncio
async def test_callback_credential_is_rejected_before_worker_launch(tmp_path):
    runner = _SequencedRunner(outcomes=[("completed", None, "must-not-run")])
    request = _request()
    request.api_key = object()
    adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)

    with pytest.raises(
        HermesAgentLoopUnsupportedError,
        match="Woobe-resolved string credential",
    ):
        await adapter.execute(request)

    assert runner.calls is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tamper",
    ["provider", "model", "credential_id", "spec_provider", "spec_hash"],
)
async def test_fallback_binding_and_snapshot_mismatch_fail_before_fallback_call(
    monkeypatch, tmp_path, tamper
):
    _patch_fake_profile_materializer(monkeypatch)
    fallback_credential_id = uuid4()
    runner = _SequencedRunner(outcomes=[("failed", "provider_error", "")])
    request = _request()
    request.agent.fallback_provider = "custom"
    request.agent.fallback_model = "fixture-fallback"
    request.agent.fallback_credential_id = fallback_credential_id
    fallback_spec = _model().as_dict()
    fallback_spec.update(
        provider="openai_compatible",
        model_id="fixture-fallback",
        display_name="Fixture fallback model",
    )
    request.agent.settings["fallback_model_spec"] = fallback_spec
    request.agent.settings["fallback_model_spec_hash"] = model_spec_hash(
        ModelSpec.from_dict(fallback_spec)
    )
    binding = {
        "provider": "custom",
        "model": "fixture-fallback",
        "credential_id": fallback_credential_id,
    }
    if tamper == "provider":
        binding["provider"] = "openai"
    elif tamper == "model":
        binding["model"] = "other-model"
    elif tamper == "credential_id":
        binding["credential_id"] = uuid4()
    elif tamper == "spec_provider":
        fallback_spec["provider"] = "openai"
        request.agent.settings["fallback_model_spec"] = fallback_spec
        request.agent.settings["fallback_model_spec_hash"] = model_spec_hash(
            ModelSpec.from_dict(fallback_spec)
        )
    elif tamper == "spec_hash":
        request.agent.settings["fallback_model_spec_hash"] = "0" * 64

    async def resolve_fallback_binding():
        return ResolvedProviderBinding(
            provider=binding["provider"],
            model=binding["model"],
            base_url="http://127.0.0.1:43122/v1",
            credential_id=binding["credential_id"],
            api_key="fixture-only-fallback-secret",
        )

    request.resolve_fallback_provider_binding = resolve_fallback_binding
    adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)

    with pytest.raises(InstrumentedExecutionError) as error:
        await adapter.execute(request)

    assert runner.calls is not None
    assert len(runner.calls) == 1
    assert error.value.failure_context["code"] == "HERMES_FALLBACK_BINDING_DENIED"
    assert "fixture-only-fallback-secret" not in repr(error.value.llm_calls)


@pytest.mark.asyncio
async def test_composed_resolver_dispatches_pinned_engine_without_changing_catalog(
    monkeypatch,
) -> None:
    from modules.agent.infra.execution.strategies import resolver as resolver_module

    calls: list[str] = []

    class _FakeStrategy:
        name = "standard"
        state_type = object

        async def execute(self, _ctx):
            raise AssertionError("the Hermes-selected path must not run Standard")

    class _FakeExecutable:
        async def execute(self, _request):
            calls.append("hermes")
            return InstrumentedExecution(result="fixture")

    monkeypatch.setattr(
        resolver_module,
        "_BUILTIN_EXECUTION_STRATEGY_FACTORIES",
        {"standard": lambda: _FakeStrategy()},
    )
    resolver = build_execution_strategy_resolver(hermes_adapter=_FakeExecutable())
    executable = resolver.resolve("standard")
    execution = await executable.execute(_request())

    assert execution.result == "fixture"
    assert calls == ["hermes"]
    assert resolver_module.builtin_execution_strategy_names() == frozenset({"standard"})


@pytest.mark.asyncio
async def test_engine_dispatch_keeps_legacy_agents_on_standard() -> None:
    calls: list[str] = []

    class _FakeExecutable:
        def __init__(self, name: str) -> None:
            self.name = name

        async def execute(self, _request):
            calls.append(self.name)
            return InstrumentedExecution(result=self.name)

    dispatch = EngineAwareExecutionAdapter(
        standard=_FakeExecutable("standard"),
        hermes=_FakeExecutable("hermes"),
    )
    execution = await dispatch.execute(
        _request(runtime_config={"execution_strategy": "standard"})
    )

    assert execution.result == "standard"
    assert calls == ["standard"]


@pytest.mark.asyncio
async def test_missing_pinned_runtime_configuration_fails_before_standard_factory(
    monkeypatch,
) -> None:
    monkeypatch.delenv("WOOBE_HERMES_SOURCE_DIR", raising=False)
    monkeypatch.delenv("WOOBE_HERMES_PYTHON", raising=False)
    resolver = build_execution_strategy_resolver()

    with pytest.raises(EngineRuntimeUnavailableError, match="Pinned Hermes runtime paths"):
        await resolver.resolve("standard").execute(_request())
