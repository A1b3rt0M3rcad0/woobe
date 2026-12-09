"""Adapter from Woobe's existing run boundary to the pinned Hermes loop.

This bridge is opt-in, one turn per isolated process, and uses only the public
``run_agent.AIAgent.run_conversation`` entry point verified by WHF-004. Woobe
continues to own Run identity, persistence, terminal state and canonical stream
events; Hermes owns only the conversational loop for this invocation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from typing import Any, Protocol
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from modules.agent.application.interfaces.engine_registry import (
    HERMES_ENGINE_ID,
    build_engine_registry,
)
from modules.agent.application.interfaces.execution import (
    InstrumentedExecution,
    InstrumentedExecutionError,
)
from modules.agent.application.interfaces.execution_context import (
    RequestExecutionContext,
    current_execution,
)
from modules.agent.application.interfaces.execution_strategy import ExecutionStrategyRequest
from modules.agent.application.interfaces.model_compatibility import (
    ModelExecutionCompatibilityResolver,
    RuntimeCompatibilityRequest,
)
from modules.agent.domain.model_spec import ModelModalities, ModelSpec, model_spec_hash
from modules.agent.infra.execution.capabilities.preparation import (
    IncompatibleEngineModelError,
    _primary_model_spec,
)
from modules.agent.infra.execution.hermes_worker_poc.profile_materializer import (
    HermesMaterializedProfile,
    HermesProfileError,
    HermesProfileMaterializer,
)
from modules.agent.infra.execution.hermes_worker_poc.protocol import (
    HermesConversationMessage,
    HermesExecutionEnvelope,
    HermesExecutionEvent,
    HermesExecutionResult,
    HermesProtocolError,
)
from modules.agent.infra.execution.hermes_worker_poc.runner import (
    EventCallback,
    HermesProcessRunner,
    HermesWorkerCancelled,
    HermesWorkerError,
    HermesWorkerTimeout,
)
from modules.agent.infra.execution.runtime_streaming import (
    current_runtime_stream,
    emit_runtime_event,
)


class HermesRunner(Protocol):
    async def execute(
        self,
        envelope: HermesExecutionEnvelope,
        *,
        provider_api_key: str,
        on_event: EventCallback | None = None,
        profile: HermesMaterializedProfile | None = None,
    ) -> HermesExecutionResult: ...


class HermesAgentLoopUnsupportedError(NotImplementedError):
    """A pinned Hermes turn requires a capability that this adapter does not bind."""


def _reject_enabled_skill_bindings(runtime_config: Mapping[str, Any]) -> None:
    raw_skills = runtime_config.get("skills")
    if raw_skills is None:
        return
    if not isinstance(raw_skills, Mapping) or set(raw_skills) - {"bindings", "snapshots"}:
        raise HermesAgentLoopUnsupportedError(
            "invalid Skill bindings are unsupported by the Hermes Agent Loop"
        )
    raw_bindings = raw_skills.get("bindings", [])
    if not isinstance(raw_bindings, (list, tuple)):
        raise HermesAgentLoopUnsupportedError(
            "invalid Skill bindings are unsupported by the Hermes Agent Loop"
        )
    for binding in raw_bindings:
        if (
            not isinstance(binding, Mapping)
            or set(binding) - {"skill_id", "skill_version_id", "enabled"}
            or binding.get("enabled", True) is not False
        ):
            raise HermesAgentLoopUnsupportedError(
                "enabled Skills are not supported by the Hermes Agent Loop yet"
            )


def _provider_name(value: object) -> str:
    provider = getattr(value, "value", value)
    return provider.strip().lower() if isinstance(provider, str) else ""


def _message_text(message: object) -> str:
    content = getattr(message, "content", None)
    if not isinstance(content, str):
        raise HermesProtocolError("Hermes bridge supports text conversation messages only")
    return content


def _request_messages(
    request: ExecutionStrategyRequest,
) -> tuple[str, tuple[HermesConversationMessage, ...]]:
    if not request.messages or not isinstance(request.messages[-1], HumanMessage):
        raise HermesProtocolError("Hermes bridge requires the current user message to be last")
    current_user_index = len(request.messages) - 1

    system_prompt = getattr(request.agent, "system_prompt", "") or ""
    if not isinstance(system_prompt, str):
        raise HermesProtocolError("Agent system instructions must be text")
    for message in request.messages:
        if isinstance(message, SystemMessage):
            if _message_text(message) != system_prompt:
                raise HermesProtocolError("unmapped system context is unsupported by Hermes")
        elif isinstance(message, ToolMessage) or getattr(message, "tool_calls", None):
            raise HermesProtocolError("Tool conversation history is unsupported by Hermes")
        elif not isinstance(message, (HumanMessage, AIMessage)):
            raise HermesProtocolError("unrecognized conversation role is unsupported by Hermes")

    prompt = _message_text(request.messages[current_user_index])
    if not prompt.strip():
        raise HermesProtocolError("Hermes bridge requires a non-empty user message")

    history: list[HermesConversationMessage] = []
    for message in request.messages[:current_user_index]:
        if isinstance(message, HumanMessage):
            history.append(HermesConversationMessage("user", _message_text(message)))
        elif isinstance(message, AIMessage):
            history.append(HermesConversationMessage("assistant", _message_text(message)))
    return prompt, tuple(history)


def _scope_identity(
    request: ExecutionStrategyRequest,
    context: RequestExecutionContext | None,
) -> tuple[str, str, str]:
    agent = request.agent
    request_id = str(
        (context.run_id if context else None)
        or (context.trace_id if context else None)
        or uuid4()
    )
    scope_id = str(
        (context.session_id if context else None)
        or (context.run_id if context else None)
        or (context.trace_id if context else None)
        or getattr(agent, "id", None)
        or request_id
    )
    release_id = str(
        (context.agent_release_id if context else None)
        or getattr(agent, "id", None)
        or scope_id
    )
    return request_id, scope_id, release_id


def _usage_record(
    *,
    call_id: str,
    provider: str,
    model_name: str,
    model_spec: ModelSpec,
    started_at: str,
    ended_at: str,
    latency_ms: int,
    status: str,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "call_id": call_id,
        "call_index": 1,
        "phase": "final_response_generation",
        "status": status,
        "error": error,
        "started_at": started_at,
        "ended_at": ended_at,
        "occurred_at": ended_at,
        "latency_ms": latency_ms,
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "cost_usd": None,
        "cost_status": "unknown_tokens",
        "cost_reason": "Hermes bridge protocol does not expose provider usage yet",
        "usage_complete": False,
        "provider": provider,
        "model": model_name,
        "model_type": model_spec.model_type,
        "model_operations": sorted(model_spec.operations),
        "model_spec_hash": model_spec_hash(model_spec),
        "context_snapshot": None,
    }


class HermesAgentLoopAdapter:
    """Execute one pinned Hermes turn through Woobe's existing Agent runtime."""

    __slots__ = (
        "_runner",
        "_deadline_seconds",
        "_environment",
        "_profile_storage_root",
    )

    def __init__(
        self,
        *,
        runner: HermesRunner,
        deadline_seconds: float = 120.0,
        environment: str = "staging",
        profile_storage_root: str | Path | None = None,
    ) -> None:
        if environment not in {"draft", "staging"}:
            raise ValueError("Hermes loop adapter is limited to draft/staging")
        self._runner = runner
        self._deadline_seconds = deadline_seconds
        self._environment = environment
        self._profile_storage_root = profile_storage_root

    def _resolve_bindings(
        self,
        request: ExecutionStrategyRequest,
    ) -> tuple[
        Any,
        ModelSpec,
        str,
        str,
        str,
        str,
        str,
        tuple[HermesConversationMessage, ...],
        str,
        str,
    ]:
        settings = request.agent.settings
        settings = settings if isinstance(settings, Mapping) else {}
        raw_runtime_config = settings.get("runtime_config")
        runtime_config = dict(raw_runtime_config) if isinstance(raw_runtime_config, Mapping) else {}
        engine = build_engine_registry().resolve_runtime_config(runtime_config)
        if engine.engine_id != HERMES_ENGINE_ID:
            raise ValueError("Hermes adapter requires an explicit pinned Hermes engine")
        _reject_enabled_skill_bindings(runtime_config)

        provider = _provider_name(request.agent.provider)
        model_name = getattr(request.agent, "model", None)
        if provider != "openai" or not isinstance(model_name, str) or not model_name.strip():
            raise HermesProtocolError("Hermes Agent Loop supports only an OpenAI-compatible model")
        base_url = request.base_url
        if base_url is None:
            raise HermesProtocolError("Hermes Agent Loop requires an explicit loopback provider endpoint")
        if request.json_enabled:
            raise HermesAgentLoopUnsupportedError("structured output is not supported by the Hermes Agent Loop yet")

        model_spec = _primary_model_spec(request, provider=provider)
        report = ModelExecutionCompatibilityResolver().resolve(
            RuntimeCompatibilityRequest(
                model=model_spec,
                execution=engine.compatibility,
                required_input_modalities=frozenset({ModelModalities.TEXT}),
                required_output_modalities=frozenset({ModelModalities.TEXT}),
            )
        )
        if not report.compatible:
            codes = ", ".join(issue.code for issue in report.errors)
            raise IncompatibleEngineModelError(
                "Selected Hermes engine is incompatible with Agent ModelSpec"
                + (f": {codes}" if codes else "")
            )

        context = current_execution.get()
        if (
            request.has_tools
            or bool(request.agent_tools)
            or bool(request.tool_name_to_id)
            or request.knowledge_retrieve is not None
            or (
                request.knowledge_strategy is not None
                and getattr(request.knowledge_strategy, "name", "none") not in {"none", "disabled"}
            )
        ):
            raise HermesAgentLoopUnsupportedError("Tools and Knowledge are not supported by the Hermes Agent Loop yet")
        if context is not None and any(
            (
                context.external_context_snapshot,
                context.model_external_context,
                context.prepared_rag,
                context.skill_context,
                context.active_tool_definitions,
                context.prepared_tools,
            )
        ):
            raise HermesAgentLoopUnsupportedError("External Context, Skills and Tools are not supported by the Hermes Agent Loop yet")

        prompt, history = _request_messages(request)
        request_id, scope_id, release_id = _scope_identity(request, context)
        return (
            engine,
            model_spec,
            provider,
            model_name,
            prompt,
            request_id,
            scope_id,
            history,
            release_id,
            base_url,
        )

    async def execute(self, request: ExecutionStrategyRequest) -> InstrumentedExecution:
        (
            engine,
            model_spec,
            provider,
            model_name,
            prompt,
            request_id,
            scope_id,
            history,
            release_id,
            base_url,
        ) = self._resolve_bindings(request)
        agent = request.agent
        project_id = getattr(agent, "project_id", None)
        agent_id = getattr(agent, "id", None)
        credential_handle = getattr(agent, "provider_credential_id", None)
        if project_id is None or agent_id is None or credential_handle is None:
            raise HermesProtocolError("Hermes Agent Loop requires Project, Agent and credential references")

        envelope = HermesExecutionEnvelope(
            request_id=request_id,
            scope_id=scope_id,
            provider=provider,
            model=model_name,
            base_url=base_url,
            prompt=prompt,
            deadline_seconds=self._deadline_seconds,
            conversation_history=history,
        )
        model_snapshot = {
            "project_id": project_id,
            "agent_id": agent_id,
            "provider": provider,
            "model": model_name,
            "base_url": base_url,
            "name": getattr(agent, "name", ""),
            "description": getattr(agent, "description", ""),
            "behavior_spec": getattr(agent, "behavior_spec", None),
            "system_prompt": getattr(agent, "system_prompt", "") or "",
            "provider_credential_id": str(credential_handle),
        }
        started = time.monotonic()
        started_at = datetime.now(UTC).isoformat()
        call_id = str(uuid4())

        async def on_event(event: HermesExecutionEvent) -> None:
            if event.name == "worker.started":
                return
            if event.name != "assistant.delta":
                raise HermesProtocolError("Hermes worker emitted an unsupported event")
            content = event.data.get("text")
            if not isinstance(content, str) or not content:
                raise HermesProtocolError("Hermes worker emitted an invalid assistant delta")
            await emit_runtime_event(
                "token",
                content=content,
                visibility="assistant",
                channel="final",
                phase="response_generation",
                provider=provider,
                model=model_name,
            )
            stream = current_runtime_stream.get()
            if stream is not None:
                stream.mark_first_token(provider=provider, model=model_name)

        try:
            with TemporaryDirectory(
                prefix="woobe-hermes-profile-",
                dir=self._profile_storage_root,
            ) as profile_root:
                profile = HermesProfileMaterializer(profile_root).materialize(
                    model_snapshot,
                    release_id=release_id,
                    scope_id=scope_id,
                    environment=self._environment,
                    credential_handle=str(credential_handle),
                    engine_revision=engine.revision,
                )
                result = await self._runner.execute(
                    envelope,
                    provider_api_key=request.api_key,
                    on_event=on_event,
                    profile=profile,
                )
        except HermesWorkerCancelled as exc:
            raise asyncio.CancelledError("Hermes worker was cancelled") from exc
        except (
            HermesWorkerTimeout,
            HermesWorkerError,
            HermesProtocolError,
            HermesProfileError,
        ) as exc:
            ended_at = datetime.now(UTC).isoformat()
            latency_ms = round((time.monotonic() - started) * 1000)
            error_code = (
                "HERMES_WORKER_TIMEOUT"
                if isinstance(exc, HermesWorkerTimeout)
                else "HERMES_WORKER_FAILED"
            )
            call = _usage_record(
                call_id=call_id,
                provider=provider,
                model_name=model_name,
                model_spec=model_spec,
                started_at=started_at,
                ended_at=ended_at,
                latency_ms=latency_ms,
                status="error",
                error=error_code,
            )
            raise InstrumentedExecutionError(
                "Hermes Agent Loop failed",
                llm_calls=[call],
                timeline=[{"kind": "llm", "occurred_at": ended_at, "payload": call}],
                failure_context={"code": error_code, "provider": provider, "model": model_name},
            ) from exc

        if (
            result.request_id != envelope.request_id
            or result.scope_id != envelope.scope_id
            or result.status != "completed"
            or not result.output.strip()
        ):
            ended_at = datetime.now(UTC).isoformat()
            latency_ms = round((time.monotonic() - started) * 1000)
            code = result.error_code or "HERMES_EMPTY_OUTPUT"
            call = _usage_record(
                call_id=call_id,
                provider=provider,
                model_name=model_name,
                model_spec=model_spec,
                started_at=started_at,
                ended_at=ended_at,
                latency_ms=latency_ms,
                status="error",
                error=code,
            )
            raise InstrumentedExecutionError(
                "Hermes Agent Loop did not produce a completed response",
                llm_calls=[call],
                timeline=[{"kind": "llm", "occurred_at": ended_at, "payload": call}],
                failure_context={"code": "HERMES_WORKER_FAILED", "provider": provider, "model": model_name},
            )

        ended_at = datetime.now(UTC).isoformat()
        latency_ms = round((time.monotonic() - started) * 1000)
        call = _usage_record(
            call_id=call_id,
            provider=provider,
            model_name=model_name,
            model_spec=model_spec,
            started_at=started_at,
            ended_at=ended_at,
            latency_ms=latency_ms,
            status="success",
        )
        call["cost_reason"] = "Hermes bridge protocol does not expose provider usage yet"
        return InstrumentedExecution(
            result=AIMessage(
                content=result.output,
                response_metadata={"finish_reason": "stop", "engine_id": HERMES_ENGINE_ID},
            ),
            llm_calls=[call],
            timeline=[{"kind": "llm", "occurred_at": ended_at, "payload": call}],
        )


def build_hermes_agent_loop_adapter_from_environment() -> HermesAgentLoopAdapter | None:
    """Build the opt-in adapter only when both pinned runtime paths are configured."""

    import os

    hermes_source = os.environ.get("WOOBE_HERMES_SOURCE_DIR")
    hermes_python = os.environ.get("WOOBE_HERMES_PYTHON")
    if not hermes_source and not hermes_python:
        return None
    if not hermes_source or not hermes_python:
        raise ValueError("Hermes runtime requires WOOBE_HERMES_SOURCE_DIR and WOOBE_HERMES_PYTHON")
    return HermesAgentLoopAdapter(
        runner=HermesProcessRunner(
            python_executable=hermes_python,
            hermes_source=hermes_source,
        )
    )


__all__ = [
    "HermesAgentLoopAdapter",
    "HermesAgentLoopUnsupportedError",
    "build_hermes_agent_loop_adapter_from_environment",
]
