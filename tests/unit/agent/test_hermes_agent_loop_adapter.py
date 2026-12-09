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
from modules.agent.application.interfaces.execution import InstrumentedExecution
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
)
from modules.agent.infra.execution.hermes_worker_poc.protocol import (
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
    context_token = current_execution.set(execution_context)
    try:
        adapter = HermesAgentLoopAdapter(runner=runner, profile_storage_root=tmp_path)
        execution = await adapter.execute(_request())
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
