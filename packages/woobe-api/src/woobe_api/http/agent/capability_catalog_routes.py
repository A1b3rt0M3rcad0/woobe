"""Read-only HTTP projection of the Agent capability catalog."""

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from modules.agent.entrypoint import build_capability_catalog


router = APIRouter(prefix="/ai", tags=["ai", "agent", "capabilities"])


class CapabilityProvenanceResponse(BaseModel):
    basis: str = Field(min_length=1)
    source_revision: str | None = None
    source_paths: list[str] = Field(min_length=1)
    evidence: str = Field(min_length=1)


class CapabilityDescriptorResponse(BaseModel):
    id: str = Field(min_length=1)
    schema_version: str = Field(min_length=1)
    implementation_revision: str | None = None
    category: str = Field(min_length=1)
    config_schema: dict[str, Any]
    upstream_status: Literal["supported", "partial", "unavailable"]
    dependencies: list[str] | None = None
    tool_names: list[str] | None = None
    required_model_ops: list[str] | None = None
    required_environment: list[str] | None = None
    conditional_environment: list[str] | None = None
    resource_limits: dict[str, Any] | None = None
    visibility_modes: list[str] | None = None
    unknown_fields: list[str]
    diagnostics: list[str]
    provenance: CapabilityProvenanceResponse
    state: Literal["catalog_only"]
    runtime_available: Literal[False]
    enabled_by_default: Literal[False]


class CapabilityAliasResponse(BaseModel):
    id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    target_schema_version: str = Field(min_length=1)


class CapabilityCatalogResponse(BaseModel):
    success: Literal[True] = True
    message: str = "ok"
    data: list[CapabilityDescriptorResponse]
    aliases: list[CapabilityAliasResponse] = Field(default_factory=list)


@router.get("/capabilities", response_model=CapabilityCatalogResponse)
async def capability_catalog() -> CapabilityCatalogResponse:
    """List capability metadata; this endpoint never activates or dispatches."""

    catalog = build_capability_catalog()
    return CapabilityCatalogResponse(
        data=[
            CapabilityDescriptorResponse.model_validate(descriptor.as_dict())
            for descriptor in catalog.list_descriptors()
        ],
        aliases=[
            CapabilityAliasResponse.model_validate(
                {
                    "id": alias.id,
                    "version": alias.version,
                    "target_id": alias.target_id,
                    "target_schema_version": alias.target_schema_version,
                }
            )
            for alias in catalog.list_aliases()
        ],
    )
