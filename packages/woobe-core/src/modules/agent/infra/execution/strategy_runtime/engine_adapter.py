"""Select an engine runtime behind the existing execution strategy boundary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from modules.agent.application.interfaces.engine_registry import (
    DEFAULT_ENGINE_ID,
    HERMES_ENGINE_ID,
    build_engine_registry,
)
from modules.agent.application.interfaces.execution import InstrumentedExecution
from modules.agent.application.interfaces.execution_strategy import (
    ExecutableExecutionStrategy,
    ExecutionStrategyRequest,
)
from modules.agent.infra.execution.capabilities.preparation import (
    EngineRuntimeUnavailableError,
)
from modules.agent.infra.execution.hermes_agent_loop_adapter import (
    HermesAgentLoopAdapter,
    build_hermes_agent_loop_adapter_from_environment,
)


@dataclass(frozen=True, slots=True)
class EngineAwareExecutionAdapter:
    """Dispatch by pinned engine identity while retaining the strategy algorithm."""

    standard: ExecutableExecutionStrategy
    hermes: ExecutableExecutionStrategy | None

    async def execute(
        self,
        request: ExecutionStrategyRequest,
    ) -> InstrumentedExecution:
        settings = getattr(request.agent, "settings", None)
        settings = settings if isinstance(settings, Mapping) else {}
        runtime_config = settings.get("runtime_config")
        engine = build_engine_registry().resolve_runtime_config(runtime_config)
        if engine.engine_id == DEFAULT_ENGINE_ID:
            return await self.standard.execute(request)
        if engine.engine_id == HERMES_ENGINE_ID:
            if self.hermes is None:
                raise EngineRuntimeUnavailableError(
                    "Pinned Hermes runtime paths are not configured for this process"
                )
            return await self.hermes.execute(request)
        raise EngineRuntimeUnavailableError(
            f"No executable adapter is registered for engine {engine.engine_id}"
        )


def build_configured_engine_adapter() -> HermesAgentLoopAdapter | None:
    """Build only the opt-in Hermes adapter configured for this process."""

    return build_hermes_agent_loop_adapter_from_environment()
