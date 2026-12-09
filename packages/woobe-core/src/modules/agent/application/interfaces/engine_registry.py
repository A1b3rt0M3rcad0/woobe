from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping

from modules.agent.application.interfaces.execution_strategy import (
    STANDARD_EXECUTION_COMPATIBILITY,
)
from modules.agent.application.interfaces.model_compatibility import (
    CompatibilityMode,
    ExecutionStrategySpec,
)
from modules.agent.domain.model_spec import ModelModalities, ModelOperations
from shared.contracts.errors import ValidationError


DEFAULT_ENGINE_ID = "legacy"
HERMES_ENGINE_ID = "hermes"
HERMES_ENGINE_VERSION = "1.0.0"
HERMES_ENGINE_REVISION = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
ENGINE_CONFIG_SCHEMA_VERSION = "1"

_ENGINE_CONFIG_KEYS = frozenset(
    {
        "engine_id",
        "engine_version",
        "engine_revision",
        "engine_config_schema_version",
        "engine_config",
    }
)


class EngineRegistryError(ValidationError):
    """An engine selection cannot be resolved from its immutable snapshot."""


class DuplicateEngineError(EngineRegistryError):
    pass


class UnknownEngineError(EngineRegistryError):
    pass


class UnknownEngineRevisionError(EngineRegistryError):
    pass


class UnknownEngineConfigSchemaError(EngineRegistryError):
    pass


class InvalidEngineConfigError(EngineRegistryError):
    pass


@dataclass(frozen=True, slots=True)
class EngineDescriptor:
    """Immutable identity and semantic compatibility for a pinned engine release."""

    engine_id: str
    version: str
    revision: str
    config_schema_version: str
    compatibility: ExecutionStrategySpec
    is_default: bool = False

    def __post_init__(self) -> None:
        for name in (
            "engine_id",
            "version",
            "revision",
            "config_schema_version",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Engine descriptor {name} must not be empty")

    @property
    def config_schema(self) -> dict[str, Any]:
        # Both initial descriptors accept an empty object only. Runtime behavior is
        # deliberately not inferred from mutable package metadata.
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def validate_config(self, value: object) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise InvalidEngineConfigError("engine_config must be an object")
        if value:
            raise InvalidEngineConfigError(
                f"Unsupported {self.engine_id} engine config fields: "
                + ", ".join(sorted(str(key) for key in value))
            )
        return deepcopy(dict(value))


def _hermes_compatibility() -> ExecutionStrategySpec:
    return ExecutionStrategySpec(
        name=HERMES_ENGINE_ID,
        operations=frozenset({ModelOperations.LANGUAGE_GENERATE}),
        requires_conversation=True,
        allowed_input_modalities=frozenset({ModelModalities.TEXT}),
        allowed_output_modalities=frozenset({ModelModalities.TEXT}),
        context_mode=CompatibilityMode.UNSUPPORTED,
        knowledge_mode=CompatibilityMode.UNSUPPORTED,
        tools_mode=CompatibilityMode.UNSUPPORTED,
    )


class EngineRegistry:
    """Static app-owned registry resolved only by full snapshot identity."""

    __slots__ = ("_descriptors",)

    def __init__(self) -> None:
        self._descriptors: dict[tuple[str, str, str, str], EngineDescriptor] = {}

    def register(self, descriptor: EngineDescriptor) -> None:
        identity = (
            descriptor.engine_id,
            descriptor.version,
            descriptor.revision,
            descriptor.config_schema_version,
        )
        if identity in self._descriptors:
            raise DuplicateEngineError(f"Engine release already registered: {identity}")
        self._descriptors[identity] = descriptor

    def get(self, engine_id: str) -> EngineDescriptor:
        matches = [
            descriptor
            for identity, descriptor in self._descriptors.items()
            if identity[0] == engine_id
        ]
        if not matches:
            raise UnknownEngineError(f"Unknown engine: {engine_id}")
        if len(matches) > 1:
            raise EngineRegistryError(
                f"Engine {engine_id} has multiple releases; resolve a complete snapshot pin"
            )
        return matches[0]

    def resolve_pin(
        self,
        *,
        engine_id: str,
        version: str,
        revision: str,
        config_schema_version: str,
    ) -> EngineDescriptor:
        identity = (engine_id, version, revision, config_schema_version)
        descriptor = self._descriptors.get(identity)
        if descriptor is not None:
            return descriptor

        known_engine = any(key[0] == engine_id for key in self._descriptors)
        if not known_engine:
            raise UnknownEngineError(f"Unknown engine: {engine_id}")
        known_release = any(
            key[0] == engine_id and key[1] == version and key[2] == revision
            for key in self._descriptors
        )
        if known_release:
            raise UnknownEngineConfigSchemaError(
                f"Unknown engine config schema for {engine_id}: {config_schema_version}"
            )
        raise UnknownEngineRevisionError(
            f"Unknown engine release for {engine_id}: {version}@{revision}"
        )

    def current_default(self) -> EngineDescriptor:
        defaults = [item for item in self._descriptors.values() if item.is_default]
        if len(defaults) != 1 or defaults[0].engine_id != DEFAULT_ENGINE_ID:
            raise EngineRegistryError(
                "Engine registry must keep exactly one legacy default"
            )
        return defaults[0]

    def resolve_runtime_config(self, value: object) -> EngineDescriptor:
        """Resolve an exact pin; historical snapshots with no engine fields are legacy."""

        if value is None:
            return self.current_default()
        if not isinstance(value, Mapping):
            raise EngineRegistryError("Agent runtime_config must be an object")

        present = _ENGINE_CONFIG_KEYS.intersection(value)
        if not present:
            return self.current_default()
        if present != _ENGINE_CONFIG_KEYS:
            missing = ", ".join(sorted(_ENGINE_CONFIG_KEYS - present))
            raise EngineRegistryError(
                f"Engine snapshot is incomplete; missing: {missing}"
            )

        engine_id = value.get("engine_id")
        version = value.get("engine_version")
        revision = value.get("engine_revision")
        schema_version = value.get("engine_config_schema_version")
        config = value.get("engine_config")
        if not isinstance(engine_id, str) or not engine_id.strip():
            raise EngineRegistryError(
                "Engine identity fields must be non-empty strings"
            )
        if not isinstance(version, str) or not version.strip():
            raise EngineRegistryError(
                "Engine identity fields must be non-empty strings"
            )
        if not isinstance(revision, str) or not revision.strip():
            raise EngineRegistryError(
                "Engine identity fields must be non-empty strings"
            )
        if not isinstance(schema_version, str) or not schema_version.strip():
            raise EngineRegistryError(
                "Engine identity fields must be non-empty strings"
            )
        descriptor = self.resolve_pin(
            engine_id=engine_id,
            version=version,
            revision=revision,
            config_schema_version=schema_version,
        )
        descriptor.validate_config(config)
        return descriptor


def build_engine_registry() -> EngineRegistry:
    registry = EngineRegistry()
    registry.register(
        EngineDescriptor(
            engine_id=DEFAULT_ENGINE_ID,
            version="1",
            revision="legacy-standard",
            config_schema_version=ENGINE_CONFIG_SCHEMA_VERSION,
            compatibility=STANDARD_EXECUTION_COMPATIBILITY,
            is_default=True,
        )
    )
    registry.register(
        EngineDescriptor(
            engine_id=HERMES_ENGINE_ID,
            version=HERMES_ENGINE_VERSION,
            revision=HERMES_ENGINE_REVISION,
            config_schema_version=ENGINE_CONFIG_SCHEMA_VERSION,
            compatibility=_hermes_compatibility(),
            is_default=False,
        )
    )
    registry.current_default()
    return registry


def canonicalize_engine_runtime_config(value: object) -> dict[str, Any]:
    """Validate and freeze an explicit engine pin without backfilling legacy snapshots."""

    if value is not None and not isinstance(value, dict):
        raise EngineRegistryError("Agent runtime_config must be an object")
    runtime_config = deepcopy(value) if isinstance(value, dict) else {}
    registry = build_engine_registry()
    descriptor = registry.resolve_runtime_config(runtime_config)
    present = _ENGINE_CONFIG_KEYS.intersection(runtime_config)
    if not present:
        return runtime_config

    # Resolution above validates every identity component and rejects config fields.
    runtime_config.update(
        {
            "engine_id": descriptor.engine_id,
            "engine_version": descriptor.version,
            "engine_revision": descriptor.revision,
            "engine_config_schema_version": descriptor.config_schema_version,
            "engine_config": {},
        }
    )
    return runtime_config


__all__ = [
    "DEFAULT_ENGINE_ID",
    "ENGINE_CONFIG_SCHEMA_VERSION",
    "HERMES_ENGINE_ID",
    "HERMES_ENGINE_REVISION",
    "HERMES_ENGINE_VERSION",
    "DuplicateEngineError",
    "EngineDescriptor",
    "EngineRegistry",
    "EngineRegistryError",
    "InvalidEngineConfigError",
    "UnknownEngineConfigSchemaError",
    "UnknownEngineError",
    "UnknownEngineRevisionError",
    "build_engine_registry",
    "canonicalize_engine_runtime_config",
]
