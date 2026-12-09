from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from modules.agent.application.capability_catalog import (
    CapabilityAlias,
    CapabilityCatalog,
    CapabilityDescriptor,
    CapabilityProvenance,
    build_capability_catalog,
    validate_capability_configuration,
)


SPEC_CAPABILITY_IDS = {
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
HERMES_PIN = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"

UPSTREAM_STATUS = {
    "skills": "partial",
    "skill_learning": "partial",
    "memory": "partial",
    "session_search": "partial",
    "context_compression": "supported",
    "web_search": "partial",
    "browser": "partial",
    "terminal": "partial",
    "filesystem": "partial",
    "code_execution": "partial",
    "computer_use": "partial",
    "subagents": "partial",
    "agent_delegation": "unavailable",
    "kanban": "partial",
    "persistent_goals": "supported",
    "scheduling": "supported",
    "plugins": "partial",
    "approvals": "partial",
    "trajectories": "partial",
}

AUDITED_TOOL_NAMES = {
    "skills": ("skills_list", "skill_view", "skill_manage"),
    "skill_learning": ("skill_manage",),
    "memory": ("memory",),
    "session_search": ("session_search",),
    "context_compression": (),
    "web_search": ("web_search", "web_extract"),
    "browser": ("browser_exec", "browser_cdp", "browser_dialog", "browser_vault"),
    "terminal": ("terminal", "process_manage"),
    "filesystem": ("read_file", "write_file", "patch", "search_files"),
    "code_execution": ("execute_code",),
    "computer_use": ("computer_use",),
    "subagents": ("delegate_task",),
    "agent_delegation": (),
    "kanban": (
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
    ),
    "persistent_goals": (),
    "scheduling": (),
    "plugins": (),
    "approvals": (),
    "trajectories": (),
}


def _descriptor(
    capability_id: str,
    *,
    dependencies: tuple[str, ...] = (),
    schema: dict[str, object] | None = None,
) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id=capability_id,
        schema_version="1",
        implementation_revision=None,
        category="test",
        config_schema=schema
        or {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        dependencies=dependencies,
        tool_names=(),
        required_model_ops=(),
        required_environment=(),
        conditional_environment=None,
        resource_limits={},
        visibility_modes=(),
        provenance=CapabilityProvenance(
            basis="test_fixture",
            source_revision=None,
            source_paths=("tests/unit/agent/test_capability_catalog.py",),
            evidence="Synthetic fixture; no runtime implementation is implied.",
        ),
    )


def test_catalog_covers_spec_ids_and_is_disabled_catalog_metadata() -> None:
    catalog = build_capability_catalog()
    records = catalog.list_descriptors()

    assert {record.id for record in records} == SPEC_CAPABILITY_IDS
    assert len(records) == len(SPEC_CAPABILITY_IDS)
    assert [record.id for record in records] == sorted(SPEC_CAPABILITY_IDS)
    assert all(record.state == "catalog_only" for record in records)
    assert all(record.runtime_available is False for record in records)
    assert all(record.enabled_by_default is False for record in records)
    assert all(record.schema_version == "1" for record in records)
    assert all(record.implementation_revision is None for record in records)
    assert {record.id: record.upstream_status for record in records} == UPSTREAM_STATUS
    assert {record.id: record.tool_names for record in records} == AUDITED_TOOL_NAMES
    assert all(
        "specs/02-CAPABILITIES.md" in record.provenance.source_paths
        for record in records
    )
    assert all(record.provenance.source_revision == HERMES_PIN for record in records)
    assert all(record.provenance.basis == "pinned_upstream_audit" for record in records)
    assert (
        "tools/delegate_task_tool.py"
        in catalog.get("subagents").provenance.source_paths
    )
    assert (
        "tools/delegate_task_tool.py"
        in catalog.get("agent_delegation").provenance.source_paths
    )


def test_provenance_matches_pinned_source_manifest() -> None:
    repository_root = Path(__file__).resolve().parents[3]
    manifest_path = (
        repository_root
        / "docs/agents/hermes-foundation/HERMES-CAPABILITY-PROVENANCE.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    catalog = build_capability_catalog()

    assert manifest["source_revision"] == HERMES_PIN
    assert manifest["spec_path"] == "specs/02-CAPABILITIES.md"
    assert set(manifest["capabilities"]) == SPEC_CAPABILITY_IDS
    for descriptor in catalog.list_descriptors():
        assert descriptor.provenance.source_revision == manifest["source_revision"]
        assert descriptor.provenance.source_paths == (
            manifest["spec_path"],
            *manifest["capabilities"][descriptor.id],
        )


def test_registry_unknowns_are_null_and_have_diagnostics() -> None:
    catalog = build_capability_catalog()
    record = catalog.get("web_search")
    serialized = record.as_dict()

    assert record.dependencies is None
    assert record.required_model_ops is None
    assert record.visibility_modes is None
    assert {
        "dependencies",
        "required_model_ops",
        "visibility_modes",
    }.issubset(record.unknown_fields)
    assert serialized["dependencies"] is None
    assert serialized["required_model_ops"] is None
    assert serialized["visibility_modes"] is None
    assert serialized["unknown_fields"] == list(record.unknown_fields)
    assert all(
        field_name in " ".join(record.diagnostics)
        for field_name in ("dependencies", "required_model_ops", "visibility_modes")
    )


def test_audited_environment_and_resource_limits_are_explicit() -> None:
    catalog = build_capability_catalog()
    web = catalog.get("web_search")
    terminal = catalog.get("terminal")
    kanban = catalog.get("kanban")

    assert web.required_environment is None
    assert web.conditional_environment == (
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
    assert "required_environment" in web.unknown_fields
    assert any(note.startswith("conditional_environment:") for note in web.diagnostics)
    serialized_web = web.as_dict()
    assert serialized_web["required_environment"] is None
    assert serialized_web["conditional_environment"] == list(
        web.conditional_environment or ()
    )
    assert web.resource_limits == {
        "web_search": {
            "max_result_size_chars": 100000,
            "schema_max_results": 100,
        },
        "web_extract": {
            "max_result_size_chars": 100000,
            "schema_max_urls": 5,
        },
    }
    assert terminal.resource_limits == {
        "terminal": {
            "max_result_size_chars": 100000,
            "default_command_timeout_seconds": 180,
            "default_max_foreground_timeout_seconds": 600,
        }
    }
    assert kanban.resource_limits == {
        "kanban_list": {"default_limit": 50, "max_limit": 200},
        "attachments": {"max_bytes": 26214400},
    }
    assert catalog.get("computer_use").required_environment == ()
    assert catalog.get("browser").required_environment is None
    assert "required_environment" in catalog.get("browser").unknown_fields


def test_managed_agent_delegation_is_not_subagents() -> None:
    catalog = build_capability_catalog()
    subagents = catalog.get("subagents")
    managed = catalog.get("agent_delegation")

    assert subagents.upstream_status == "partial"
    assert subagents.tool_names == ("delegate_task",)
    assert managed.upstream_status == "unavailable"
    assert managed.tool_names == ()
    assert managed.implementation_revision is None
    assert any(
        "distinct from subagents" in source for source in (managed.provenance.evidence,)
    )


def test_catalog_listing_has_versioned_json_metadata_and_no_secrets() -> None:
    records = build_capability_catalog().as_dict()

    assert len(records) == len(SPEC_CAPABILITY_IDS)
    assert all(
        record["schema_version"] == "1" and record["state"] == "catalog_only"
        for record in records
    )
    assert all(record["runtime_available"] is False for record in records)
    assert all(record["implementation_revision"] is None for record in records)
    assert all(
        isinstance(record["provenance"], dict)
        and record["provenance"].get("source_revision") == HERMES_PIN
        for record in records
    )
    assert all("config" not in record for record in records)
    assert all("secret" not in str(record).lower() for record in records)


def test_capability_configuration_requires_schema_version_and_strict_shape() -> None:
    descriptor = build_capability_catalog().get("browser")

    with pytest.raises(ValueError, match="schema version"):
        validate_capability_configuration(
            descriptor, {"backend": "fixture"}, schema_version="2"
        )
    with pytest.raises(ValueError, match="conform"):
        validate_capability_configuration(
            descriptor,
            {"backend": "fixture", "unexpected": True},
            schema_version="1",
        )


def test_capability_configuration_validation_returns_an_isolated_copy() -> None:
    descriptor = build_capability_catalog().get("browser")
    config = {
        "backend": "fixture",
        "domains": ["example.test"],
        "session_policy": "ephemeral",
        "egress": "deny",
    }

    validated = validate_capability_configuration(
        descriptor, config, schema_version="1"
    )

    assert validated == config
    assert validated is not config
    validated["domains"].append("attacker.test")
    assert config["domains"] == ["example.test"]


def test_invalid_schema_and_non_local_reference_fail_closed() -> None:
    invalid_schema: dict[str, object] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {},
    }
    with pytest.raises(ValueError, match="additionalProperties"):
        _descriptor("bad_schema", schema=invalid_schema)

    remote_ref_schema: dict[str, object] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {"value": {"$ref": "https://example.test/schema.json"}},
        "additionalProperties": False,
    }
    with pytest.raises(ValueError, match="local"):
        _descriptor("remote_ref", schema=remote_ref_schema)

    remote_dynamic_ref_schema: dict[str, object] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {"value": {"$dynamicRef": "https://example.test/schema.json"}},
        "additionalProperties": False,
    }
    with pytest.raises(ValueError, match="local"):
        _descriptor("remote_dynamic_ref", schema=remote_dynamic_ref_schema)

    unresolved_ref_schema: dict[str, object] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {"value": {"$ref": "#/$defs/missing"}},
        "additionalProperties": False,
    }
    with pytest.raises(ValueError, match="unresolved local reference"):
        _descriptor("unresolved_ref", schema=unresolved_ref_schema)


def test_dependency_validation_rejects_unknown_self_duplicate_and_cycles() -> None:
    with pytest.raises(ValueError, match="unknown dependency"):
        CapabilityCatalog([_descriptor("root", dependencies=("missing",))])
    with pytest.raises(ValueError, match="itself"):
        CapabilityCatalog([_descriptor("root", dependencies=("root",))])
    with pytest.raises(ValueError, match="duplicate"):
        _descriptor("root", dependencies=("leaf", "leaf"))
    with pytest.raises(ValueError, match="cycle"):
        CapabilityCatalog(
            [
                _descriptor("alpha", dependencies=("beta",)),
                _descriptor("beta", dependencies=("alpha",)),
            ]
        )


def test_alias_resolution_is_versioned_and_target_schema_is_checked() -> None:
    descriptor = _descriptor("canonical")
    alias = CapabilityAlias(
        id="legacy_name",
        version="1",
        target_id="canonical",
        target_schema_version="1",
    )
    catalog = CapabilityCatalog([descriptor], aliases=[alias])

    assert catalog.resolve("legacy_name", version="1").id == "canonical"
    with pytest.raises(ValueError, match="version"):
        catalog.resolve("legacy_name", version="2")
    with pytest.raises(ValueError, match="version is required"):
        catalog.resolve("legacy_name")
    with pytest.raises(ValueError, match="version"):
        catalog.resolve("canonical", version="2")
    with pytest.raises(ValueError, match="(?i)unknown capability"):
        catalog.resolve("unknown", version="1")


def test_alias_collisions_unknown_targets_and_incompatible_targets_fail_closed() -> (
    None
):
    descriptor = _descriptor("canonical")
    with pytest.raises(ValueError, match="unknown target"):
        CapabilityCatalog(
            [descriptor],
            aliases=[
                CapabilityAlias(
                    id="alias",
                    version="1",
                    target_id="missing",
                    target_schema_version="1",
                )
            ],
        )
    with pytest.raises(ValueError, match="target schema"):
        CapabilityCatalog(
            [descriptor],
            aliases=[
                CapabilityAlias(
                    id="alias",
                    version="1",
                    target_id="canonical",
                    target_schema_version="2",
                )
            ],
        )
    with pytest.raises(ValueError, match="collid"):
        CapabilityCatalog(
            [descriptor],
            aliases=[
                CapabilityAlias(
                    id="canonical",
                    version="1",
                    target_id="canonical",
                    target_schema_version="1",
                )
            ],
        )


def test_catalog_never_activates_discovered_entries_or_dispatches_tools() -> None:
    catalog = CapabilityCatalog([_descriptor("new_capability")])

    entry = catalog.get("new_capability")

    assert entry.state == "catalog_only"
    assert entry.enabled_by_default is False
    assert entry.tool_names == ()
    assert not hasattr(catalog, "activate")
    assert not hasattr(catalog, "dispatch")


def test_catalog_returns_copies_so_callers_cannot_mutate_registered_schema() -> None:
    catalog = CapabilityCatalog([_descriptor("protected")])
    first = catalog.get("protected")
    schema = deepcopy(first.config_schema)
    schema["properties"]["injected"] = {"type": "string"}

    assert "injected" not in catalog.get("protected").config_schema["properties"]
