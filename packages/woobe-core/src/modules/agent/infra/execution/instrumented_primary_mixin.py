from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast
from uuid import uuid4

from modules.agent.application.execution_strategy_config import (
    execution_strategy_from_runtime_config,
)
from modules.agent.application.interfaces.context_manager import (
    ContextManager,
    context_manager_key_from_runtime_config,
)
from modules.agent.application.interfaces.embedding_errors import EmbeddingProviderError
from modules.agent.application.interfaces.execution import (
    InstrumentedExecution,
    InstrumentedExecutionError,
)
from modules.agent.application.interfaces.execution_context import (
    current_execution,
    new_execution_context,
    utc_now,
)
from modules.agent.application.interfaces.execution_strategy import (
    ExecutionStrategyRequest,
    ExecutionStrategyResolver,
)
from modules.agent.application.interfaces.knowledge import KnowledgeStrategyResolver
from modules.agent.application.knowledge_strategy_config import (
    knowledge_strategy_from_runtime_config,
)
from modules.agent.application.runtime_output_validation import (
    ensure_model_result_has_public_output,
)
from modules.agent.application.tool_converter import MCP_PROVIDER_ROUTE_SEPARATOR
from modules.agent.domain.events import AgentExecutionFailedV1
from modules.agent.infra.database.runtime_transaction_runner import (
    AgentRuntimeTransactionRunner,
)
from modules.agent.infra.execution.execution_instrumentation import aggregate_usage
from modules.agent.infra.execution.rag.runtime_adapter import RAGRuntimeAdapter
from modules.agent.infra.execution.runtime_streaming import current_runtime_stream

logger = logging.getLogger(__name__)


class _PrimaryExecutionSuper(Protocol):
    async def execute(self, input_dto: Any) -> Any: ...
    async def _prepare(self, input_dto: Any) -> Any: ...


class _PrimaryExecutionHost(Protocol):
    _llm_factory: Any
    _rag_runtime: Any
    _transactions: AgentRuntimeTransactionRunner
    _context_manager: ContextManager | None
    _execution_strategy_resolver: ExecutionStrategyResolver | None
    _knowledge_strategy_resolver: KnowledgeStrategyResolver | None
    async def _execute_single_tool(self, tool_call: dict, tool_id: str) -> dict: ...
    def _clean_json_answer(self, answer: str) -> str: ...


def _tool_runtime_output(payload: dict[str, Any]) -> dict[str, Any]:
    output = payload.get("output")
    if not isinstance(output, dict):
        return {}
    nested = output.get("output")
    return nested if isinstance(nested, dict) else output


def _copy_http_route_metadata(payload: dict[str, Any]) -> None:
    runtime_output = _tool_runtime_output(payload)
    for key in (
        "http_route_id",
        "http_operation_id",
        "http_method",
        "tool_contract_hash",
    ):
        value = runtime_output.get(key)
        if value is not None:
            payload[key] = value


class InstrumentedPrimaryExecutionMixin:
    _context_manager: ContextManager | None = None
    _execution_strategy_resolver: ExecutionStrategyResolver | None = None
    _knowledge_strategy_resolver: KnowledgeStrategyResolver | None = None
    _rag_runtime: RAGRuntimeAdapter | None = None

    def configure_rag_runtime(self, adapter: RAGRuntimeAdapter) -> None:
        self._rag_runtime = adapter

    def configure_context_manager(self, manager: ContextManager) -> None:
        self._context_manager = manager

    def configure_context_assembler(self, assembler: ContextManager) -> None:
        """Legacy composition alias; new code uses configure_context_manager."""
        self.configure_context_manager(assembler)

    @property
    def _context_assembler(self) -> ContextManager | None:
        """Legacy runtime alias for tests/hosts migrating to ContextManager."""
        return self._context_manager

    @_context_assembler.setter
    def _context_assembler(self, value: ContextManager | None) -> None:
        self._context_manager = value

    def configure_execution_strategy_resolver(
        self,
        resolver: ExecutionStrategyResolver,
    ) -> None:
        self._execution_strategy_resolver = resolver

    def configure_knowledge_strategy_resolver(
        self,
        resolver: KnowledgeStrategyResolver,
    ) -> None:
        self._knowledge_strategy_resolver = resolver

    async def execute(self, input_dto: Any) -> Any:
        metadata = input_dto.metadata if isinstance(input_dto.metadata, dict) else {}
        existing_context = current_execution.get()
        token = None
        if existing_context is None:
            token = current_execution.set(
                new_execution_context(
                    metadata.get("server_received_at"),
                    metadata.get("client_sent_at"),
                )
            )
        elif existing_context.client_sent_at is None:
            existing_context.client_sent_at = metadata.get("client_sent_at")

        parent = cast(_PrimaryExecutionSuper, super())
        try:
            return await parent.execute(input_dto)
        except EmbeddingProviderError as exc:
            await self._persist_rag_embedding_failure(input_dto, exc)
            raise ValueError(f"RAG embedding failed: {exc}") from exc
        finally:
            if token is not None:
                current_execution.reset(token)

    async def _persist_rag_embedding_failure(
        self,
        input_dto: Any,
        exc: EmbeddingProviderError,
    ) -> None:
        host = cast(_PrimaryExecutionHost, self)
        context = current_execution.get()
        trace_id = context.trace_id if context and context.trace_id else uuid4()
        session_id = (
            context.session_id
            if context is not None and context.session_id is not None
            else getattr(input_dto, "session_id", None)
        )
        project_id = input_dto.project_id
        agent_id = input_dto.agent_id
        rag_metadata = dict(context.rag_metadata or {}) if context else {}
        failure_rag_metadata = getattr(exc, "rag_metadata", None)
        if isinstance(failure_rag_metadata, dict):
            rag_metadata.update(failure_rag_metadata)
            if context is not None:
                context.rag_metadata = dict(rag_metadata)

        if context:
            context.trace_id = trace_id
            context.project_id = project_id
            context.agent_id = agent_id
            context.session_id = session_id
            context.prepare_ended_at = context.prepare_ended_at or utc_now()

        stream = current_runtime_stream.get()
        if stream is not None and stream.trace_id is None:
            stream.bind_execution(
                trace_id=trace_id,
                session_id=session_id,
                project_id=project_id,
                agent_id=agent_id,
            )
            await stream.emit(
                "meta",
                trace_id=str(trace_id),
                session_id=str(session_id) if session_id else None,
                project_id=str(project_id),
                agent_id=str(agent_id),
            )

        payload = {
            "trace_id": str(trace_id),
            "project_id": str(project_id),
            "agent_id": str(agent_id),
            "session_id": str(session_id) if session_id else None,
            "provider": rag_metadata.get("embedding_provider"),
            "model": rag_metadata.get("embedding_model"),
            "provider_model_id": rag_metadata.get("embedding_provider_model_id"),
            "error": str(exc),
            "failure_phase": "rag_query_embedding",
            "upstream_status": exc.upstream_status,
            "upstream_error_code": exc.upstream_error_code,
            "embedding_error_category": exc.category,
            "embedding_retryable": exc.retryable,
            "execution_context": (
                context.execution_context
                if context and context.execution_context
                else getattr(input_dto, "execution_context", None)
            ),
            "agent_release_id": str(context.agent_release_id) if context and context.agent_release_id else None,
            "agent_release_version": context.agent_release_version if context else None,
            "execution_strategy": context.execution_strategy if context else None,
            "knowledge_strategy": context.knowledge_strategy if context else None,
            "context_manager": (
                {"name": context.context_manager_name}
                if context and context.context_manager_name
                else None
            ),
            "rag_metadata": rag_metadata or None,
            "runtime_scope": "failed_rag_prepare",
        }

        async def persist_failure(_repositories, outbox) -> None:
            await outbox.write(
                AgentExecutionFailedV1.create(
                    agent_id=agent_id,
                    session_id=session_id or trace_id,
                    payload=payload,
                )
            )

        try:
            await host._transactions.run(persist_failure)
        except Exception:
            logger.exception("Failed to persist RAG embedding failure telemetry")

    async def _prepare(self, input_dto: Any) -> Any:
        parent = cast(_PrimaryExecutionSuper, super())
        return await self._prepare_with_instrumentation(input_dto, parent._prepare)

    async def _prepare_with_instrumentation(
        self,
        input_dto: Any,
        prepare_operation: Callable[[Any], Awaitable[Any]],
    ) -> Any:
        context = current_execution.get()
        if context:
            context.prepare_started_at = utc_now()
        started = time.monotonic()
        try:
            prepared = await prepare_operation(input_dto)
            runtime_tool_selector = getattr(self, "_apply_runtime_tool_selection", None)
            if callable(runtime_tool_selector):
                prepared = await runtime_tool_selector(
                    prepared,
                    input_dto=input_dto,
                )
        except Exception:
            if context:
                context.prepare_ended_at = utc_now()
                context.prepare_latency_ms = round((time.monotonic() - started) * 1000)
            raise
        if context:
            context.prepare_ended_at = utc_now()
            context.prepare_latency_ms = round((time.monotonic() - started) * 1000)
            response_format = prepared[5]
            context.strict_json = bool(
                response_format.get("enabled", False)
                and response_format.get("type") == "json"
            )
            agent, session, trace_id = prepared[0], prepared[1], prepared[2]
            settings = getattr(agent, "settings", None)
            settings = settings if isinstance(settings, dict) else {}
            runtime_config = settings.get("runtime_config")
            manager_key = context_manager_key_from_runtime_config(runtime_config)
            context.execution_strategy = execution_strategy_from_runtime_config(
                runtime_config
            )
            context.knowledge_strategy = knowledge_strategy_from_runtime_config(
                runtime_config
            )
            context.context_manager_name = manager_key.name
            context.project_id = getattr(agent, "project_id", None)
            context.agent_id = getattr(agent, "id", None)
            context.session_id = getattr(session, "id", None) if session else None
            context.trace_id = trace_id

        stream = current_runtime_stream.get()
        if stream is not None:
            agent, session, trace_id = prepared[0], prepared[1], prepared[2]
            sources = prepared[10]
            if stream.trace_id is None:
                stream.bind_execution(
                    trace_id=trace_id,
                    session_id=session.id if session else None,
                    project_id=input_dto.project_id,
                    agent_id=agent.id,
                )
                await stream.emit(
                    "meta",
                    trace_id=str(trace_id),
                    session_id=str(session.id) if session else None,
                    project_id=str(input_dto.project_id),
                    agent_id=str(agent.id),
                )
            if sources:
                await stream.emit(
                    "sources",
                    sources=[source.model_dump() for source in sources],
                )
        return prepared

    async def _execute_llm(
        self,
        agent: Any,
        api_key: str,
        base_url: str | None,
        response_format: dict,
        json_enabled: bool,
        has_tools: bool,
        agent_tools: list[dict],
        tool_name_to_id: dict[str, str],
        messages: list,
    ) -> tuple[Any, list, bool, Any]:
        host = cast(_PrimaryExecutionHost, self)
        settings = getattr(agent, "settings", None)
        settings = settings if isinstance(settings, dict) else {}
        runtime_config = settings.get("runtime_config")
        strategy_name = execution_strategy_from_runtime_config(runtime_config)
        knowledge_strategy_name = knowledge_strategy_from_runtime_config(runtime_config)
        context = current_execution.get()
        if context:
            context.execution_strategy = strategy_name
            context.knowledge_strategy = knowledge_strategy_name

        resolver = host._execution_strategy_resolver
        if resolver is None:
            raise RuntimeError("Agent execution strategy resolver is not configured")
        strategy = resolver.resolve(strategy_name)

        knowledge_resolver = host._knowledge_strategy_resolver
        if knowledge_resolver is None:
            raise RuntimeError("Agent Knowledge Strategy resolver is not configured")
        knowledge_strategy = knowledge_resolver.resolve(knowledge_strategy_name)

        rag_runtime = getattr(host, "_rag_runtime", None)
        rag_binding = context.prepared_rag if context is not None else None

        async def retrieve_knowledge(query: str):
            if rag_runtime is None:
                raise RuntimeError("RAG runtime is not configured")
            if rag_binding is None:
                raise RuntimeError("RAG binding is not prepared")
            if context is not None:
                context.rag_metadata = dict(rag_binding.metadata)
            return await rag_runtime.retrieve(
                binding=rag_binding,
                query=query,
            )

        knowledge_retrieve = retrieve_knowledge if rag_binding is not None else None

        try:
            fallback_provider_binding_resolver = None
            if (
                getattr(agent, "fallback_provider", None)
                and getattr(agent, "fallback_model", None)
                and getattr(agent, "fallback_credential_id", None)
            ):
                resolver_method = getattr(
                    host,
                    "_resolve_fallback_provider_binding",
                    None,
                )
                if callable(resolver_method):
                    async def resolve_fallback_provider_binding():
                        return await resolver_method(agent)

                    fallback_provider_binding_resolver = (
                        resolve_fallback_provider_binding
                    )

            execution = await strategy.execute(
                ExecutionStrategyRequest(
                    llm_factory=host._llm_factory,
                    context_assembler=host._context_manager,
                    execute_single_tool=host._execute_single_tool,
                    clean_json_answer=host._clean_json_answer,
                    agent=agent,
                    api_key=api_key,
                    base_url=base_url,
                    response_format=response_format,
                    json_enabled=json_enabled,
                    has_tools=has_tools,
                    agent_tools=agent_tools,
                    tool_name_to_id=tool_name_to_id,
                    messages=messages,
                    knowledge_retrieve=knowledge_retrieve,
                    knowledge_strategy=knowledge_strategy,
                    resolve_fallback_provider_binding=(
                        fallback_provider_binding_resolver
                    ),
                )
            )
        except InstrumentedExecutionError as exc:
            context = current_execution.get()
            if context:
                context.execution = InstrumentedExecution(
                    result=None,
                    tool_calls=exc.tool_calls,
                    llm_calls=exc.llm_calls,
                    knowledge_calls=exc.knowledge_calls,
                    sources=exc.sources,
                    timeline=exc.timeline,
                    tool_wall_latency_ms=exc.tool_wall_latency_ms,
                    tool_call_duration_sum_ms=exc.tool_call_duration_sum_ms,
                    failure_context=exc.failure_context,
                )
            raise

        context = current_execution.get()
        if context and context.tool_metadata:
            snapshots = context.tool_snapshots or {}
            for item in execution.timeline:
                if item.get("kind") != "tool":
                    continue
                payload = item.get("payload")
                if not isinstance(payload, dict):
                    continue
                tool_name = payload.get("tool_name")
                route = tool_name_to_id.get(str(tool_name)) if tool_name else None
                tool_id = (
                    route.split(MCP_PROVIDER_ROUTE_SEPARATOR, 1)[0]
                    if route
                    else None
                )
                snapshot = snapshots.get(tool_id) if tool_id else None
                payload["tool_id"] = tool_id
                payload["tool_runtime_source"] = context.tool_metadata.get("source")
                _copy_http_route_metadata(payload)
                if snapshot and snapshot.get("snapshot_hash"):
                    payload["tool_snapshot_hash"] = snapshot["snapshot_hash"]

        if context:
            context.execution = execution
        if execution.suspension is not None:
            return None, execution.tool_calls, bool(execution.tool_calls), None
        ensure_model_result_has_public_output(execution.result)
        usage, _, _ = aggregate_usage(execution.llm_calls)
        execution.result.usage_metadata = {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "total_tokens": usage.total_tokens,
        }
        repaired = any(
            call.get("phase") == "json_repair"
            for call in execution.llm_calls
        )
        repair_latency = execution.llm_calls[-1].get("latency_ms") if repaired else None
        return execution.result, execution.tool_calls, bool(execution.tool_calls), repair_latency
