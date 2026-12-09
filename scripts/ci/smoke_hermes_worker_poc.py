#!/usr/bin/env python3
"""Run one Hermes v1.0.0 turn against a local, synthetic OpenAI-compatible server.

Example:
    uv run python scripts/ci/smoke_hermes_worker_poc.py \
      --hermes-source /tmp/hermes-upstream \
      --hermes-python /tmp/hermes-whf225-venv/bin/python
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import hashlib
import json
import sys
import socket
import threading
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERMES_PIN = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
PROMPT = "Return the exact phrase: Hermes fake-provider single turn passed."
EXPECTED = "Hermes fake-provider single turn passed."
RELEASE_MARKER = "WHF_PROFILE_RELEASE_V1"
DRAFT_V1_MARKER = "WHF_PROFILE_DRAFT_V1"
DRAFT_V2_MARKER = "WHF_PROFILE_DRAFT_V2"
SMOKE_BEHAVIOR = {
    "schema_version": 1,
    "objective": "Preserve the profile marker provided in the immutable SOUL asset.",
    "responsibilities": [],
    "allowed_behaviors": [],
    "disallowed_behaviors": [],
    "operating_instructions": "Use only the synthetic local fake provider.",
    "response_guidelines": "Be concise.",
    "additional_instructions": "",
}


class FakeProviderHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    observed_requests: list[dict[str, Any]] = []
    expected_model = "fake-model"
    completion_text = EXPECTED
    completion_sequence: list[str] | None = None
    fail_chat_status: int | None = None
    fail_chat_message = "synthetic local provider failure"
    partial_stream_failure = False
    partial_stream_text = "partial output before synthetic transport failure"
    delay_chat_seconds = 0.0
    drop_chat_connection = False
    reject_stream_options = False

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _record_request(
        self,
        *,
        model: Any = None,
        tools: Any = None,
        messages: Any = None,
        stream_options: Any = None,
        stream: Any = None,
    ) -> None:
        authorization = self.headers.get("Authorization")
        self.observed_requests.append({
            "method": self.command,
            "path": self.path,
            "host": self.headers.get("Host"),
            "authorization_sha256": (
                hashlib.sha256(authorization.encode("utf-8")).hexdigest()
                if authorization
                else None
            ),
            "model": model,
            "tools": tools,
            "messages": messages,
            "stream_options": stream_options,
            "stream": stream,
        })

    def do_GET(self) -> None:
        self._record_request()
        self.send_error(404)

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(size))
        self._record_request(
            model=request.get("model"),
            tools=request.get("tools"),
            messages=request.get("messages"),
            stream_options=request.get("stream_options"),
            stream=request.get("stream"),
        )
        if self.path != "/v1/chat/completions" or request.get("model") != self.expected_model:
            self.send_error(404)
            return
        if self.drop_chat_connection:
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.connection.close()
            return
        if self.delay_chat_seconds:
            time.sleep(self.delay_chat_seconds)
            return
        if self.partial_stream_failure:
            chunk = {
                "id": "chatcmpl-whf-partial",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": self.expected_model,
                "choices": [{
                    "index": 0,
                    "delta": {"role": "assistant", "content": self.partial_stream_text},
                    "finish_reason": None,
                }],
            }
            partial = b"data: " + json.dumps(chunk, separators=(",", ":")).encode() + b"\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(partial) + 256))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(partial)
            self.wfile.flush()
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.connection.close()
            return
        if self.reject_stream_options and "stream_options" in request:
            payload = b'{"error":{"message":"synthetic unsupported stream_options"}}'
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.fail_chat_status is not None:
            payload = json.dumps(
                {"error": {"message": self.fail_chat_message}},
                separators=(",", ":"),
            ).encode()
            self.send_response(self.fail_chat_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            return
        completion_text = self.completion_text
        if self.completion_sequence:
            chat_count = sum(
                request_item["method"] == "POST"
                and request_item["path"] == "/v1/chat/completions"
                for request_item in self.observed_requests
            )
            completion_text = self.completion_sequence[
                min(chat_count - 1, len(self.completion_sequence) - 1)
            ]
        if request.get("stream"):
            chunks = [
                {
                    "id": "chatcmpl-whf-poc",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": self.expected_model,
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": completion_text}, "finish_reason": None}],
                },
                {
                    "id": "chatcmpl-whf-poc",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "fake-model",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            ]
            payload = b"".join(
                b"data: " + json.dumps(chunk, separators=(",", ":")).encode() + b"\n\n" for chunk in chunks
            ) + b"data: [DONE]\n\n"
            content_type = "text/event-stream"
        else:
            payload = json.dumps(
                {
                    "id": "chatcmpl-whf-poc",
                    "object": "chat.completion",
                    "created": 1,
                    "model": self.expected_model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": completion_text}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 7, "total_tokens": 15},
                },
                separators=(",", ":"),
            ).encode()
            content_type = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)


def _verify_pin(source: Path) -> None:
    import subprocess

    head = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "-C", str(source), "status", "--porcelain"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if head != HERMES_PIN or dirty:
        raise SystemExit(f"Hermes source must be clean at {HERMES_PIN}; observed head={head}, dirty={bool(dirty)}")


async def _execute(hermes_source: Path, hermes_python: Path, endpoint: str) -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "packages" / "woobe-core" / "src"))
    from modules.agent.infra.execution.hermes_worker_poc.protocol import (
        HermesConversationMessage,
        HermesExecutionEnvelope,
    )
    from modules.agent.infra.execution.hermes_worker_poc.profile_materializer import HermesProfileMaterializer
    from modules.agent.infra.execution.hermes_worker_poc.runner import HermesProcessRunner
    from modules.agent.infra.execution.hermes_worker_poc.source_pin import verify_registered_hermes_source

    source_fingerprint = verify_registered_hermes_source(hermes_source, HERMES_PIN)
    runner = HermesProcessRunner(python_executable=hermes_python, hermes_source=hermes_source)
    with tempfile.TemporaryDirectory(prefix="whf227-profiles-") as storage_root:
        materializer = HermesProfileMaterializer(storage_root)

        def source(objective_marker: str) -> dict[str, Any]:
            behavior = {**SMOKE_BEHAVIOR, "objective": f"{SMOKE_BEHAVIOR['objective']} {objective_marker}"}
            return {
                "project_id": "synthetic-project-scope",
                "agent_id": "synthetic-agent",
                "provider": "openai",
                "model": "fake-model",
                "base_url": endpoint,
                "name": "Hermes managed profile smoke",
                "description": "Hermes WHF-006 profile lifecycle fixture",
                "behavior_spec": behavior,
                "system_prompt": "",
            }

        release_snapshot = source(RELEASE_MARKER)
        frozen_release = materializer.materialize(
            release_snapshot,
            release_id="synthetic-release-v1",
            scope_id="synthetic-session-one",
            environment="staging",
            credential_handle="synthetic-credential-handle-release",
        )
        draft_snapshot = source(DRAFT_V1_MARKER)
        draft_v1 = materializer.materialize(
            draft_snapshot,
            release_id="synthetic-draft",
            scope_id="synthetic-session-one",
            environment="draft",
            credential_handle="synthetic-credential-handle-draft",
        )
        release_digest = frozen_release.asset_digest
        release_soul = frozen_release.soul_path.read_bytes()

        draft_snapshot["behavior_spec"] = {**SMOKE_BEHAVIOR, "objective": f"Updated {DRAFT_V2_MARKER}"}
        draft_v2 = materializer.materialize(
            draft_snapshot,
            release_id="synthetic-draft",
            scope_id="synthetic-session-one",
            environment="draft",
            credential_handle="synthetic-credential-handle-draft",
        )
        if frozen_release.asset_digest != release_digest or frozen_release.soul_path.read_bytes() != release_soul:
            raise SystemExit("editing Draft mutated immutable Release assets")
        if draft_v1.asset_digest == draft_v2.asset_digest or draft_v1.state_root == draft_v2.state_root:
            raise SystemExit("a changed Draft reused its previous profile revision/state root")

        events: list[str] = []
        results = []
        for request_id, scope_id, profile in (
            ("whf227-release-run", "synthetic-scope-release", frozen_release),
            ("whf227-draft-run", "synthetic-scope-draft", draft_v2),
        ):
            envelope = HermesExecutionEnvelope(
                request_id=request_id,
                scope_id=scope_id,
                provider="openai",
                model="fake-model",
                base_url=endpoint,
                prompt=PROMPT,
                deadline_seconds=60.0,
                conversation_history=(
                    HermesConversationMessage("user", "Earlier synthetic question."),
                    HermesConversationMessage("assistant", "Earlier synthetic answer."),
                ),
            )
            result = await runner.execute(
                envelope,
                provider_api_key="fake-only-whf227-key",
                profile=profile,
                on_event=lambda event: events.append(event.name),
            )
            results.append(result)
        materializer.cleanup_scope(frozen_release)
        materializer.cleanup_scope(draft_v1)
        materializer.cleanup_scope(draft_v2)
    return {
        "statuses": [result.status for result in results],
        "outputs": [result.output for result in results],
        "error_codes": [result.error_code for result in results],
        "event_names": events,
        "release_digest": release_digest,
        "draft_v1_digest": draft_v1.asset_digest,
        "draft_v2_digest": draft_v2.asset_digest,
        "hermes_source_python_sha256": source_fingerprint,
    }


async def _execute_provider_fallback_smoke(
    hermes_source: Path,
    hermes_python: Path,
    primary_endpoint: str,
    fallback_endpoint: str,
) -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "packages" / "woobe-core" / "src"))
    from langchain_core.messages import HumanMessage
    from modules.agent.application.interfaces.engine_registry import (
        HERMES_ENGINE_ID,
        HERMES_ENGINE_REVISION,
        HERMES_ENGINE_VERSION,
        ENGINE_CONFIG_SCHEMA_VERSION,
        canonicalize_engine_runtime_config,
    )
    from modules.agent.application.interfaces.provider_runtime_binding import (
        ResolvedProviderBinding,
    )
    from modules.agent.domain.model_spec import (
        ModelInteractionSpec,
        ModelModalities,
        ModelOperations,
        ModelSpec,
        ModelTypes,
        model_spec_hash,
    )
    from modules.agent.infra.execution.hermes_agent_loop_adapter import (
        HermesAgentLoopAdapter,
    )
    from modules.agent.infra.execution.hermes_worker_poc.runner import (
        HermesProcessRunner,
    )
    from types import SimpleNamespace
    from uuid import uuid4

    def model_spec(provider: str, model_name: str) -> ModelSpec:
        return ModelSpec(
            provider=provider,
            model_id=model_name,
            display_name=model_name,
            model_type=ModelTypes.LANGUAGE,
            operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
            input_modalities=frozenset({ModelModalities.TEXT}),
            output_modalities=frozenset({ModelModalities.TEXT}),
            interaction=ModelInteractionSpec(
                mode="conversation",
                supports_conversation=True,
            ),
        )

    primary = model_spec("openai_compatible", "primary-model")
    fallback = model_spec("openai_compatible", "fallback-model")
    fallback_credential_id = uuid4()
    runtime_config = canonicalize_engine_runtime_config(
        {
            "engine_id": HERMES_ENGINE_ID,
            "engine_version": HERMES_ENGINE_VERSION,
            "engine_revision": HERMES_ENGINE_REVISION,
            "engine_config_schema_version": ENGINE_CONFIG_SCHEMA_VERSION,
            "engine_config": {},
        }
    )
    agent = SimpleNamespace(
        id=uuid4(),
        project_id=uuid4(),
        name="Provider fallback smoke",
        description="Loopback-only synthetic runtime acceptance",
        behavior_spec=SMOKE_BEHAVIOR,
        system_prompt="",
        provider="openai_compatible",
        model=primary.model_id,
        provider_credential_id=uuid4(),
        fallback_provider="custom",
        fallback_model=fallback.model_id,
        fallback_credential_id=fallback_credential_id,
        temperature=0.2,
        max_output_tokens=512,
        settings={
            "runtime_config": runtime_config,
            "model_spec": primary.as_dict(),
            "model_spec_hash": model_spec_hash(primary),
            "fallback_model_spec": fallback.as_dict(),
            "fallback_model_spec_hash": model_spec_hash(fallback),
        },
    )

    async def resolve_fallback_binding():
        return ResolvedProviderBinding(
            provider="custom",
            model=fallback.model_id,
            base_url=fallback_endpoint,
            credential_id=fallback_credential_id,
            api_key="synthetic-fallback-provider-key",
        )

    request = SimpleNamespace(
        agent=agent,
        api_key="synthetic-primary-provider-key",
        base_url=primary_endpoint,
        messages=[HumanMessage(content="Return the synthetic provider fallback answer.")],
        json_enabled=False,
        has_tools=False,
        agent_tools=[],
        tool_name_to_id={},
        knowledge_retrieve=None,
        knowledge_strategy=None,
        resolve_fallback_provider_binding=resolve_fallback_binding,
    )
    runner = HermesProcessRunner(
        python_executable=hermes_python,
        hermes_source=hermes_source,
    )
    with tempfile.TemporaryDirectory(prefix="whf231-provider-profiles-") as storage_root:
        execution = await HermesAgentLoopAdapter(
            runner=runner,
            profile_storage_root=storage_root,
        ).execute(request)

    return {
        "output": execution.result.content,
        "fallback_used": execution.fallback_used,
        "expected_model_spec_hashes": {
            "primary": model_spec_hash(primary),
            "fallback": model_spec_hash(fallback),
        },
        "calls": [
            {
                "provider": call["provider"],
                "model": call["model"],
                "call_index": call["call_index"],
                "status": call["status"],
                "model_spec_hash": call["model_spec_hash"],
                "engine_id": call["engine_id"],
                "engine_version": call["engine_version"],
                "engine_revision": call["engine_revision"],
                "engine_config_schema_version": call[
                    "engine_config_schema_version"
                ],
            }
            for call in execution.llm_calls
        ],
    }


async def _execute_structured_output_smoke(
    hermes_source: Path,
    hermes_python: Path,
    endpoint: str,
) -> dict[str, Any]:
    """Run one invalid response and one bounded repair through the pinned worker."""
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "packages" / "woobe-core" / "src"))
    from langchain_core.messages import AIMessage
    from modules.agent.application.dtos.runtime_dtos import AskInput
    from modules.agent.application.interfaces.engine_registry import (
        ENGINE_CONFIG_SCHEMA_VERSION,
        HERMES_ENGINE_ID,
        HERMES_ENGINE_REVISION,
        HERMES_ENGINE_VERSION,
        canonicalize_engine_runtime_config,
    )
    from modules.agent.application.interfaces.execution_context import (
        current_execution,
        new_execution_context,
    )
    from modules.agent.application.use_cases.structured_output_contract import (
        validate_output_against_contract,
    )
    from modules.agent.domain.model_spec import (
        ModelInteractionSpec,
        ModelModalities,
        ModelOperations,
        ModelSpec,
        ModelTypes,
        model_spec_hash,
    )
    from modules.agent.domain.events import AgentExecutionCompletedV1
    from modules.agent.infra.execution.hermes_agent_loop_adapter import (
        HermesAgentLoopAdapter,
    )
    from modules.agent.infra.execution.execution_instrumentation import aggregate_usage
    from modules.agent.infra.execution.hermes_worker_poc.runner import (
        HermesProcessRunner,
    )
    from modules.agent.infra.execution.runtime_streaming import (
        RuntimeStreamChannel,
        current_runtime_stream,
    )
    from modules.agent.infra.execution.structured_output_ask_use_case import (
        StructuredOutputAskAgentUseCase,
    )
    from types import SimpleNamespace
    from uuid import uuid4

    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }
    response_format = {
        "enabled": True,
        "type": "json",
        "strict": True,
        "schema": schema,
    }
    model_spec = ModelSpec(
        provider="openai_compatible",
        model_id="structured-model",
        display_name="Structured output smoke model",
        model_type=ModelTypes.LANGUAGE,
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        input_modalities=frozenset({ModelModalities.TEXT}),
        output_modalities=frozenset({ModelModalities.TEXT}),
        interaction=ModelInteractionSpec(mode="conversation", supports_conversation=True),
    )
    runtime_config = canonicalize_engine_runtime_config(
        {
            "engine_id": HERMES_ENGINE_ID,
            "engine_version": HERMES_ENGINE_VERSION,
            "engine_revision": HERMES_ENGINE_REVISION,
            "engine_config_schema_version": ENGINE_CONFIG_SCHEMA_VERSION,
            "engine_config": {},
        }
    )
    agent = SimpleNamespace(
        id=uuid4(),
        project_id=uuid4(),
        provider_credential_id=uuid4(),
        provider="openai_compatible",
        model=model_spec.model_id,
        temperature=0.0,
        max_output_tokens=512,
        system_prompt="Be concise.",
        behavior_spec=None,
        name="Hermes structured output smoke",
        description="Synthetic invalid-then-valid output contract",
        settings={
            "model_spec": model_spec.as_dict(),
            "model_spec_hash": model_spec_hash(model_spec),
            "runtime_config": runtime_config,
            "response_format": response_format,
        },
    )
    ask_use_case = StructuredOutputAskAgentUseCase.__new__(
        StructuredOutputAskAgentUseCase
    )
    messages = ask_use_case._build_messages(
        agent,
        None,
        [AIMessage(content="Earlier synthetic answer must not be replayed to repair.")],
        "Return a structured answer.",
        response_format,
    )
    tool_calls: list[Any] = []

    def execute_tool(*args):
        tool_calls.append(args)
        raise AssertionError("structured output repair must not execute tools")

    request = SimpleNamespace(
        llm_factory=object(),
        execute_single_tool=execute_tool,
        clean_json_answer=ask_use_case._clean_json_answer,
        agent=agent,
        api_key="synthetic-structured-provider-key",
        base_url=endpoint,
        response_format=response_format,
        json_enabled=True,
        has_tools=False,
        agent_tools=[],
        tool_name_to_id={},
        messages=messages,
        context_assembler=None,
        knowledge_retrieve=None,
        knowledge_strategy=None,
    )
    runner = HermesProcessRunner(
        python_executable=hermes_python,
        hermes_source=hermes_source,
    )

    class _Outbox:
        def __init__(self) -> None:
            self.events: list[Any] = []

        async def write(self, event: Any) -> None:
            self.events.append(event)

    class _Runs:
        async def get_by_id(self, _run_id: Any) -> None:
            return None

    class _Transactions:
        def __init__(self) -> None:
            self.outbox: _Outbox | None = None

        async def run(self, operation: Any) -> Any:
            self.outbox = _Outbox()
            repositories = SimpleNamespace(
                messages=object(),
                sessions=object(),
                runs=_Runs(),
            )
            return await operation(repositories, self.outbox)

    class _Finalizer(StructuredOutputAskAgentUseCase):
        def __init__(self) -> None:
            self._transactions = _Transactions()

        async def _hot_terminal_pending(self, **_kwargs: Any) -> None:
            return None

        async def _hot_persisted(self, _status: str) -> None:
            return None

        async def _do_save_assistant_message(self, *_args: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(id=uuid4())

    finalizer = _Finalizer()
    session = SimpleNamespace(
        id=uuid4(),
        project_id=agent.project_id,
        agent_id=agent.id,
    )
    input_dto = AskInput(
        project_id=agent.project_id,
        agent_id=agent.id,
        session_id=session.id,
        message="Return a structured answer.",
        execution_context="draft",
    )
    execution_context = new_execution_context()
    execution_context.run_id = uuid4()
    execution_context.trace_id = uuid4()
    execution_context.execution_context = "draft"
    stream = RuntimeStreamChannel(run_id=execution_context.run_id)
    stream.bind_execution(
        trace_id=execution_context.trace_id,
        session_id=session.id,
        project_id=agent.project_id,
        agent_id=agent.id,
    )
    stream_token = current_runtime_stream.set(stream)
    execution_token = current_execution.set(execution_context)
    with tempfile.TemporaryDirectory(prefix="whf237-structured-profiles-") as storage_root:
        try:
            execution = await HermesAgentLoopAdapter(
                runner=runner,
                profile_storage_root=storage_root,
            ).execute(request)
            execution_context.execution = execution
            usage, usage_complete, cost_status = aggregate_usage(execution.llm_calls)
            ask_output = await finalizer._finalize(
                session=session,
                agent=agent,
                input_dto=input_dto,
                trace_id=execution_context.trace_id,
                answer=execution.result.content,
                usage=usage,
                response_model=model_spec.model_id,
                response_provider="openai_compatible",
                llm_latency_ms=sum(call.get("latency_ms", 0) for call in execution.llm_calls),
                sources=[],
                parsed_output=json.loads(
                    ask_use_case._clean_json_answer(execution.result.content)
                ),
                output_parse_error=None,
                tool_calls_recorded=[],
                fallback_used=execution.fallback_used,
                fallback_info_result=execution.fallback_info,
                json_format_latency_ms=0,
            )
        finally:
            current_execution.reset(execution_token)
            current_runtime_stream.reset(stream_token)

    parsed_output = json.loads(ask_use_case._clean_json_answer(execution.result.content))
    errors = validate_output_against_contract(parsed_output, schema)
    if errors:
        raise SystemExit("structured smoke result did not satisfy the frozen OutputContract")
    if stream.public_output != execution.result.content:
        raise SystemExit("unvalidated structured output reached the public runtime stream")
    if ask_output.status != "completed" or ask_output.parsed_output != parsed_output:
        raise SystemExit("Woobe finalizer did not return the validated parsed OutputContract output")
    outbox_events = finalizer._transactions.outbox.events
    completed_events = [
        event for event in outbox_events if isinstance(event, AgentExecutionCompletedV1)
    ]
    if len(completed_events) != 1:
        raise SystemExit("Woobe finalizer did not persist one AgentExecutionCompletedV1 event")
    terminal_event = next(
        (
            event
            for event in completed_events[0].payload["execution_events"]
            if event["event_type"] == "agent.execution.completed"
        ),
        None,
    )
    if (
        completed_events[0].payload.get("parsed_output") != parsed_output
        or terminal_event is None
        or terminal_event.get("status") != "success"
    ):
        raise SystemExit("terminal execution event did not record validated output as completed")
    return {
        "answer": execution.result.content,
        "parsed_output": parsed_output,
        "streamed_public_output": stream.public_output,
        "ask_output_status": ask_output.status,
        "ask_output_parsed_output": ask_output.parsed_output,
        "terminal_event_type": completed_events[0].event_type,
        "terminal_execution_status": terminal_event["status"],
        "tool_calls": len(tool_calls),
        "calls": [
            {
                "call_index": call["call_index"],
                "phase": call["phase"],
                "status": call["status"],
                "provider": call["provider"],
                "model": call["model"],
                "model_spec_hash": call["model_spec_hash"],
                "engine_revision": call["engine_revision"],
            }
            for call in execution.llm_calls
        ],
    }


async def _execute_single_worker_failure_smoke(
    hermes_source: Path,
    hermes_python: Path,
    endpoint: str,
    *,
    model: str,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Exercise one real pinned worker against a failing local provider."""
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "packages" / "woobe-core" / "src"))
    from modules.agent.infra.execution.hermes_worker_poc.protocol import HermesExecutionEnvelope
    from modules.agent.infra.execution.hermes_worker_poc.profile_materializer import HermesProfileMaterializer
    from modules.agent.infra.execution.hermes_worker_poc.runner import HermesProcessRunner

    if timeout_seconds is None:
        runner = HermesProcessRunner(python_executable=hermes_python, hermes_source=hermes_source)
    else:
        class TimeoutSmokeRunner(HermesProcessRunner):
            def _child_environment(self, **kwargs: Any) -> dict[str, str]:
                env = super()._child_environment(**kwargs)
                env["HERMES_API_TIMEOUT"] = str(timeout_seconds)
                env["HERMES_STREAM_READ_TIMEOUT"] = str(timeout_seconds)
                return env

        runner = TimeoutSmokeRunner(python_executable=hermes_python, hermes_source=hermes_source)
    observed_events: list[Any] = []
    with tempfile.TemporaryDirectory(prefix="whf231-single-worker-failure-") as storage_root:
        profile = HermesProfileMaterializer(storage_root).materialize(
            {
                "project_id": "synthetic-project",
                "agent_id": "synthetic-agent",
                "provider": "openai",
                "model": model,
                "base_url": endpoint,
                "name": "Single worker failure smoke",
                "description": "Synthetic loopback provider failure",
                "behavior_spec": SMOKE_BEHAVIOR,
                "system_prompt": "",
            },
            release_id="synthetic-release",
            scope_id="synthetic-single-worker-failure",
            environment="staging",
            credential_handle="synthetic-credential-reference",
        )
        result = await runner.execute(
            HermesExecutionEnvelope(
                request_id="whf231-single-worker-500",
                scope_id="synthetic-single-worker-failure",
                provider="openai",
                model=model,
                base_url=endpoint,
                prompt="Return a synthetic response.",
                deadline_seconds=30,
            ),
            provider_api_key="synthetic-single-worker-key",
            on_event=observed_events.append,
            profile=profile,
        )
    return {
        "status": result.status,
        "error_code": result.error_code,
        "event_names": [event.name for event in observed_events],
        "delta_text": "".join(
            event.data.get("text", "")
            for event in observed_events
            if event.name == "assistant.delta"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-source", required=True, type=Path)
    parser.add_argument("--hermes-python", required=True, type=Path)
    args = parser.parse_args()
    hermes_source = args.hermes_source.resolve()
    hermes_python = args.hermes_python.absolute()
    if not hermes_python.is_file() or not hermes_source.is_dir():
        raise SystemExit("Hermes Python executable or source directory is unavailable")
    _verify_pin(hermes_source)

    FakeProviderHandler.observed_requests = []
    FakeProviderHandler.reject_stream_options = True
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeProviderHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="whf004-fake-provider", daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/v1"
    try:
        summary = asyncio.run(_execute(hermes_source, hermes_python, endpoint))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    requests = FakeProviderHandler.observed_requests
    chat_requests = [
        request for request in requests if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    request_counts = Counter((request["method"], request["path"]) for request in requests)
    expected_request_counts = Counter({
        ("GET", "/api/v1/models"): 2,
        ("GET", "/api/tags"): 2,
        ("GET", "/v1/props"): 2,
        ("GET", "/props"): 2,
        ("GET", "/version"): 2,
        ("GET", "/v1/models"): 4,
        ("GET", "/models"): 2,
        ("POST", "/api/show"): 2,
        ("POST", "/v1/chat/completions"): 2,
    })
    if request_counts != expected_request_counts:
        raise SystemExit(
            "unexpected fake-endpoint probe set or count; observed="
            + json.dumps([{"method": r["method"], "path": r["path"], "host": r["host"]} for r in requests])
        )
    expected_host = f"127.0.0.1:{server.server_port}"
    if any(request["host"] != expected_host for request in requests):
        raise SystemExit(f"a Hermes request reached a host other than the fake provider {expected_host}: {requests}")
    if chat_requests[0]["tools"] not in (None, []):
        raise SystemExit("Hermes exposed tools to the fake provider")
    if any(request["stream_options"] is not None for request in chat_requests):
        raise SystemExit("the stream_options compatibility reissue path was not eliminated")
    if any(request["stream"] is not True for request in chat_requests):
        raise SystemExit("the request-compatibility override unexpectedly disabled streaming")
    if summary["statuses"] != ["completed", "completed"] or summary["outputs"] != [EXPECTED, EXPECTED]:
        raise SystemExit(f"Hermes profile smoke failed: {summary}, chat_requests={chat_requests}")
    prompt_payloads = [json.dumps(request["messages"], ensure_ascii=False) for request in chat_requests]
    if not any(RELEASE_MARKER in payload for payload in prompt_payloads):
        raise SystemExit("the frozen Release SOUL was not loaded into the Hermes request")
    if not any(DRAFT_V2_MARKER in payload for payload in prompt_payloads):
        raise SystemExit("the updated Draft SOUL was not loaded after restarting the worker")
    if any(DRAFT_V1_MARKER in payload for payload in prompt_payloads):
        raise SystemExit("the superseded Draft SOUL leaked into a worker")
    if any("Earlier synthetic question." not in payload for payload in prompt_payloads):
        raise SystemExit("the Woobe conversation history was not mapped into the Hermes request")
    if summary["event_names"] != [
        "worker.started",
        "assistant.delta",
        "worker.started",
        "assistant.delta",
    ]:
        raise SystemExit(f"Hermes POC smoke emitted unexpected events: {summary['event_names']}")

    structured_handler = type(
        "StructuredOutputFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "structured-model",
            "completion_sequence": ["not-json", '{"answer":"repaired"}'],
            "observed_requests": [],
        },
    )
    structured_server = ThreadingHTTPServer(("127.0.0.1", 0), structured_handler)
    structured_server.daemon_threads = True
    structured_thread = threading.Thread(
        target=structured_server.serve_forever,
        name="whf237-structured-output-fake-provider",
        daemon=True,
    )
    structured_thread.start()
    structured_host = f"127.0.0.1:{structured_server.server_port}"
    try:
        structured_summary = asyncio.run(
            _execute_structured_output_smoke(
                hermes_source,
                hermes_python,
                f"http://{structured_host}/v1",
            )
        )
    finally:
        structured_server.shutdown()
        structured_server.server_close()
        structured_thread.join(timeout=2)
    structured_requests = structured_handler.observed_requests
    structured_chat_requests = [
        request_item
        for request_item in structured_requests
        if request_item["method"] == "POST"
        and request_item["path"] == "/v1/chat/completions"
    ]
    if any(request_item["host"] != structured_host for request_item in structured_requests):
        raise SystemExit("structured-output smoke observed traffic outside its loopback fake provider")
    if len(structured_chat_requests) != 2:
        raise SystemExit(
            "structured repair must make exactly one original and one bounded repair request; "
            f"observed {len(structured_chat_requests)} at {structured_host}"
        )
    if any(request_item["tools"] not in (None, []) for request_item in structured_chat_requests):
        raise SystemExit("structured output repair exposed tools to Hermes")
    if any(request_item["stream_options"] is not None for request_item in structured_chat_requests):
        raise SystemExit("structured output repair sent unsupported stream_options")
    first_messages = json.dumps(structured_chat_requests[0]["messages"], ensure_ascii=False)
    repair_messages = json.dumps(structured_chat_requests[1]["messages"], ensure_ascii=False)
    if "Return a structured answer." not in first_messages or "answer" not in first_messages:
        raise SystemExit("the initial Hermes call did not receive the current user message and schema")
    if (
        "not-json" not in repair_messages
        or "Return a structured answer." in repair_messages
        or "Earlier synthetic answer must not be replayed" in repair_messages
    ):
        raise SystemExit("the repair did not contain only its candidate/schema without replaying history")
    if structured_summary["answer"] != '{"answer":"repaired"}' or structured_summary["parsed_output"] != {"answer": "repaired"}:
        raise SystemExit(f"Hermes structured output repair did not produce valid output: {structured_summary}")
    if structured_summary["streamed_public_output"] != structured_summary["answer"]:
        raise SystemExit("the public runtime stream exposed output other than the validated answer")
    if (
        structured_summary["ask_output_status"] != "completed"
        or structured_summary["ask_output_parsed_output"] != structured_summary["parsed_output"]
        or structured_summary["terminal_event_type"] != "agent.execution.completed.v1"
        or structured_summary["terminal_execution_status"] != "success"
    ):
        raise SystemExit(f"Woobe did not finalize structured output as completed: {structured_summary}")
    if structured_summary["tool_calls"] != 0:
        raise SystemExit(f"structured repair executed a Woobe tool: {structured_summary}")
    if [call["phase"] for call in structured_summary["calls"]] != [
        "final_response_generation",
        "structured_output_repair",
    ] or [call["call_index"] for call in structured_summary["calls"]] != [1, 2]:
        raise SystemExit(f"structured output calls were not individually metered: {structured_summary}")
    if any(call["engine_revision"] != HERMES_PIN for call in structured_summary["calls"]):
        raise SystemExit(f"structured output metering lost the Hermes pin: {structured_summary}")

    five_xx_handler = type(
        "FiveXXSingleWorkerFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "five-xx-model",
            "fail_chat_status": 500,
            "observed_requests": [],
        },
    )
    five_xx_server = ThreadingHTTPServer(("127.0.0.1", 0), five_xx_handler)
    five_xx_server.daemon_threads = True
    five_xx_thread = threading.Thread(
        target=five_xx_server.serve_forever,
        name="whf231-five-xx-fake-provider",
        daemon=True,
    )
    five_xx_thread.start()
    five_xx_host = f"127.0.0.1:{five_xx_server.server_port}"
    try:
        five_xx_summary = asyncio.run(
            _execute_single_worker_failure_smoke(
                hermes_source,
                hermes_python,
                f"http://{five_xx_host}/v1",
                model="five-xx-model",
            )
        )
    finally:
        five_xx_server.shutdown()
        five_xx_server.server_close()
        five_xx_thread.join(timeout=2)
    five_xx_chat_requests = [
        request
        for request in five_xx_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    if any(request["host"] != five_xx_host for request in five_xx_handler.observed_requests):
        raise SystemExit("5xx single-worker smoke observed traffic outside its loopback endpoint")
    if len(five_xx_chat_requests) != 1:
        raise SystemExit(
            "one worker must issue exactly one provider request for a pre-delta 5xx; "
            f"observed {len(five_xx_chat_requests)} at {five_xx_host}"
        )
    if (
        five_xx_summary["status"] != "failed"
        or five_xx_summary["error_code"] != "provider_retryable_error"
    ):
        raise SystemExit(f"5xx did not preserve the typed retryable worker failure: {five_xx_summary}")
    if five_xx_chat_requests[0]["stream"] is not True:
        raise SystemExit("the 5xx patch unexpectedly disabled streaming")

    billing_402_handler = type(
        "Billing402SingleWorkerFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "billing-402-model",
            "fail_chat_status": 402,
            "fail_chat_message": "You requested up to 1000 tokens, but can only afford 800",
            "observed_requests": [],
        },
    )
    billing_402_server = ThreadingHTTPServer(("127.0.0.1", 0), billing_402_handler)
    billing_402_server.daemon_threads = True
    billing_402_thread = threading.Thread(
        target=billing_402_server.serve_forever,
        name="whf231-billing-402-fake-provider",
        daemon=True,
    )
    billing_402_thread.start()
    billing_402_host = f"127.0.0.1:{billing_402_server.server_port}"
    try:
        billing_402_summary = asyncio.run(
            _execute_single_worker_failure_smoke(
                hermes_source,
                hermes_python,
                f"http://{billing_402_host}/v1",
                model="billing-402-model",
            )
        )
    finally:
        billing_402_server.shutdown()
        billing_402_server.server_close()
        billing_402_thread.join(timeout=2)
    billing_402_chat_requests = [
        request
        for request in billing_402_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    if any(request["host"] != billing_402_host for request in billing_402_handler.observed_requests):
        raise SystemExit("402 single-worker smoke observed traffic outside its loopback endpoint")
    if len(billing_402_chat_requests) != 1:
        raise SystemExit(
            "one worker must issue exactly one provider request for a billing 402; "
            f"observed {len(billing_402_chat_requests)} at {billing_402_host}"
        )
    if (
        billing_402_summary["status"] != "failed"
        or billing_402_summary["error_code"] != "provider_error"
        or "assistant.delta" in billing_402_summary["event_names"]
    ):
        raise SystemExit(f"402 did not preserve the classified billing failure: {billing_402_summary}")
    if billing_402_chat_requests[0]["stream"] is not True:
        raise SystemExit("the 402 recovery patch unexpectedly disabled streaming")

    overflow_handler = type(
        "ContextOverflowSingleWorkerFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "overflow-model",
            "fail_chat_status": 400,
            "fail_chat_message": "maximum context length exceeded",
            "observed_requests": [],
        },
    )
    overflow_server = ThreadingHTTPServer(("127.0.0.1", 0), overflow_handler)
    overflow_server.daemon_threads = True
    overflow_thread = threading.Thread(
        target=overflow_server.serve_forever,
        name="whf231-overflow-fake-provider",
        daemon=True,
    )
    overflow_thread.start()
    overflow_host = f"127.0.0.1:{overflow_server.server_port}"
    try:
        overflow_summary = asyncio.run(
            _execute_single_worker_failure_smoke(
                hermes_source,
                hermes_python,
                f"http://{overflow_host}/v1",
                model="overflow-model",
            )
        )
    finally:
        overflow_server.shutdown()
        overflow_server.server_close()
        overflow_thread.join(timeout=2)
    overflow_chat_requests = [
        request for request in overflow_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    if any(request["host"] != overflow_host for request in overflow_handler.observed_requests):
        raise SystemExit("overflow single-worker smoke observed traffic outside its loopback endpoint")
    if len(overflow_chat_requests) != 1 or overflow_summary["status"] != "failed":
        raise SystemExit(
            "one worker must issue exactly one request for context overflow; "
            f"observed requests={len(overflow_chat_requests)}, result={overflow_summary}"
        )
    if overflow_summary["error_code"] != "provider_error":
        raise SystemExit(f"context overflow classification was not terminal: {overflow_summary}")

    rate_limit_handler = type(
        "RateLimitSingleWorkerFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "rate-limit-model",
            "fail_chat_status": 429,
            "observed_requests": [],
        },
    )
    rate_limit_server = ThreadingHTTPServer(("127.0.0.1", 0), rate_limit_handler)
    rate_limit_server.daemon_threads = True
    rate_limit_thread = threading.Thread(
        target=rate_limit_server.serve_forever,
        name="whf231-rate-limit-fake-provider",
        daemon=True,
    )
    rate_limit_thread.start()
    rate_limit_host = f"127.0.0.1:{rate_limit_server.server_port}"
    try:
        rate_limit_summary = asyncio.run(
            _execute_single_worker_failure_smoke(
                hermes_source,
                hermes_python,
                f"http://{rate_limit_host}/v1",
                model="rate-limit-model",
            )
        )
    finally:
        rate_limit_server.shutdown()
        rate_limit_server.server_close()
        rate_limit_thread.join(timeout=2)
    rate_limit_chat_requests = [
        request for request in rate_limit_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    if any(request["host"] != rate_limit_host for request in rate_limit_handler.observed_requests):
        raise SystemExit("rate-limit single-worker smoke observed traffic outside its loopback endpoint")
    if (
        len(rate_limit_chat_requests) != 1
        or rate_limit_summary["status"] != "failed"
        or rate_limit_summary["error_code"] != "provider_retryable_error"
    ):
        raise SystemExit(
            "one worker must propagate a retryable 429 for Woobe to decide the next attempt; "
            f"observed requests={len(rate_limit_chat_requests)}, result={rate_limit_summary}"
        )

    timeout_handler = type(
        "TimeoutSingleWorkerFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "timeout-model",
            "delay_chat_seconds": 2.0,
            "observed_requests": [],
        },
    )
    timeout_server = ThreadingHTTPServer(("127.0.0.1", 0), timeout_handler)
    timeout_server.daemon_threads = True
    timeout_thread = threading.Thread(
        target=timeout_server.serve_forever,
        name="whf231-timeout-fake-provider",
        daemon=True,
    )
    timeout_thread.start()
    timeout_host = f"127.0.0.1:{timeout_server.server_port}"
    try:
        timeout_summary = asyncio.run(
            _execute_single_worker_failure_smoke(
                hermes_source,
                hermes_python,
                f"http://{timeout_host}/v1",
                model="timeout-model",
                timeout_seconds=0.25,
            )
        )
    finally:
        timeout_server.shutdown()
        timeout_server.server_close()
        timeout_thread.join(timeout=2)
    timeout_chat_requests = [
        request for request in timeout_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    if any(request["host"] != timeout_host for request in timeout_handler.observed_requests):
        raise SystemExit("timeout single-worker smoke observed traffic outside its loopback endpoint")
    if (
        len(timeout_chat_requests) != 1
        or timeout_summary["status"] != "failed"
        or timeout_summary["error_code"] != "provider_retryable_error"
    ):
        raise SystemExit(
            "one worker must propagate a timeout for Woobe to decide the next attempt; "
            f"observed requests={len(timeout_chat_requests)}, result={timeout_summary}"
        )

    partial_handler = type(
        "PartialStreamFailureFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "partial-model",
            "partial_stream_failure": True,
            "observed_requests": [],
        },
    )
    partial_server = ThreadingHTTPServer(("127.0.0.1", 0), partial_handler)
    partial_server.daemon_threads = True
    partial_thread = threading.Thread(
        target=partial_server.serve_forever,
        name="whf231-partial-fake-provider",
        daemon=True,
    )
    partial_thread.start()
    partial_host = f"127.0.0.1:{partial_server.server_port}"
    try:
        partial_summary = asyncio.run(
            _execute_single_worker_failure_smoke(
                hermes_source,
                hermes_python,
                f"http://{partial_host}/v1",
                model="partial-model",
            )
        )
    finally:
        partial_server.shutdown()
        partial_server.server_close()
        partial_thread.join(timeout=2)
    partial_chat_requests = [
        request for request in partial_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    if any(request["host"] != partial_host for request in partial_handler.observed_requests):
        raise SystemExit("partial-stream smoke observed traffic outside its loopback endpoint")
    if (
        len(partial_chat_requests) != 1
        or partial_summary["status"] != "failed"
        or "assistant.delta" not in partial_summary["event_names"]
        or partial_summary["delta_text"] != partial_handler.partial_stream_text
    ):
        raise SystemExit(
            "partial streaming failure must deliver prior deltas once and never reissue; "
            f"observed requests={len(partial_chat_requests)}, result={partial_summary}"
        )

    connection_drop_handler = type(
        "ConnectionDropSingleWorkerFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "connection-drop-model",
            "drop_chat_connection": True,
            "observed_requests": [],
        },
    )
    connection_drop_server = ThreadingHTTPServer(("127.0.0.1", 0), connection_drop_handler)
    connection_drop_server.daemon_threads = True
    connection_drop_thread = threading.Thread(
        target=connection_drop_server.serve_forever,
        name="whf231-connection-drop-fake-provider",
        daemon=True,
    )
    connection_drop_thread.start()
    connection_drop_host = f"127.0.0.1:{connection_drop_server.server_port}"
    try:
        connection_drop_summary = asyncio.run(
            _execute_single_worker_failure_smoke(
                hermes_source,
                hermes_python,
                f"http://{connection_drop_host}/v1",
                model="connection-drop-model",
            )
        )
    finally:
        connection_drop_server.shutdown()
        connection_drop_server.server_close()
        connection_drop_thread.join(timeout=2)
    connection_drop_chat_requests = [
        request
        for request in connection_drop_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    if any(request["host"] != connection_drop_host for request in connection_drop_handler.observed_requests):
        raise SystemExit("connection-drop smoke observed traffic outside its loopback endpoint")
    if len(connection_drop_chat_requests) != 1:
        raise SystemExit(
            "one worker must issue exactly one provider request after a connection drop; "
            f"observed {len(connection_drop_chat_requests)} at {connection_drop_host}"
        )
    if (
        connection_drop_summary["status"] != "failed"
        or connection_drop_summary["error_code"] != "provider_retryable_error"
    ):
        raise SystemExit(f"connection drop did not preserve the typed retryable worker failure: {connection_drop_summary}")
    if connection_drop_chat_requests[0]["stream"] is not True:
        raise SystemExit("the connection-drop path unexpectedly disabled streaming")

    primary_handler = type(
        "PrimaryRetryFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "primary-model",
            "fail_chat_status": 429,
            "observed_requests": [],
        },
    )
    fallback_handler = type(
        "ApprovedFallbackFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "fallback-model",
            "completion_text": "Hermes approved fallback passed.",
            "observed_requests": [],
        },
    )
    primary_server = ThreadingHTTPServer(("127.0.0.1", 0), primary_handler)
    fallback_server = ThreadingHTTPServer(("127.0.0.1", 0), fallback_handler)
    primary_server.daemon_threads = True
    fallback_server.daemon_threads = True
    primary_thread = threading.Thread(
        target=primary_server.serve_forever,
        name="whf231-primary-fake-provider",
        daemon=True,
    )
    fallback_thread = threading.Thread(
        target=fallback_server.serve_forever,
        name="whf231-fallback-fake-provider",
        daemon=True,
    )
    primary_thread.start()
    fallback_thread.start()
    primary_port = primary_server.server_port
    fallback_port = fallback_server.server_port
    primary_endpoint = f"http://127.0.0.1:{primary_port}/v1"
    fallback_endpoint = f"http://127.0.0.1:{fallback_port}/v1"
    try:
        fallback_summary = asyncio.run(
            _execute_provider_fallback_smoke(
                hermes_source,
                hermes_python,
                primary_endpoint,
                fallback_endpoint,
            )
        )
    finally:
        primary_server.shutdown()
        fallback_server.shutdown()
        primary_server.server_close()
        fallback_server.server_close()
        primary_thread.join(timeout=2)
        fallback_thread.join(timeout=2)

    primary_requests = primary_handler.observed_requests
    fallback_requests = fallback_handler.observed_requests
    primary_chat = [
        request
        for request in primary_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    fallback_chat = [
        request
        for request in fallback_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    primary_host = f"127.0.0.1:{primary_port}"
    fallback_host = f"127.0.0.1:{fallback_port}"
    all_provider_requests = [*primary_requests, *fallback_requests]
    if any(
        request["host"] not in {primary_host, fallback_host}
        for request in all_provider_requests
    ):
        raise SystemExit("provider fallback smoke observed traffic outside its two fake loopback endpoints")
    if len(primary_chat) != 2 or len(fallback_chat) != 1:
        raise SystemExit(
            "Hermes internal retry leaked through its one-attempt config; expected exactly two primary adapter attempts and one fallback request; observed="
            + json.dumps(
                {
                    "primary_chat_requests": len(primary_chat),
                    "fallback_chat_requests": len(fallback_chat),
                    "fallback_calls": fallback_summary.get("calls"),
                    "hosts": [primary_host, fallback_host],
                },
                separators=(",", ":"),
            )
        )
    key_hashes = {
        key: hashlib.sha256(f"Bearer {key}".encode("utf-8")).hexdigest()
        for key in (
            "synthetic-primary-provider-key",
            "synthetic-fallback-provider-key",
        )
    }
    if any(
        request["authorization_sha256"] != key_hashes["synthetic-primary-provider-key"]
        for request in primary_chat
    ) or any(
        request["authorization_sha256"] != key_hashes["synthetic-fallback-provider-key"]
        for request in fallback_chat
    ):
        raise SystemExit("provider fallback smoke did not bind each synthetic key to its frozen endpoint")
    if (
        fallback_summary["output"] != "Hermes approved fallback passed."
        or fallback_summary["fallback_used"] is not True
    ):
        raise SystemExit(f"Hermes adapter fallback smoke failed: {fallback_summary}")
    if [call["call_index"] for call in fallback_summary["calls"]] != [1, 2, 3]:
        raise SystemExit(f"fallback attempts were not individually metered: {fallback_summary}")
    if [call["status"] for call in fallback_summary["calls"]] != [
        "error",
        "error",
        "success",
    ]:
        raise SystemExit(f"unexpected fallback attempt statuses: {fallback_summary}")
    if [call["model"] for call in fallback_summary["calls"]] != [
        "primary-model",
        "primary-model",
        "fallback-model",
    ]:
        raise SystemExit(f"provider/model usage attribution is incorrect: {fallback_summary}")
    if [call["provider"] for call in fallback_summary["calls"]] != [
        "openai_compatible",
        "openai_compatible",
        "openai_compatible",
    ]:
        raise SystemExit(f"Woobe provider attribution was replaced by Hermes transport: {fallback_summary}")
    if [call["model_spec_hash"] for call in fallback_summary["calls"]] != [
        fallback_summary["expected_model_spec_hashes"]["primary"],
        fallback_summary["expected_model_spec_hashes"]["primary"],
        fallback_summary["expected_model_spec_hashes"]["fallback"],
    ]:
        raise SystemExit(f"per-attempt ModelSpec hash attribution is incorrect: {fallback_summary}")
    if any(
        call["engine_revision"] != HERMES_PIN
        or call["engine_id"] != "hermes"
        for call in fallback_summary["calls"]
    ):
        raise SystemExit(f"engine revision was not metered per attempt: {fallback_summary}")

    connection_primary_handler = type(
        "ConnectionDropPrimaryFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "primary-model",
            "drop_chat_connection": True,
            "observed_requests": [],
        },
    )
    connection_fallback_handler = type(
        "ConnectionDropApprovedFallbackFakeProviderHandler",
        (FakeProviderHandler,),
        {
            "expected_model": "fallback-model",
            "completion_text": "Hermes connection-drop fallback passed.",
            "observed_requests": [],
        },
    )
    connection_primary_server = ThreadingHTTPServer(("127.0.0.1", 0), connection_primary_handler)
    connection_fallback_server = ThreadingHTTPServer(("127.0.0.1", 0), connection_fallback_handler)
    connection_primary_server.daemon_threads = True
    connection_fallback_server.daemon_threads = True
    connection_primary_thread = threading.Thread(
        target=connection_primary_server.serve_forever,
        name="whf231-connection-primary-provider",
        daemon=True,
    )
    connection_fallback_thread = threading.Thread(
        target=connection_fallback_server.serve_forever,
        name="whf231-connection-fallback-provider",
        daemon=True,
    )
    connection_primary_thread.start()
    connection_fallback_thread.start()
    connection_primary_host = f"127.0.0.1:{connection_primary_server.server_port}"
    connection_fallback_host = f"127.0.0.1:{connection_fallback_server.server_port}"
    try:
        connection_fallback_summary = asyncio.run(
            _execute_provider_fallback_smoke(
                hermes_source,
                hermes_python,
                f"http://{connection_primary_host}/v1",
                f"http://{connection_fallback_host}/v1",
            )
        )
    finally:
        connection_primary_server.shutdown()
        connection_fallback_server.shutdown()
        connection_primary_server.server_close()
        connection_fallback_server.server_close()
        connection_primary_thread.join(timeout=2)
        connection_fallback_thread.join(timeout=2)
    connection_primary_chat = [
        request
        for request in connection_primary_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    connection_fallback_chat = [
        request
        for request in connection_fallback_handler.observed_requests
        if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    observed_connection_hosts = {
        request["host"]
        for request in [*connection_primary_handler.observed_requests, *connection_fallback_handler.observed_requests]
    }
    if not observed_connection_hosts <= {connection_primary_host, connection_fallback_host}:
        raise SystemExit("connection fallback smoke observed traffic outside its two loopback endpoints")
    if len(connection_primary_chat) != 2 or len(connection_fallback_chat) != 1:
        raise SystemExit(
            "connection-drop fallback must use one completion POST in each of two primary workers and one fallback worker; "
            f"observed primary={len(connection_primary_chat)}, fallback={len(connection_fallback_chat)}"
        )
    if (
        connection_fallback_summary["output"] != "Hermes connection-drop fallback passed."
        or connection_fallback_summary["fallback_used"] is not True
        or [call["call_index"] for call in connection_fallback_summary["calls"]] != [1, 2, 3]
        or [call["status"] for call in connection_fallback_summary["calls"]] != ["error", "error", "success"]
    ):
        raise SystemExit(f"Woobe did not retain retry and fallback ownership after a connection drop: {connection_fallback_summary}")
    summary.pop("error_codes")
    print(json.dumps({
        "hermes_commit": HERMES_PIN,
        "fake_provider_host": expected_host,
        "chat_completion_requests": len(chat_requests),
        "local_http_requests": [
            {"method": request["method"], "path": request["path"], "host": request["host"]}
            for request in requests
        ],
        "provider_retry_fallback_smoke": {
            "primary_fake_host": primary_host,
            "primary_chat_attempts": len(primary_chat),
            "fallback_fake_host": fallback_host,
            "fallback_chat_attempts": len(fallback_chat),
            "fallback_result": fallback_summary,
        },
        "connection_drop_woobe_fallback_smoke": {
            "primary_fake_host": connection_primary_host,
            "primary_chat_attempts": len(connection_primary_chat),
            "fallback_fake_host": connection_fallback_host,
            "fallback_chat_attempts": len(connection_fallback_chat),
            "fallback_used": connection_fallback_summary["fallback_used"],
            "metered_call_indexes": [call["call_index"] for call in connection_fallback_summary["calls"]],
        },
        "structured_output_repair_smoke": {
            "fake_host": structured_host,
            "chat_completion_requests": len(structured_chat_requests),
            "result": structured_summary,
        },
        "one_request_per_worker_smoke": {
            "five_xx_fake_host": five_xx_host,
            "five_xx_chat_requests": len(five_xx_chat_requests),
            "five_xx_result": five_xx_summary,
            "connection_drop_fake_host": connection_drop_host,
            "connection_drop_chat_requests": len(connection_drop_chat_requests),
            "connection_drop_result": connection_drop_summary,
            "billing_402_fake_host": billing_402_host,
            "billing_402_chat_requests": len(billing_402_chat_requests),
            "billing_402_result": billing_402_summary,
            "overflow_fake_host": overflow_host,
            "overflow_chat_requests": len(overflow_chat_requests),
            "overflow_result": overflow_summary,
            "rate_limit_fake_host": rate_limit_host,
            "rate_limit_chat_requests": len(rate_limit_chat_requests),
            "rate_limit_result": rate_limit_summary,
            "timeout_fake_host": timeout_host,
            "timeout_chat_requests": len(timeout_chat_requests),
            "timeout_result": timeout_summary,
            "partial_stream_fake_host": partial_host,
            "partial_stream_chat_requests": len(partial_chat_requests),
            "partial_stream_result": partial_summary,
            "stream_options_rejected_if_present": True,
            "stream_options_sent": False,
        },
        **summary,
    }, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
