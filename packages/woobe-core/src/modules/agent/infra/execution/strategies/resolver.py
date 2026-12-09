from __future__ import annotations

from collections.abc import Callable

from modules.agent.application.interfaces.execution_strategy import (
    ExecutableExecutionStrategy,
    ExecutionStrategy,
    ExecutionStrategyResolver,
)
from modules.agent.infra.execution.strategies.standard import StandardExecutionStrategy
from modules.agent.infra.execution.strategy_runtime.engine_adapter import (
    EngineAwareExecutionAdapter,
    build_configured_engine_adapter,
)
from modules.agent.infra.execution.strategy_runtime.runner import StrategyExecutionRunner


_BUILTIN_EXECUTION_STRATEGY_FACTORIES: dict[
    str,
    Callable[[], ExecutionStrategy],
] = {
    StandardExecutionStrategy.name: StandardExecutionStrategy,
}


def builtin_execution_strategy_names() -> frozenset[str]:
    return frozenset(_BUILTIN_EXECUTION_STRATEGY_FACTORIES)


class BuiltinExecutionStrategyResolver:
    """Resolve built-in algorithms behind the outer runtime execution contract."""

    __slots__ = ("_strategies",)

    def __init__(self) -> None:
        self._strategies: dict[str, ExecutableExecutionStrategy] = {
            name: StrategyExecutionRunner(factory())
            for name, factory in _BUILTIN_EXECUTION_STRATEGY_FACTORIES.items()
        }

    def resolve(self, name: str) -> ExecutableExecutionStrategy:
        strategy = self._strategies.get(name)
        if strategy is None:
            raise ValueError(f"Unsupported execution strategy: {name}")
        return strategy


class _EngineAwareExecutionStrategyResolver:
    """Add engine dispatch outside the built-in algorithm registry."""

    __slots__ = ("_strategies", "_hermes_adapter")

    def __init__(
        self,
        strategies: ExecutionStrategyResolver,
        hermes_adapter: ExecutableExecutionStrategy | None,
    ) -> None:
        self._strategies = strategies
        self._hermes_adapter = hermes_adapter

    def resolve(self, name: str) -> ExecutableExecutionStrategy:
        return EngineAwareExecutionAdapter(
            standard=self._strategies.resolve(name),
            hermes=self._hermes_adapter,
        )


def build_execution_strategy_resolver(
    *,
    hermes_adapter: ExecutableExecutionStrategy | None = None,
) -> ExecutionStrategyResolver:
    configured_adapter = (
        hermes_adapter
        if hermes_adapter is not None
        else build_configured_engine_adapter()
    )
    return _EngineAwareExecutionStrategyResolver(
        BuiltinExecutionStrategyResolver(),
        hermes_adapter=configured_adapter,
    )
