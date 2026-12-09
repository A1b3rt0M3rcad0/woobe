from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI, Request
from langchain_core.messages import HumanMessage, SystemMessage

from modules.agent.application.dtos.runtime_dtos import AskInput, AskOutput
from modules.agent.application.interfaces.engine_registry import (
    HERMES_ENGINE_ID,
    HERMES_ENGINE_REVISION,
    canonicalize_engine_runtime_config,
)
from modules.agent.application.interfaces.execution_context import (
    RequestExecutionContext,
    current_execution,
)
from modules.agent.application.interfaces.execution_strategy import ExecutionStrategyRequest
from modules.agent.domain.run import AgentRun, AgentRunStatus
from modules.agent.domain.model_spec import (
    ModelInteractionSpec,
    ModelModalities,
    ModelOperations,
    ModelSpec,
    ModelTypes,
)
from modules.agent.infra.execution.agent_run_reattach_service import (
    AgentRunReattachService,
)
from modules.agent.infra.execution.ask_agent_stream_service import AskAgentStreamService
from modules.agent.infra.execution.hermes_worker_poc.protocol import (
    HermesExecutionEvent,
    HermesExecutionResult,
)
from modules.agent.infra.execution.hermes_worker_poc.runner import HermesWorkerCancelled
from modules.agent.infra.execution.runtime_streaming import current_runtime_stream
from modules.agent.infra.execution.hermes_agent_loop_adapter import HermesAgentLoopAdapter
from woobe_api.http.agent.controllers.agent_run_reattach_controller import (
    AgentRunReattachController,
)
from woobe_api.http.agent.controllers.ask_agent_stream_controller import (
    AskAgentStreamController,
)
from shared.infra.in_memory_execution_state import InMemoryExecutionStateStore
from shared.security.principal import ProjectApiPrincipal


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


def _model() -> ModelSpec:
    return ModelSpec(
        provider="openai",
        model_id="fixture-language",
        display_name="Fixture language model",
        model_type=ModelTypes.LANGUAGE,
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        input_modalities=frozenset({ModelModalities.TEXT}),
        output_modalities=frozenset({ModelModalities.TEXT}),
        interaction=ModelInteractionSpec(mode="conversation", supports_conversation=True),
    )


class _FakeHermesRunner:
    def __init__(self, *, hold: bool) -> None:
        self.hold = hold
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.calls = 0
        self.completed_provider_calls = 0
        self.envelope = None
        if not hold:
            self.release.set()

    async def execute(self, envelope, *, provider_api_key, on_event=None, profile=None):
        self.calls += 1
        self.envelope = envelope
        assert provider_api_key == "fixture-only-secret"
        assert profile is not None
        if on_event is not None:
            await on_event(
                HermesExecutionEvent(
                    request_id=envelope.request_id,
                    event_id=f"{envelope.request_id}:worker-started",
                    source_sequence=1,
                    name="worker.started",
                    data={},
                )
            )
            await on_event(
                HermesExecutionEvent(
                    request_id=envelope.request_id,
                    event_id=f"{envelope.request_id}:delta:2",
                    source_sequence=2,
                    name="assistant.delta",
                    data={"text": "fixture " if self.hold else "fixture answer"},
                )
            )
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError as exc:
            self.cancelled.set()
            raise HermesWorkerCancelled("fixture worker cancelled") from exc

        if self.hold and on_event is not None:
            await on_event(
                HermesExecutionEvent(
                    request_id=envelope.request_id,
                    event_id=f"{envelope.request_id}:delta:3",
                    source_sequence=3,
                    name="assistant.delta",
                    data={"text": "answer"},
                )
            )
        self.completed_provider_calls += 1
        return HermesExecutionResult(
            request_id=envelope.request_id,
            scope_id=envelope.scope_id,
            status="completed",
            output="fixture answer",
            error_code=None,
        )


class _HermesBackedAskUseCase:
    def __init__(self, run: AgentRun, state_store, adapter: HermesAgentLoopAdapter) -> None:
        self.run = run
        self.state_store = state_store
        self.adapter = adapter
        self.execute_calls = 0

    async def execute(self, input_dto: AskInput) -> AskOutput:
        self.execute_calls += 1
        channel = current_runtime_stream.get()
        assert channel is not None
        channel.bind_execution(
            trace_id=self.run.trace_id,
            session_id=self.run.session_id,
            project_id=self.run.project_id,
            agent_id=self.run.agent_id,
        )
        channel.run_id = self.run.id
        await self.state_store.create(
            self.run.id,
            {
                "status": "running",
                "session_id": str(self.run.session_id),
                "project_id": str(self.run.project_id),
                "agent_id": str(self.run.agent_id),
            },
            ttl_seconds=3600,
        )
        await channel.emit(
            "meta",
            run_id=str(self.run.id),
            trace_id=str(self.run.trace_id),
            project_id=str(self.run.project_id),
            agent_id=str(self.run.agent_id),
            session_id=str(self.run.session_id),
        )

        request_context = RequestExecutionContext(
            started_at=0.0,
            request_received_at=datetime.now(UTC).isoformat(),
            execution_started_at=datetime.now(UTC).isoformat(),
            run_id=self.run.id,
            session_id=self.run.session_id,
            trace_id=self.run.trace_id,
            agent_release_id=self.run.agent_release_id,
        )
        context_token = current_execution.set(request_context)
        try:
            agent = SimpleNamespace(
                id=self.run.agent_id,
                project_id=self.run.project_id,
                provider_credential_id=uuid4(),
                provider="openai",
                model="fixture-language",
                temperature=0.0,
                system_prompt="Be concise.",
                behavior_spec=None,
                name="Fixture Agent",
                description="Synthetic API lifecycle test",
                settings={"model_spec": _model().as_dict(), "runtime_config": _runtime_config()},
            )
            request = SimpleNamespace(
                agent=agent,
                api_key="fixture-only-secret",
                base_url="http://127.0.0.1:43121/v1",
                response_format={},
                json_enabled=False,
                has_tools=False,
                agent_tools=[],
                tool_name_to_id={},
                messages=[
                    SystemMessage(content="Be concise."),
                    HumanMessage(content=input_dto.message),
                ],
                context_assembler=None,
                knowledge_retrieve=None,
                knowledge_strategy=None,
            )
            execution = await self.adapter.execute(cast(ExecutionStrategyRequest, request))
        finally:
            current_execution.reset(context_token)

        answer = execution.result.content
        self.run.status = AgentRunStatus.COMPLETED
        self.run.result = {"answer": answer}
        self.run.completed_at = datetime.now(UTC)
        return AskOutput(
            answer=answer,
            run_id=self.run.id,
            session_id=self.run.session_id,
            trace_id=self.run.trace_id,
            status="completed",
        )


class _Transactions:
    def __init__(self, run: AgentRun) -> None:
        self.agent_run = run
        self.session = SimpleNamespace(last_message_at=None)
        self.repositories = SimpleNamespace(
            runs=SimpleNamespace(
                get_by_id=self.get_run,
                get_by_id_for_update=self.get_run,
                save=self.save_run,
            ),
            sessions=SimpleNamespace(
                get_by_id=self.get_session,
                update=self.update_session,
            ),
            messages=SimpleNamespace(create=self.create_message),
            project_access=SimpleNamespace(require_user_access=self.allow_user),
        )
        self.outbox = SimpleNamespace(write=self.write_outbox)

    async def get_run(self, run_id):
        return self.agent_run if self.agent_run.id == run_id else None

    async def save_run(self, run):
        self.agent_run = run
        return run

    async def get_session(self, session_id):
        assert session_id == self.agent_run.session_id
        return self.session

    async def update_session(self, _session):
        return None

    async def create_message(self, message):
        return message

    async def allow_user(self, **_kwargs):
        return None

    async def write_outbox(self, _event):
        return None

    async def run_transaction(self, operation):
        return await operation(self.repositories, self.outbox)

    async def read_transaction(self, operation):
        return await operation(self.repositories, self.outbox)

    async def run(self, operation):
        return await self.run_transaction(operation)

    async def read(self, operation):
        return await self.read_transaction(operation)


def _run() -> AgentRun:
    return AgentRun(
        session_id=uuid4(),
        project_id=uuid4(),
        agent_id=uuid4(),
        trace_id=uuid4(),
        environment="draft",
        origin="runtime_api",
        input_message="fixture prompt",
        execution_snapshot={},
        agent_release_id=uuid4(),
    )


def _application(*, run: AgentRun, hold: bool, tmp_path, monkeypatch):
    import modules.agent.infra.execution.hermes_agent_loop_adapter as adapter_module

    class _Materializer:
        def __init__(self, _root) -> None:
            pass

        def materialize(self, snapshot, **kwargs):
            assert snapshot["system_prompt"] == "Be concise."
            assert kwargs["environment"] == "draft"
            return SimpleNamespace(
                provider="openai",
                model="fixture-language",
                base_url="http://127.0.0.1:43121/v1",
                engine_revision=HERMES_ENGINE_REVISION,
                verify=lambda: True,
            )

    monkeypatch.setattr(adapter_module, "HermesProfileMaterializer", _Materializer)
    state_store = InMemoryExecutionStateStore()
    transactions = _Transactions(run)
    runner = _FakeHermesRunner(hold=hold)
    use_case = _HermesBackedAskUseCase(
        run,
        state_store,
        HermesAgentLoopAdapter(
            runner=runner,
            deadline_seconds=5,
            environment="draft",
            profile_storage_root=tmp_path,
        ),
    )
    stream_service = AskAgentStreamService(
        cast(Any, use_case), cast(Any, transactions), state_store=state_store
    )
    reattach_operations = AgentRunReattachService(
        transactions=cast(Any, transactions),
        state_store=state_store,
    )
    run_controller = AgentRunReattachController(reattach_operations)
    stream_controller = AskAgentStreamController(
        cast(Any, stream_service),
        lambda agent_id, project_id, environment: _guard(
            agent_id, project_id, environment, run
        ),
    )
    principal = ProjectApiPrincipal(
        api_key_id=uuid4(),
        project_id=run.project_id,
        key_prefix="rai_test_fixture",
        scopes=frozenset({"runtime:execute"}),
        kind="runtime",
        agent_id=run.agent_id,
        target_type="agent",
        target_id=run.agent_id,
        environment="draft",
        interfaces=frozenset({"http", "stream"}),
        authenticated_at=datetime.now(UTC),
    )
    app = FastAPI()
    reattach_requested = asyncio.Event()

    @app.middleware("http")
    async def fixture_auth(request: Request, call_next):
        request.state.principal = principal
        return await call_next(request)

    @app.post("/runtime/ask/stream")
    async def accept_ask(request: Request):
        return await stream_controller.handle(request)

    @app.get("/runtime/runs/{run_id}/stream")
    async def attach_run(run_id: UUID, request: Request):
        reattach_requested.set()
        return await run_controller.attach(run_id, request)

    @app.post("/runtime/runs/{run_id}/cancel", status_code=202)
    async def cancel_run(run_id: UUID, request: Request):
        return await run_controller.cancel(run_id, request)

    return app, state_store, transactions, runner, use_case, reattach_requested


async def _guard(agent_id, project_id, environment, run: AgentRun) -> None:
    assert agent_id == run.agent_id
    assert project_id == run.project_id
    assert environment == "draft"


def _request_body(run: AgentRun) -> dict:
    return {
        "project_id": str(run.project_id),
        "agent_id": str(run.agent_id),
        "session_id": str(run.session_id),
        "message": "fixture prompt",
        "execution_context": "draft",
    }


@pytest.mark.asyncio
async def test_local_api_accepts_hermes_run_answers_streams_one_terminal_and_reattaches(
    monkeypatch, tmp_path
) -> None:
    run = _run()
    app, _store, _transactions, runner, use_case, reattach_requested = _application(
        run=run, hold=True, tmp_path=tmp_path, monkeypatch=monkeypatch
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        initial_task = asyncio.create_task(
            client.post("/runtime/ask/stream", json=_request_body(run))
        )
        reattach_task = None
        try:
            await asyncio.wait_for(runner.started.wait(), timeout=2)
            reattach_task = asyncio.create_task(
                client.get(f"/runtime/runs/{run.id}/stream")
            )
            await asyncio.wait_for(reattach_requested.wait(), timeout=2)
            runner.release.set()
            initial, reattached = await asyncio.wait_for(
                asyncio.gather(initial_task, reattach_task), timeout=4
            )
        finally:
            runner.release.set()
            for task in (initial_task, reattach_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(task for task in (initial_task, reattach_task) if task is not None),
                return_exceptions=True,
            )

    assert initial.status_code == 200
    assert "event: token" in initial.text
    assert initial.text.count("event: done") == 1
    assert "fixture answer" in initial.text
    assert str(run.id) in initial.text
    assert reattached.status_code == 200
    assert "event: run.state" in reattached.text
    assert str(run.id) in reattached.text
    assert "fixture answer" in reattached.text
    assert runner.calls == 1
    assert runner.completed_provider_calls == 1
    assert runner.envelope is not None
    assert runner.envelope.request_id == str(run.id)
    assert runner.envelope.scope_id == str(run.session_id)
    assert use_case.execute_calls == 1
    assert run.status == AgentRunStatus.COMPLETED
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_local_api_cancels_hermes_fixture_and_reattaches_same_terminal_run(
    monkeypatch, tmp_path
) -> None:
    run = _run()
    app, _store, _transactions, runner, use_case, _reattach_requested = _application(
        run=run, hold=True, tmp_path=tmp_path, monkeypatch=monkeypatch
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        initial_task = asyncio.create_task(
            client.post("/runtime/ask/stream", json=_request_body(run))
        )
        try:
            await asyncio.wait_for(runner.started.wait(), timeout=2)
            cancel_response = await client.post(
                f"/runtime/runs/{run.id}/cancel"
            )
            initial = await asyncio.wait_for(initial_task, timeout=4)
            reattached = await asyncio.wait_for(
                client.get(f"/runtime/runs/{run.id}/stream"), timeout=2
            )
        finally:
            runner.release.set()
            if not initial_task.done():
                initial_task.cancel()
            await asyncio.gather(initial_task, return_exceptions=True)

    assert cancel_response.status_code == 202
    assert cancel_response.json()["data"]["status"] == "cancel_requested"
    assert initial.status_code == 200
    assert "event: token" in initial.text
    assert initial.text.count("event: cancelled") == 1
    assert "fixture " in initial.text
    assert "event: done" not in initial.text
    assert reattached.status_code == 200
    assert "event: run.state" in reattached.text
    assert '"status": "cancelled"' in reattached.text
    assert str(run.id) in reattached.text
    assert run.status == AgentRunStatus.CANCELLED
    assert runner.calls == 1
    assert runner.cancelled.is_set()
    assert runner.completed_provider_calls == 0
    assert use_case.execute_calls == 1
    assert list(tmp_path.iterdir()) == []
