from __future__ import annotations

from typing import Any, cast
from uuid import uuid4

import pytest
from fastapi import FastAPI
from starlette.types import ExceptionHandler
from httpx import ASGITransport, AsyncClient

from modules.agent.application.interfaces.engine_registry import (
    HERMES_ENGINE_ID,
    HERMES_ENGINE_REVISION,
    EngineRegistryError,
)
from modules.agent.application.use_cases.release_lifecycle_use_cases_v2 import (
    _canonical_runtime_config,
)
from modules.agent.infra.execution.capabilities.preparation import (
    EngineRuntimeUnavailableError,
)
from modules.agent.presentation.controllers.ask_agent_controller import (
    AskAgentController,
)
from shared.contracts.errors import DomainError, ValidationError
from woobe_api.http.agent import routes as agent_routes
from woobe_api.http.shared.errors import domain_error_handler, validation_handler


class _InvalidEngineReleaseUseCase:
    async def execute(self, input_dto: Any, **_kwargs: Any) -> None:
        _canonical_runtime_config(input_dto.runtime_config)
        raise AssertionError("invalid engine pin should fail before release staging")


class _UnavailableHermesUseCase:
    async def execute(self, _input: Any) -> None:
        raise EngineRuntimeUnavailableError(
            "The pinned Hermes engine has no executable Woobe adapter yet"
        )


def _app(*routers) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(DomainError, cast(ExceptionHandler, domain_error_handler))
    app.add_exception_handler(
        ValidationError, cast(ExceptionHandler, validation_handler)
    )
    for router in routers:
        app.include_router(router)
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "runtime_config",
    [
        {"engine_id": HERMES_ENGINE_ID},
        {
            "engine_id": HERMES_ENGINE_ID,
            "engine_version": "1.0.0",
            "engine_revision": "unknown-revision",
            "engine_config_schema_version": "1",
            "engine_config": {},
        },
        {
            "engine_id": HERMES_ENGINE_ID,
            "engine_version": "1.0.0",
            "engine_revision": HERMES_ENGINE_REVISION,
            "engine_config_schema_version": "99",
            "engine_config": {},
        },
        {
            "engine_id": HERMES_ENGINE_ID,
            "engine_version": "1.0.0",
            "engine_revision": HERMES_ENGINE_REVISION,
            "engine_config_schema_version": "1",
            "engine_config": {"unrecognized": True},
        },
    ],
)
async def test_create_release_route_returns_422_for_invalid_engine_selection(
    runtime_config: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(EngineRegistryError) as failure:
        _canonical_runtime_config(runtime_config)
    assert isinstance(failure.value, ValidationError)

    def compose_release():
        from modules.agent.presentation.controllers.create_release_controller import (
            CreateReleaseController,
        )

        return CreateReleaseController(_InvalidEngineReleaseUseCase()).handle

    monkeypatch.setattr(agent_routes, "create_release_composer", compose_release)
    app = _app(agent_routes.router)
    payload = {
        "project_id": str(uuid4()),
        "agent_id": str(uuid4()),
        "version": "auto",
        "runtime_config": runtime_config,
    }

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            f"/ai/agents/{payload['agent_id']}/releases", json=payload
        )

    assert response.status_code == 422
    assert response.json()["success"] is False
    assert response.json()["message"]


@pytest.mark.asyncio
async def test_ask_route_returns_501_when_hermes_adapter_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        agent_routes,
        "ask_agent_composer",
        lambda: AskAgentController(_UnavailableHermesUseCase()).handle,
    )
    app = _app(agent_routes.runtime_router)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/runtime/ask",
            json={
                "project_id": str(uuid4()),
                "agent_id": str(uuid4()),
                "message": "hello",
            },
        )

    assert response.status_code == 501
    assert response.json() == {
        "success": False,
        "message": "The pinned Hermes engine has no executable Woobe adapter yet",
        "data": None,
    }
