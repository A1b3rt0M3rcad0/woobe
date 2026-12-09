from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from modules.agent.application.interfaces.execution import InstrumentedExecutionError
from modules.agent.application.use_cases.structured_output_contract import (
    validate_output_against_contract,
)
from modules.agent.infra.execution.hermes_agent_loop_adapter import (
    HermesAgentLoopAdapter,
)
from modules.agent.infra.execution.hermes_worker_poc.protocol import (
    HermesExecutionEnvelope,
    HermesExecutionEvent,
    HermesExecutionResult,
)
from modules.agent.infra.execution.hermes_worker_poc.runner import HermesWorkerCancelled
from modules.agent.infra.execution.runtime_streaming import (
    RuntimeStreamChannel,
    current_runtime_stream,
)
from modules.agent.domain.model_spec import (
    ModelInteractionSpec,
    ModelModalities,
    ModelOperations,
    ModelSpec,
    ModelTypes,
)


_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}
_VALID_OUTPUT = '{"answer":"ok"}'
_LEGACY_OUTPUT_SCHEMA = {"answer": "string"}


@dataclass
class _SequencedRunner:
    outputs: list[str]
    calls: list[HermesExecutionEnvelope] | None = None

    async def execute(self, envelope, *, provider_api_key, on_event=None, profile=None):
        assert provider_api_key == "fixture-only-secret"
        assert profile is not None
        if self.calls is None:
            self.calls = []
        self.calls.append(envelope)
        output = self.outputs.pop(0)
        if on_event is not None and output:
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
            status="completed",
            output=output,
            error_code=None,
        )


def _request(*, output_schema=_OUTPUT_SCHEMA):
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
        description="Structured output fixture",
        settings={
            "model_spec": ModelSpec(
                provider="openai",
                model_id="fixture-language",
                display_name="Fixture language model",
                model_type=ModelTypes.LANGUAGE,
                operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
                input_modalities=frozenset({ModelModalities.TEXT}),
                output_modalities=frozenset({ModelModalities.TEXT}),
                interaction=ModelInteractionSpec(
                    mode="conversation", supports_conversation=True
                ),
            ).as_dict(),
            "runtime_config": {
                "engine_id": "hermes",
                "engine_version": "1.0.0",
                "engine_revision": "2e0157dd930767521e3f9ed1a7f61a7b59a0576d",
                "engine_config_schema_version": "1",
                "engine_config": {},
            },
        },
    )
    tool_calls = []

    def execute_tool(*args):
        tool_calls.append(args)
        raise AssertionError("structured output repair must not execute tools")

    return SimpleNamespace(
        llm_factory=object(),
        execute_single_tool=execute_tool,
        clean_json_answer=lambda value: value,
        agent=agent,
        api_key="fixture-only-secret",
        base_url="http://127.0.0.1:43121/v1",
        response_format={
            "enabled": True,
            "type": "json",
            "strict": True,
            "schema": output_schema,
        },
        json_enabled=True,
        has_tools=False,
        agent_tools=[],
        tool_name_to_id={},
        messages=[
            AIMessage(content="previous assistant answer"),
            # The live request path appends this current user message last.
            HumanMessage(content="Return an answer."),
        ],
        context_assembler=None,
        knowledge_retrieve=None,
        knowledge_strategy=None,
        _tool_calls=tool_calls,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_output",
    [
        "not-json",
        '{"other":"wrong"}',
        "",
        '{"answer":"first","answer":"duplicate"}',
        '{"answer":NaN}',
    ],
)
async def test_structured_output_repairs_invalid_json_or_schema_once_without_tools(
    invalid_output: str,
) -> None:
    request = _request()
    runner = _SequencedRunner([invalid_output, _VALID_OUTPUT])
    adapter = HermesAgentLoopAdapter(runner=runner)
    stream = RuntimeStreamChannel()
    stream_token = current_runtime_stream.set(stream)
    try:
        execution = await adapter.execute(request)
    finally:
        current_runtime_stream.reset(stream_token)

    assert execution.result.content == _VALID_OUTPUT
    parsed_output = json.loads(execution.result.content)
    assert parsed_output == {"answer": "ok"}
    assert validate_output_against_contract(parsed_output, _OUTPUT_SCHEMA) == []
    assert runner.calls is not None and len(runner.calls) == 2
    assert len(runner.calls[0].conversation_history) == 1
    assert runner.calls[0].conversation_history[0].content == "previous assistant answer"
    assert runner.calls[1].conversation_history == ()
    assert "answer" in runner.calls[0].prompt
    assert json.dumps(invalid_output) in runner.calls[1].prompt
    assert stream.public_output == _VALID_OUTPUT
    assert [call["phase"] for call in execution.llm_calls] == [
        "final_response_generation",
        "structured_output_repair",
    ]
    assert [call["call_index"] for call in execution.llm_calls] == [1, 2]
    assert execution.llm_calls[0]["model_spec_hash"] == execution.llm_calls[1]["model_spec_hash"]
    assert execution.tool_calls == []
    assert request._tool_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("schema", "valid_output"),
    [
        (_OUTPUT_SCHEMA, _VALID_OUTPUT),
        (_LEGACY_OUTPUT_SCHEMA, _VALID_OUTPUT),
    ],
)
async def test_valid_structured_output_skips_repair(schema, valid_output) -> None:
    request = _request(output_schema=schema)
    runner = _SequencedRunner([valid_output])
    adapter = HermesAgentLoopAdapter(runner=runner)

    execution = await adapter.execute(request)

    assert execution.result.content == valid_output
    assert runner.calls is not None and len(runner.calls) == 1
    assert [call["phase"] for call in execution.llm_calls] == [
        "final_response_generation"
    ]


@pytest.mark.asyncio
async def test_structured_output_accepts_the_existing_woobe_prompt_messages() -> None:
    from modules.agent.infra.execution.structured_output_ask_use_case import (
        StructuredOutputAskAgentUseCase,
    )

    request = _request()
    use_case = StructuredOutputAskAgentUseCase.__new__(
        StructuredOutputAskAgentUseCase
    )
    request.messages = use_case._build_messages(
        request.agent,
        None,
        [AIMessage(content="previous assistant answer")],
        "Return an answer.",
        request.response_format,
    )
    runner = _SequencedRunner([_VALID_OUTPUT])

    execution = await HermesAgentLoopAdapter(runner=runner).execute(request)

    assert execution.result.content == _VALID_OUTPUT
    assert runner.calls is not None and len(runner.calls) == 1
    assert runner.calls[0].conversation_history[-1].content == "previous assistant answer"


@pytest.mark.asyncio
async def test_invalid_structured_output_after_one_repair_fails_explicitly() -> None:
    request = _request()
    runner = _SequencedRunner(["not-json", '{"other":"still wrong"}'])
    adapter = HermesAgentLoopAdapter(runner=runner)

    with pytest.raises(InstrumentedExecutionError) as exc_info:
        await adapter.execute(request)

    assert exc_info.value.failure_context == {
        "code": "HERMES_STRUCTURED_OUTPUT_INVALID",
        "phase": "structured_output_invalid",
        "provider": "openai",
        "model": "fixture-language",
    }
    assert len(exc_info.value.llm_calls) == 2
    assert runner.calls is not None and len(runner.calls) == 2
    assert request._tool_calls == []


@pytest.mark.asyncio
async def test_cancellation_during_structured_repair_does_not_retry_or_fallback() -> None:
    class _BlockingRepairRunner:
        def __init__(self):
            self.calls = []
            self.repair_started = asyncio.Event()

        async def execute(
            self, envelope, *, provider_api_key, on_event=None, profile=None
        ):
            self.calls.append(envelope)
            if len(self.calls) == 1:
                return HermesExecutionResult(
                    request_id=envelope.request_id,
                    scope_id=envelope.scope_id,
                    status="completed",
                    output="not-json",
                    error_code=None,
                )
            self.repair_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError as exc:
                raise HermesWorkerCancelled("repair worker cancelled") from exc

    request = _request()
    runner = _BlockingRepairRunner()
    task = asyncio.create_task(HermesAgentLoopAdapter(runner=runner).execute(request))
    await runner.repair_started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(runner.calls) == 2
    assert runner.calls[1].conversation_history == ()
    assert request._tool_calls == []
