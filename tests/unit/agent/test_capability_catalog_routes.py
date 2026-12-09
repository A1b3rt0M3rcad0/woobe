from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from modules.agent.application.capability_catalog import build_capability_catalog
from woobe_api.http.agent import HTTP_ROUTERS
from woobe_api.http.agent.capability_catalog_routes import router


@pytest.mark.asyncio
async def test_capability_catalog_route_is_read_only_and_uses_api_envelope() -> None:
    app = FastAPI()
    app.include_router(router)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/ai/capabilities")

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["message"] == "ok"
    assert payload["data"] == build_capability_catalog().as_dict()
    assert payload["aliases"] == []
    assert {item["id"] for item in payload["data"]} == {
        "skills",
        "skill_learning",
        "memory",
        "session_search",
        "context_compression",
        "web_search",
        "browser",
        "terminal",
        "filesystem",
        "code_execution",
        "computer_use",
        "subagents",
        "agent_delegation",
        "kanban",
        "persistent_goals",
        "scheduling",
        "plugins",
        "approvals",
        "trajectories",
    }
    assert all(item["state"] == "catalog_only" for item in payload["data"])
    assert all(item["runtime_available"] is False for item in payload["data"])
    assert all(item["enabled_by_default"] is False for item in payload["data"])
    assert all(item["implementation_revision"] is None for item in payload["data"])
    assert all(
        item["upstream_status"] in {"supported", "partial", "unavailable"}
        for item in payload["data"]
    )
    assert all("dependencies" in item["unknown_fields"] for item in payload["data"])


def test_capability_catalog_route_is_registered_and_has_no_mutation_method() -> None:
    assert router in HTTP_ROUTERS
    assert len(router.routes) == 1
    route = router.routes[0]
    assert isinstance(route, APIRoute)
    assert route.methods == {"GET"}
