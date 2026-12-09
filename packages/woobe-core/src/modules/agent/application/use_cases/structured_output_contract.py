"""Compatibility re-export for the structured output contract interface."""

from modules.agent.application.interfaces.structured_output_contract import (
    OutputContractValidationError,
    canonical_contract_type,
    format_contract_errors,
    normalize_contract_for_prompt,
    validate_output_against_contract,
)

__all__ = [
    "OutputContractValidationError",
    "canonical_contract_type",
    "format_contract_errors",
    "normalize_contract_for_prompt",
    "validate_output_against_contract",
]
