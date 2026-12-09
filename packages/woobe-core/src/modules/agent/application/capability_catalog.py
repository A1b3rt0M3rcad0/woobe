"""Versioned, read-only metadata for Agent capabilities.

This catalog records normative capability contracts and evidence. It does not
discover, initialize, enable, or dispatch runtime tools.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any, Iterable, Mapping, NoReturn
from urllib.parse import unquote

from jsonschema import Draft202012Validator
from referencing import Registry


_CAPABILITY_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_VERSION = re.compile(r"^[1-9][0-9]{0,8}$")
_REVISION = re.compile(r"^[0-9a-f]{40}$")
_HERMES_PINNED_REVISION = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
_SPEC_PATH = "specs/02-CAPABILITIES.md"
_DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
_UPSTREAM_STATUSES = frozenset({"supported", "partial", "unavailable"})


class CapabilityCatalogError(ValueError):
    """Base error for invalid or unsupported catalog metadata."""


class UnknownCapabilityError(CapabilityCatalogError):
    """Raised when a capability or alias is not in this catalog."""


@dataclass(frozen=True, slots=True)
class CapabilityProvenance:
    """Evidence for catalog metadata; it is not proof of runtime compatibility."""

    basis: str
    source_revision: str | None
    source_paths: tuple[str, ...]
    evidence: str

    def __post_init__(self) -> None:
        if not isinstance(self.basis, str) or not self.basis.strip():
            raise CapabilityCatalogError(
                "Capability provenance basis must not be empty"
            )
        if self.source_revision is not None and (
            not isinstance(self.source_revision, str)
            or not _REVISION.fullmatch(self.source_revision)
        ):
            raise CapabilityCatalogError(
                "Capability provenance revision must be a full lowercase commit SHA"
            )
        if (
            not isinstance(self.source_paths, tuple)
            or not self.source_paths
            or any(not _safe_relative_path(path) for path in self.source_paths)
        ):
            raise CapabilityCatalogError(
                "Capability provenance paths must be safe relative paths"
            )
        if not isinstance(self.evidence, str) or not self.evidence.strip():
            raise CapabilityCatalogError("Capability provenance evidence is required")

    def as_dict(self) -> dict[str, object]:
        return {
            "basis": self.basis,
            "source_revision": self.source_revision,
            "source_paths": list(self.source_paths),
            "evidence": self.evidence,
        }


def _safe_relative_path(value: object) -> bool:
    if not isinstance(value, str) or not value or value.startswith(("/", "\\")):
        return False
    path_parts = value.replace("\\", "/").split("/")
    return all(part not in {"", ".", ".."} for part in path_parts)


def _no_external_resource(uri: str) -> NoReturn:
    del uri
    raise CapabilityCatalogError("Capability schema references must be local")


def _walk_schema(value: object):
    if isinstance(value, Mapping):
        yield value
        for nested in value.values():
            yield from _walk_schema(nested)
    elif isinstance(value, (tuple, list)):
        for nested in value:
            yield from _walk_schema(nested)


def _local_reference_exists(schema: Mapping[str, Any], reference: str) -> bool:
    fragment = unquote(reference[1:])
    if fragment == "":
        return True
    if fragment.startswith("/"):
        target: object = schema
        for token in fragment[1:].split("/"):
            token = token.replace("~1", "/").replace("~0", "~")
            if isinstance(target, Mapping) and token in target:
                target = target[token]
            elif isinstance(target, (list, tuple)) and token.isdecimal():
                index = int(token)
                if index >= len(target):
                    return False
                target = target[index]
            else:
                return False
        return True
    anchor = fragment
    return any(
        node.get("$anchor") == anchor or node.get("$dynamicAnchor") == anchor
        for node in _walk_schema(schema)
    )


def check_capability_config_schema(schema: Mapping[str, Any], version: str) -> None:
    """Reject malformed, open-ended, or externally resolved JSON schemas."""

    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise CapabilityCatalogError(
            "Capability schema version must be a positive integer string"
        )
    if not isinstance(schema, Mapping):
        raise CapabilityCatalogError(
            "Capability configuration schema must be an object"
        )
    if schema.get("$schema") != _DRAFT_2020_12:
        raise CapabilityCatalogError(
            "Capability configuration schema must use JSON Schema Draft 2020-12"
        )
    try:
        Draft202012Validator.check_schema(dict(schema))
    except Exception as exc:
        raise CapabilityCatalogError(
            "Capability configuration schema is invalid"
        ) from exc

    if schema.get("type") != "object":
        raise CapabilityCatalogError(
            "Capability configuration schema must describe an object"
        )
    for schema_node in _walk_schema(schema):
        for reference_key in ("$ref", "$dynamicRef"):
            if reference_key not in schema_node:
                continue
            reference = schema_node[reference_key]
            if not isinstance(reference, str) or not reference.startswith("#"):
                raise CapabilityCatalogError(
                    "Capability schema references must be local"
                )
            if not _local_reference_exists(schema, reference):
                raise CapabilityCatalogError(
                    "Capability schema contains an unresolved local reference"
                )
        schema_type = schema_node.get("type")
        is_object_schema = schema_type == "object" or (
            isinstance(schema_type, list) and "object" in schema_type
        )
        if is_object_schema and schema_node.get("additionalProperties") is not False:
            raise CapabilityCatalogError(
                "Capability object schemas must set additionalProperties to false"
            )


def _text_tuple(name: str, values: tuple[str, ...]) -> None:
    if not isinstance(values, tuple) or any(
        not isinstance(value, str) or not value.strip() for value in values
    ):
        raise CapabilityCatalogError(
            f"Capability {name} must contain non-empty strings"
        )
    if len(values) != len(set(values)):
        raise CapabilityCatalogError(f"Capability {name} must not contain duplicates")


@dataclass(frozen=True, slots=True)
class CapabilityDescriptor:
    """Versioned metadata for one capability; no runtime binding is implied."""

    id: str
    schema_version: str
    implementation_revision: str | None
    category: str
    config_schema: dict[str, Any]
    dependencies: tuple[str, ...] | None
    tool_names: tuple[str, ...] | None
    required_model_ops: tuple[str, ...] | None
    required_environment: tuple[str, ...] | None
    conditional_environment: tuple[str, ...] | None
    resource_limits: dict[str, Any] | None
    visibility_modes: tuple[str, ...] | None
    provenance: CapabilityProvenance
    upstream_status: str = "partial"
    diagnostics: tuple[str, ...] = ()
    state: str = "catalog_only"
    runtime_available: bool = False
    enabled_by_default: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not _CAPABILITY_ID.fullmatch(self.id):
            raise CapabilityCatalogError("Capability ID is invalid")
        if not isinstance(self.schema_version, str) or not _VERSION.fullmatch(
            self.schema_version
        ):
            raise CapabilityCatalogError("Capability schema version is invalid")
        if self.implementation_revision is not None and (
            not isinstance(self.implementation_revision, str)
            or not _REVISION.fullmatch(self.implementation_revision)
        ):
            raise CapabilityCatalogError(
                "Capability implementation revision must be a full lowercase commit SHA"
            )
        if not isinstance(self.category, str) or not self.category.strip():
            raise CapabilityCatalogError("Capability category must not be empty")
        if self.upstream_status not in _UPSTREAM_STATUSES:
            raise CapabilityCatalogError("Capability upstream status is invalid")
        if self.state != "catalog_only":
            raise CapabilityCatalogError(
                "This metadata catalog only supports the catalog_only state"
            )
        if self.runtime_available is not False:
            raise CapabilityCatalogError(
                "This metadata catalog cannot report runtime capabilities as available"
            )
        if self.enabled_by_default is not False:
            raise CapabilityCatalogError(
                "Catalog-only capabilities must be disabled by default"
            )
        for field_name, values in (
            ("dependencies", self.dependencies),
            ("tool names", self.tool_names),
            ("required model operations", self.required_model_ops),
            ("required environment", self.required_environment),
            ("conditional environment", self.conditional_environment),
            ("visibility modes", self.visibility_modes),
        ):
            if values is not None:
                _text_tuple(field_name, values)
        if self.dependencies is not None and any(
            not _CAPABILITY_ID.fullmatch(item) for item in self.dependencies
        ):
            raise CapabilityCatalogError("Capability dependency ID is invalid")
        _text_tuple("diagnostics", self.diagnostics)
        if not isinstance(self.config_schema, Mapping):
            raise CapabilityCatalogError(
                "Capability configuration schema must be an object"
            )
        if self.resource_limits is not None and not isinstance(
            self.resource_limits, Mapping
        ):
            raise CapabilityCatalogError("Capability resource limits must be an object")
        if not isinstance(self.provenance, CapabilityProvenance):
            raise CapabilityCatalogError("Capability provenance is required")
        check_capability_config_schema(self.config_schema, self.schema_version)
        object.__setattr__(self, "config_schema", deepcopy(dict(self.config_schema)))
        if self.resource_limits is not None:
            object.__setattr__(
                self, "resource_limits", deepcopy(dict(self.resource_limits))
            )

    @property
    def unknown_fields(self) -> tuple[str, ...]:
        """Fields with no audited value; null is never silently serialized as empty."""

        return tuple(
            field_name
            for field_name in (
                "dependencies",
                "tool_names",
                "required_model_ops",
                "required_environment",
                "resource_limits",
                "visibility_modes",
            )
            if getattr(self, field_name) is None
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "schema_version": self.schema_version,
            "implementation_revision": self.implementation_revision,
            "upstream_status": self.upstream_status,
            "category": self.category,
            "config_schema": deepcopy(self.config_schema),
            "dependencies": (
                list(self.dependencies) if self.dependencies is not None else None
            ),
            "tool_names": list(self.tool_names)
            if self.tool_names is not None
            else None,
            "required_model_ops": (
                list(self.required_model_ops)
                if self.required_model_ops is not None
                else None
            ),
            "required_environment": (
                list(self.required_environment)
                if self.required_environment is not None
                else None
            ),
            "conditional_environment": (
                list(self.conditional_environment)
                if self.conditional_environment is not None
                else None
            ),
            "resource_limits": (
                deepcopy(self.resource_limits)
                if self.resource_limits is not None
                else None
            ),
            "visibility_modes": (
                list(self.visibility_modes)
                if self.visibility_modes is not None
                else None
            ),
            "unknown_fields": list(self.unknown_fields),
            "diagnostics": list(self.diagnostics),
            "provenance": self.provenance.as_dict(),
            "state": self.state,
            "runtime_available": self.runtime_available,
            "enabled_by_default": self.enabled_by_default,
        }


@dataclass(frozen=True, slots=True)
class CapabilityAlias:
    """Versioned alias to one exact capability schema revision."""

    id: str
    version: str
    target_id: str
    target_schema_version: str

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not _CAPABILITY_ID.fullmatch(self.id):
            raise CapabilityCatalogError("Capability alias ID is invalid")
        if not isinstance(self.target_id, str) or not _CAPABILITY_ID.fullmatch(
            self.target_id
        ):
            raise CapabilityCatalogError("Capability alias target ID is invalid")
        if not isinstance(self.version, str) or not _VERSION.fullmatch(self.version):
            raise CapabilityCatalogError("Capability alias version is invalid")
        if not isinstance(self.target_schema_version, str) or not _VERSION.fullmatch(
            self.target_schema_version
        ):
            raise CapabilityCatalogError(
                "Capability alias target schema version is invalid"
            )


def _copy_descriptor(descriptor: CapabilityDescriptor) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id=descriptor.id,
        schema_version=descriptor.schema_version,
        implementation_revision=descriptor.implementation_revision,
        category=descriptor.category,
        config_schema=deepcopy(descriptor.config_schema),
        dependencies=(
            tuple(descriptor.dependencies)
            if descriptor.dependencies is not None
            else None
        ),
        tool_names=(
            tuple(descriptor.tool_names) if descriptor.tool_names is not None else None
        ),
        required_model_ops=(
            tuple(descriptor.required_model_ops)
            if descriptor.required_model_ops is not None
            else None
        ),
        required_environment=(
            tuple(descriptor.required_environment)
            if descriptor.required_environment is not None
            else None
        ),
        conditional_environment=(
            tuple(descriptor.conditional_environment)
            if descriptor.conditional_environment is not None
            else None
        ),
        resource_limits=(
            deepcopy(descriptor.resource_limits)
            if descriptor.resource_limits is not None
            else None
        ),
        visibility_modes=(
            tuple(descriptor.visibility_modes)
            if descriptor.visibility_modes is not None
            else None
        ),
        provenance=descriptor.provenance,
        upstream_status=descriptor.upstream_status,
        diagnostics=tuple(descriptor.diagnostics),
        state=descriptor.state,
        runtime_available=descriptor.runtime_available,
        enabled_by_default=descriptor.enabled_by_default,
    )


class CapabilityCatalog:
    """Deterministic metadata catalog with versioned, fail-closed resolution."""

    __slots__ = ("_descriptors", "_aliases")

    def __init__(
        self,
        descriptors: Iterable[CapabilityDescriptor],
        *,
        aliases: Iterable[CapabilityAlias] = (),
    ) -> None:
        registered: dict[str, CapabilityDescriptor] = {}
        for descriptor in descriptors:
            if not isinstance(descriptor, CapabilityDescriptor):
                raise CapabilityCatalogError("Catalog entries must be descriptors")
            if descriptor.id in registered:
                raise CapabilityCatalogError(
                    f"Duplicate capability ID: {descriptor.id}"
                )
            registered[descriptor.id] = _copy_descriptor(descriptor)

        self._validate_dependencies(registered)
        alias_entries: dict[tuple[str, str], CapabilityAlias] = {}
        for alias in aliases:
            if not isinstance(alias, CapabilityAlias):
                raise CapabilityCatalogError(
                    "Catalog aliases must be versioned aliases"
                )
            if alias.id in registered:
                raise CapabilityCatalogError(
                    f"Capability alias ID collides with canonical ID: {alias.id}"
                )
            key = (alias.id, alias.version)
            if key in alias_entries:
                raise CapabilityCatalogError(
                    f"Duplicate capability alias version: {alias.id}@{alias.version}"
                )
            target = registered.get(alias.target_id)
            if target is None:
                raise CapabilityCatalogError(
                    f"Capability alias has unknown target: {alias.target_id}"
                )
            if target.schema_version != alias.target_schema_version:
                raise CapabilityCatalogError(
                    "Capability alias target schema version is incompatible"
                )
            alias_entries[key] = alias
        self._descriptors = registered
        self._aliases = alias_entries

    @staticmethod
    def _validate_dependencies(
        descriptors: Mapping[str, CapabilityDescriptor],
    ) -> None:
        for descriptor in descriptors.values():
            dependencies = descriptor.dependencies or ()
            if descriptor.id in dependencies:
                raise CapabilityCatalogError(
                    f"Capability {descriptor.id} cannot depend on itself"
                )
            if len(dependencies) != len(set(dependencies)):
                raise CapabilityCatalogError(
                    f"Capability {descriptor.id} has duplicate dependency"
                )
            for dependency in dependencies:
                if dependency not in descriptors:
                    raise CapabilityCatalogError(
                        f"Capability {descriptor.id} has unknown dependency: {dependency}"
                    )

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(capability_id: str) -> None:
            if capability_id in visiting:
                raise CapabilityCatalogError("Capability dependency cycle detected")
            if capability_id in visited:
                return
            visiting.add(capability_id)
            for dependency in descriptors[capability_id].dependencies or ():
                visit(dependency)
            visiting.remove(capability_id)
            visited.add(capability_id)

        for capability_id in descriptors:
            visit(capability_id)

    def get(self, capability_id: str) -> CapabilityDescriptor:
        descriptor = self._descriptors.get(capability_id)
        if descriptor is None:
            raise UnknownCapabilityError(f"Unknown capability: {capability_id}")
        return _copy_descriptor(descriptor)

    def resolve(
        self, identifier: str, *, version: str | None = None
    ) -> CapabilityDescriptor:
        """Resolve a canonical ID or a versioned alias without runtime discovery."""

        descriptor = self._descriptors.get(identifier)
        if descriptor is not None:
            if version is not None and version != descriptor.schema_version:
                raise CapabilityCatalogError(
                    f"Unsupported capability schema version: {identifier}@{version}"
                )
            return _copy_descriptor(descriptor)

        alias_versions = [
            alias_version
            for alias_id, alias_version in self._aliases
            if alias_id == identifier
        ]
        if not alias_versions:
            raise UnknownCapabilityError(f"Unknown capability: {identifier}")
        if version is None:
            raise CapabilityCatalogError(
                f"Capability alias version is required: {identifier}"
            )
        alias = self._aliases.get((identifier, version))
        if alias is None:
            raise CapabilityCatalogError(
                f"Unsupported capability alias version: {identifier}@{version}"
            )
        target = self._descriptors[alias.target_id]
        if target.schema_version != alias.target_schema_version:
            raise CapabilityCatalogError(
                "Capability alias target schema version is incompatible"
            )
        return _copy_descriptor(target)

    def list_descriptors(self) -> tuple[CapabilityDescriptor, ...]:
        return tuple(
            _copy_descriptor(self._descriptors[capability_id])
            for capability_id in sorted(self._descriptors)
        )

    def as_dict(self) -> list[dict[str, object]]:
        return [descriptor.as_dict() for descriptor in self.list_descriptors()]

    def list_aliases(self) -> tuple[CapabilityAlias, ...]:
        return tuple(self._aliases[key] for key in sorted(self._aliases))


def validate_capability_configuration(
    descriptor: CapabilityDescriptor,
    value: Mapping[str, Any],
    *,
    schema_version: str,
) -> dict[str, Any]:
    """Validate and copy configuration using only the descriptor's local schema."""

    if schema_version != descriptor.schema_version:
        raise CapabilityCatalogError(
            "Unsupported capability configuration schema version"
        )
    if not isinstance(value, Mapping):
        raise CapabilityCatalogError("Capability configuration must be an object")
    try:
        validator = Draft202012Validator(
            descriptor.config_schema,
            registry=Registry(retrieve=_no_external_resource),
        )
        invalid = next(validator.iter_errors(dict(value)), None)
    except Exception as exc:
        raise CapabilityCatalogError(
            "Capability configuration schema cannot be resolved"
        ) from exc
    if invalid is not None:
        raise CapabilityCatalogError(
            "Capability configuration does not conform to its registered schema"
        )
    return deepcopy(dict(value))


def _schema(properties: dict[str, Any], required: tuple[str, ...]) -> dict[str, Any]:
    return {
        "$schema": _DRAFT_2020_12,
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def _string(*, non_empty: bool = True) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "string"}
    if non_empty:
        result["minLength"] = 1
    return result


def _string_array(*, non_empty: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "type": "array",
        "items": _string(),
        "uniqueItems": True,
    }
    if non_empty:
        result["minItems"] = 1
    return result


def _positive_integer() -> dict[str, Any]:
    return {"type": "integer", "minimum": 1}


_RESOURCE_LIMITS_SCHEMA = {
    "type": "object",
    "properties": {
        "max_cpu_seconds": _positive_integer(),
        "max_memory_mb": _positive_integer(),
        "max_output_bytes": _positive_integer(),
    },
    "additionalProperties": False,
    "minProperties": 1,
}


_FILESYSTEM_QUOTAS_SCHEMA = {
    "type": "object",
    "properties": {
        "max_files": _positive_integer(),
        "max_bytes": _positive_integer(),
        "max_depth": _positive_integer(),
    },
    "additionalProperties": False,
    "minProperties": 1,
}


_TASK_LIMITS_SCHEMA = {
    "type": "object",
    "properties": {
        "max_tasks": _positive_integer(),
        "max_open_tasks": _positive_integer(),
    },
    "additionalProperties": False,
    "minProperties": 1,
}


_GRAPH_EDGE_SCHEMA = {
    "type": "object",
    "properties": {"source": _string(), "target": _string()},
    "required": ["source", "target"],
    "additionalProperties": False,
}


_CONFIG_SCHEMAS: dict[str, dict[str, Any]] = {
    "skills": _schema(
        {
            "allowed_ids": _string_array(),
            "version": _string(),
            "resources": _string_array(),
        },
        ("allowed_ids", "version", "resources"),
    ),
    "skill_learning": _schema(
        {
            "namespace": _string(),
            "quota": _positive_integer(),
            "review_required": {"type": "boolean"},
            "promotion_required": {"type": "boolean"},
        },
        ("namespace", "quota", "review_required", "promotion_required"),
    ),
    "memory": _schema(
        {
            "provider": _string(),
            "scope": _string(),
            "retention": _string(),
            "quota": _positive_integer(),
        },
        ("provider", "scope", "retention", "quota"),
    ),
    "session_search": _schema(
        {
            "scopes": _string_array(non_empty=True),
            "limit": _positive_integer(),
            "redact": {"type": "boolean"},
        },
        ("scopes", "limit", "redact"),
    ),
    "context_compression": _schema(
        {
            "threshold": {"type": "number", "minimum": 0, "maximum": 1},
            "model": _string(),
            "budget": _positive_integer(),
        },
        ("threshold", "model", "budget"),
    ),
    "web_search": _schema(
        {"provider": _string(), "egress": _string(), "quota": _positive_integer()},
        ("provider", "egress", "quota"),
    ),
    "browser": _schema(
        {
            "backend": _string(),
            "domains": _string_array(),
            "session_policy": _string(),
            "egress": _string(),
        },
        ("backend", "domains", "session_policy", "egress"),
    ),
    "terminal": _schema(
        {
            "workspace": _string(),
            "command_policy": _string_array(),
            "time_limit_seconds": _positive_integer(),
            "resource_limits": _RESOURCE_LIMITS_SCHEMA,
        },
        ("workspace", "command_policy", "time_limit_seconds", "resource_limits"),
    ),
    "filesystem": _schema(
        {
            "mount_roots": _string_array(non_empty=True),
            "modes": _string_array(non_empty=True),
            "quotas": _FILESYSTEM_QUOTAS_SCHEMA,
        },
        ("mount_roots", "modes", "quotas"),
    ),
    "code_execution": _schema(
        {
            "sandbox": _string(),
            "resource_limits": _RESOURCE_LIMITS_SCHEMA,
            "egress": {"type": "boolean"},
            "tool_allowlist": _string_array(),
        },
        ("sandbox", "resource_limits", "egress", "tool_allowlist"),
    ),
    "computer_use": _schema(
        {
            "target": _string(),
            "consent": {"type": "boolean"},
            "session_lifetime_seconds": _positive_integer(),
        },
        ("target", "consent", "session_lifetime_seconds"),
    ),
    "subagents": _schema(
        {
            "count": _positive_integer(),
            "depth": _positive_integer(),
            "budget": _positive_integer(),
            "delegated_capabilities": _string_array(),
        },
        ("count", "depth", "budget", "delegated_capabilities"),
    ),
    "agent_delegation": _schema(
        {
            "graph_edges": {
                "type": "array",
                "items": _GRAPH_EDGE_SCHEMA,
                "uniqueItems": True,
            },
            "contracts": _string_array(non_empty=True),
            "budget": _positive_integer(),
        },
        ("graph_edges", "contracts", "budget"),
    ),
    "kanban": _schema(
        {
            "scope": _string(),
            "task_limits": _TASK_LIMITS_SCHEMA,
            "acl": _string_array(non_empty=True),
        },
        ("scope", "task_limits", "acl"),
    ),
    "persistent_goals": _schema(
        {
            "criteria": _string(),
            "iterations": _positive_integer(),
            "time_limit_seconds": _positive_integer(),
            "budget": _positive_integer(),
        },
        ("criteria", "iterations", "time_limit_seconds", "budget"),
    ),
    "scheduling": _schema(
        {
            "timezone": _string(),
            "cadence": _string(),
            "quota": _positive_integer(),
            "misfire": _string(),
        },
        ("timezone", "cadence", "quota", "misfire"),
    ),
    "plugins": _schema(
        {
            "approved_pin": _string(),
            "declared_hooks": _string_array(),
            "permissions": _string_array(),
        },
        ("approved_pin", "declared_hooks", "permissions"),
    ),
    "approvals": _schema(
        {
            "policy": _string(),
            "timeout_seconds": _positive_integer(),
            "approver_role": _string(),
        },
        ("policy", "timeout_seconds", "approver_role"),
    ),
    "trajectories": _schema(
        {
            "retention": _string(),
            "redaction": _string(),
            "explicit_opt_in": {"type": "boolean"},
        },
        ("retention", "redaction", "explicit_opt_in"),
    ),
}


@dataclass(frozen=True, slots=True)
class _CapabilityAudit:
    """Static evidence collected from one exact Hermes source revision."""

    category: str
    upstream_status: str
    source_paths: tuple[str, ...]
    evidence: str
    tool_names: tuple[str, ...]
    required_environment: tuple[str, ...] | None = None
    conditional_environment: tuple[str, ...] | None = None
    resource_limits: dict[str, Any] | None = None
    diagnostics: tuple[str, ...] = ()


_WEB_REQUIRED_ENVIRONMENT = (
    "EXA_API_KEY",
    "PARALLEL_API_KEY",
    "TAVILY_API_KEY",
    "PERPLEXITY_API_KEY",
    "KEENABLE_API_KEY",
    "FIRECRAWL_API_KEY",
    "FIRECRAWL_API_URL",
    "FIRECRAWL_GATEWAY_URL",
    "PERPLEXITY_GATEWAY_URL",
    "TOOL_GATEWAY_DOMAIN",
    "TOOL_GATEWAY_SCHEME",
    "TOOL_GATEWAY_USER_TOKEN",
)


_KANBAN_TOOL_NAMES = (
    "kanban_attach",
    "kanban_attach_url",
    "kanban_attachments",
    "kanban_block",
    "kanban_comment",
    "kanban_complete",
    "kanban_create",
    "kanban_heartbeat",
    "kanban_link",
    "kanban_list",
    "kanban_request_changes",
    "kanban_request_review",
    "kanban_schedule",
    "kanban_show",
    "kanban_unblock",
)


_CAPABILITY_METADATA: dict[str, _CapabilityAudit] = {
    "skills": _CapabilityAudit(
        "native_tools",
        "partial",
        ("tools/toolsets.py", "tools/skills_tool.py", "tools/skill_manager_tool.py"),
        "The pinned registry exposes skills_list, skill_view, and skill_manage. This does not implement Woobe allowed-ID, version, resource, or authorization binding.",
        ("skills_list", "skill_view", "skill_manage"),
        diagnostics=(
            "required_environment: availability is checked dynamically by check_skills_requirements; ToolEntry declares no requires_env list.",
            "resource_limits: no fixed capability-level quota is declared by the audited registry.",
        ),
    ),
    "skill_learning": _CapabilityAudit(
        "learning",
        "partial",
        ("tools/skill_manager_tool.py", "tools/skill_ledger.py", "agent/curator.py"),
        "skill_manage and the curator/skill-ledger paths exist in the pin. They do not provide Woobe namespace quotas or the requested review/promotion binding contract.",
        ("skill_manage",),
        diagnostics=(
            "required_environment: skill operations are code/config gated; no stable required environment list is declared.",
            "resource_limits: no Woobe learning quota is implemented by this upstream candidate.",
        ),
    ),
    "memory": _CapabilityAudit(
        "memory",
        "partial",
        (
            "tools/toolsets.py",
            "tools/memory_tool.py",
            "agent/memory_provider.py",
            "agent/memory_manager.py",
        ),
        "The pinned registry exposes memory and its config/provider checks. Woobe provider, scope, retention, and quota policy are not bound here.",
        ("memory",),
        diagnostics=(
            "required_environment: backend and feature availability are selected by check_memory_requirements and config flags, not a static ToolEntry requires_env list.",
            "resource_limits: the registry declares no fixed memory quota for the Woobe capability.",
        ),
    ),
    "session_search": _CapabilityAudit(
        "context",
        "partial",
        ("tools/toolsets.py", "tools/session_search_tool.py"),
        "The pinned registry exposes session_search with runtime/session checks. Woobe scope, limit, redaction, and authorization policy are not bound here.",
        ("session_search",),
        diagnostics=(
            "required_environment: runtime/session availability is checked dynamically; no stable ToolEntry requires_env list is declared.",
            "resource_limits: no fixed capability-level limit is declared by the audited registry.",
        ),
    ),
    "context_compression": _CapabilityAudit(
        "context",
        "supported",
        ("tools/toolsets.py", "agent/context_engine.py", "agent/context_compressor.py"),
        "ContextEngine provides should_compress/compress lifecycle methods. The feature is not a ToolEntry; Woobe model, threshold, and budget policy remain unbound.",
        (),
        diagnostics=(
            "tool_names: compression is a context-engine lifecycle and has no direct ToolEntry name.",
            "required_environment: no stable required environment declaration exists for the lifecycle.",
            "resource_limits: context budgets are runtime/model specific and not represented as fixed registry limits.",
        ),
    ),
    "web_search": _CapabilityAudit(
        "native_tools",
        "partial",
        ("tools/toolsets.py", "tools/web_tools.py"),
        "The pinned registry declares web_search/web_extract, a max result size, input bounds, and a provider environment list. Provider keys are alternatives/conditional metadata, not all universally required; Woobe egress and quota policy are absent.",
        ("web_search", "web_extract"),
        conditional_environment=_WEB_REQUIRED_ENVIRONMENT,
        resource_limits={
            "web_search": {
                "max_result_size_chars": 100000,
                "schema_max_results": 100,
            },
            "web_extract": {
                "max_result_size_chars": 100000,
                "schema_max_urls": 5,
            },
        },
        diagnostics=(
            "conditional_environment: these names are the registry's provider/gateway candidates; provider selection determines which, if any, are needed.",
            "resource_limits: input-schema bounds and result-size caps describe upstream tool behavior; they do not establish Woobe egress quotas.",
        ),
    ),
    "browser": _CapabilityAudit(
        "environment",
        "partial",
        (
            "tools/toolsets.py",
            "tools/browser_use_cli.py",
            "tools/browser_cdp_tool.py",
            "tools/browser_dialog_tool.py",
            "tools/browser_vault_tool.py",
        ),
        "The pinned toolset maps four browser tools and checks backend availability dynamically. Woobe domain, session, and egress policy are not applied.",
        ("browser_exec", "browser_cdp", "browser_dialog", "browser_vault"),
        diagnostics=(
            "required_environment: browser backend readiness is checked dynamically and depends on the selected backend; no stable requires_env list is declared.",
            "resource_limits: browser operation limits depend on the selected backend and call arguments; no fixed ToolEntry cap is declared.",
        ),
    ),
    "terminal": _CapabilityAudit(
        "environment",
        "partial",
        ("tools/toolsets.py", "tools/terminal_tool.py", "tools/process_manage_tool.py"),
        "The pinned toolset maps terminal/process_manage. Terminal uses dynamic backend checks and configurable timeout with a 600-second default foreground cap; Woobe workspace, command, and resource policy are not bound.",
        ("terminal", "process_manage"),
        resource_limits={
            "terminal": {
                "max_result_size_chars": 100000,
                "default_command_timeout_seconds": 180,
                "default_max_foreground_timeout_seconds": 600,
            }
        },
        diagnostics=(
            "required_environment: check_terminal_requirements selects backend-specific checks; the timeout environment variables are optional configuration, not required credentials.",
            "resource_limits: timeout defaults can be overridden by TERMINAL_TIMEOUT and TERMINAL_MAX_FOREGROUND_TIMEOUT; these are not Woobe policy limits.",
        ),
    ),
    "filesystem": _CapabilityAudit(
        "environment",
        "partial",
        ("tools/toolsets.py", "tools/file_tools.py"),
        "The pinned registry maps read_file/write_file/patch/search_files and declares a 100000-character result cap for each. Woobe mount roots, modes, and quotas are not enforced here.",
        ("read_file", "write_file", "patch", "search_files"),
        resource_limits={
            name: {"max_result_size_chars": 100000}
            for name in ("read_file", "write_file", "patch", "search_files")
        },
        diagnostics=(
            "required_environment: file backend/path availability is checked dynamically; no stable requires_env list is declared.",
            "resource_limits: the registry result cap does not establish filesystem quotas or mount isolation.",
        ),
    ),
    "code_execution": _CapabilityAudit(
        "environment",
        "partial",
        ("tools/toolsets.py", "tools/code_execution_tool.py", "tools/code_kernel.py"),
        "The pinned registry maps execute_code and declares a 100000-character result cap. Sandbox requirements are checked dynamically; Woobe sandbox and egress policy are not bound.",
        ("execute_code",),
        resource_limits={"execute_code": {"max_result_size_chars": 100000}},
        diagnostics=(
            "required_environment: check_sandbox_requirements is dynamic and environment-specific; no stable requires_env list is declared.",
            "resource_limits: the fixed result cap does not establish Woobe CPU, memory, or network isolation.",
        ),
    ),
    "computer_use": _CapabilityAudit(
        "environment",
        "partial",
        ("tools/toolsets.py", "tools/computer_use_tool.py"),
        "The pinned registry maps computer_use and explicitly passes an empty requires_env list. Its check_fn still gates driver availability; Woobe target, consent, and session policy are not bound.",
        ("computer_use",),
        required_environment=(),
        diagnostics=(
            "required_environment: ToolEntry explicitly declares requires_env=[]; check_computer_use_requirements remains a separate dynamic availability gate.",
            "resource_limits: no fixed ToolEntry result or operation cap is declared.",
        ),
    ),
    "subagents": _CapabilityAudit(
        "orchestration",
        "partial",
        (
            "tools/toolsets.py",
            "tools/delegate_task_tool.py",
            "agent/subagents/config.py",
            "agent/subagents/worker_ledger.py",
        ),
        "delegate_task is a temporary subagent tool. The pin documents defaults of 10 concurrent children, depth 1, two one-shot children, and no default child timeout; configurable values are dynamic. Managed-Agent graph authorization is not implemented by this tool.",
        ("delegate_task",),
        resource_limits={
            "delegate_task": {
                "default_max_concurrent_children": 10,
                "default_max_spawn_depth": 1,
                "default_oneshot_max_children": 2,
                "default_child_timeout_seconds": None,
            }
        },
        diagnostics=(
            "required_environment: check_delegate_requirements is dynamic and provider/config dependent; no stable requires_env list is declared.",
            "resource_limits: these are Hermes defaults; delegation config can change them and Woobe budget policy is not enforced.",
        ),
    ),
    "agent_delegation": _CapabilityAudit(
        "orchestration",
        "unavailable",
        (
            "agent/delegation_registry.py",
            "agent/delegation_backends.py",
            "tools/delegate_task_tool.py",
            "agent/subagents/config.py",
        ),
        "The audited pin has temporary delegate_task subagents, but no Woobe Managed Agents graph-edge/contract authorization equivalent. This capability is unavailable and is distinct from subagents.",
        (),
        diagnostics=(
            "tool_names: delegate_task belongs to the separate subagents capability and is not an agent_delegation implementation.",
            "implementation_revision: Woobe has no adapter for this capability in this ticket.",
            "required_environment: no managed-delegation implementation exists to declare environment requirements.",
            "resource_limits: no managed-delegation implementation exists to declare resource limits.",
        ),
    ),
    "kanban": _CapabilityAudit(
        "collaboration",
        "partial",
        (
            "tools/toolsets.py",
            "tools/kanban_tools.py",
            "tools/kanban_tools_schemas.py",
            "hermes_cli/kanban_db.py",
        ),
        "The pin registers 15 kanban tools and gates them on HERMES_KANBAN_TASK/orchestrator mode. It has a 50 default/200 maximum list limit and a 25 MiB attachment cap; Woobe scope and ACL policy are not bound.",
        _KANBAN_TOOL_NAMES,
        resource_limits={
            "kanban_list": {"default_limit": 50, "max_limit": 200},
            "attachments": {"max_bytes": 26214400},
        },
        diagnostics=(
            "required_environment: kanban tools use check_fn task/orchestrator gates instead of a ToolEntry requires_env list.",
            "resource_limits: list and attachment limits are upstream bounds, not Woobe task or tenant quotas.",
        ),
    ),
    "persistent_goals": _CapabilityAudit(
        "autonomy",
        "supported",
        ("hermes_cli/goals.py", "gateway/run_goals.py"),
        "Hermes has a session-keyed persistent-goal lifecycle and a default 20-turn budget. It is not a ToolEntry; Woobe acceptance, criteria, time, and cost policy are not bound.",
        (),
        resource_limits={"default_turn_limit": 20},
        diagnostics=(
            "tool_names: persistent goals are a lifecycle, not a ToolEntry.",
            "required_environment: goal lifecycle readiness is config/session driven, not a ToolEntry requires_env declaration.",
            "resource_limits: 20 is the Hermes default turn limit and does not enforce Woobe time or cost budgets.",
        ),
    ),
    "scheduling": _CapabilityAudit(
        "automation",
        "supported",
        ("cron/jobs.py", "cron/scheduler.py", "tools/cronjob_tools.py"),
        "Hermes has cron job/scheduler lifecycle support. Scheduling is modeled here as a lifecycle capability; Woobe timezone, quota, misfire, and acceptance policy are not bound.",
        (),
        diagnostics=(
            "tool_names: the cron scheduler lifecycle has no direct ToolEntry binding in this capability descriptor.",
            "required_environment: scheduler readiness and delivery connections are dynamic; no stable requires_env list is declared.",
            "resource_limits: schedule quotas and misfire constraints are not centralized in the audited registry.",
        ),
    ),
    "plugins": _CapabilityAudit(
        "extensions",
        "partial",
        (
            "hermes_cli/plugins.py",
            "hermes_cli/plugin_capabilities.py",
            "tools/registry.py",
        ),
        "Hermes discovers plugin manifests/hooks and permits plugin tool registration. Plugin tool names are dynamic; Woobe approved-pin, hook, and permission policy is not bound.",
        (),
        diagnostics=(
            "tool_names: plugin tool names are dynamically registered and are not a stable capability tool list.",
            "required_environment: plugin availability depends on installed manifests and dynamic checks; no stable requires_env list is declared.",
            "resource_limits: plugin-specific limits are not centralized in the audited registry.",
        ),
    ),
    "approvals": _CapabilityAudit(
        "governance",
        "partial",
        ("approval/gate.py", "tools/calls.py", "tools/memory_tool.py"),
        "The pin has action-specific dangerous-command/write approval gates. These do not form Woobe's capability-wide policy, timeout, or approver-role binding and are not a ToolEntry themselves.",
        (),
        diagnostics=(
            "tool_names: approval gates are invoked by action paths, not exposed as ToolEntry names.",
            "required_environment: approval routing is session/callback dependent; no stable requires_env list is declared.",
            "resource_limits: approval timeout policy is not centralized in the audited capability registry.",
        ),
    ),
    "trajectories": _CapabilityAudit(
        "observability",
        "partial",
        ("agent/session_persistence.py", "agent/trajectory.py"),
        "The pin has opt-in trajectory persistence with redaction. It is a lifecycle hook, not a ToolEntry; Woobe retention, redaction, and explicit-opt-in policy is not bound.",
        (),
        diagnostics=(
            "tool_names: trajectory capture is a lifecycle hook, not a ToolEntry.",
            "required_environment: capture is session/config controlled, not a ToolEntry requires_env declaration.",
            "resource_limits: no fixed trajectory retention/quota is centralized in the audited registry.",
        ),
    ),
}


_UNMODELED_FIELDS = (
    "dependencies: Hermes ToolEntry has no central dependency field; null means the audited source did not define a dependency contract.",
    "required_model_ops: Hermes ToolEntry has no central model-operation requirement field; null means unknown/not modeled.",
    "visibility_modes: Hermes ToolEntry has no central model/stream/trace visibility field; null means unknown/not modeled.",
)


def _build_descriptor(capability_id: str) -> CapabilityDescriptor:
    audit = _CAPABILITY_METADATA[capability_id]
    provenance = CapabilityProvenance(
        basis="pinned_upstream_audit",
        source_revision=_HERMES_PINNED_REVISION,
        source_paths=(_SPEC_PATH, *audit.source_paths),
        evidence=audit.evidence,
    )
    return CapabilityDescriptor(
        id=capability_id,
        schema_version="1",
        # No Hermes candidate is a Woobe implementation or binding in WHF-007.
        implementation_revision=None,
        category=audit.category,
        config_schema=deepcopy(_CONFIG_SCHEMAS[capability_id]),
        dependencies=None,
        tool_names=audit.tool_names,
        required_model_ops=None,
        required_environment=audit.required_environment,
        conditional_environment=audit.conditional_environment,
        resource_limits=deepcopy(audit.resource_limits),
        visibility_modes=None,
        provenance=provenance,
        upstream_status=audit.upstream_status,
        diagnostics=(*_UNMODELED_FIELDS, *audit.diagnostics),
    )


def build_capability_catalog() -> CapabilityCatalog:
    """Build the static metadata catalog without importing any runtime registry."""

    return CapabilityCatalog(
        _build_descriptor(capability_id)
        for capability_id in sorted(_CAPABILITY_METADATA)
    )
