from __future__ import annotations

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError

from modules.agent.infra.execution.hermes_worker_poc.worker import (
    _provider_error_code,
)


def _request() -> httpx.Request:
    return httpx.Request("POST", "http://127.0.0.1:43121/v1/chat/completions")


def test_retryable_http_status_codes_are_classified_without_error_text() -> None:
    for status in (429, 500, 503, 599):
        response = httpx.Response(status, request=_request())
        error = APIStatusError("fixture secret must not be inspected", response=response, body={})
        assert _provider_error_code(error) == "provider_retryable_error"

    for status in (400, 401, 404):
        response = httpx.Response(status, request=_request())
        error = APIStatusError("retry wording is ignored", response=response, body={})
        assert _provider_error_code(error) == "provider_error"


def test_pinned_openai_and_httpx_timeout_connection_types_are_retryable() -> None:
    errors = (
        APITimeoutError(request=_request()),
        APIConnectionError(request=_request()),
        httpx.ConnectError("message is ignored", request=_request()),
        httpx.ReadTimeout("message is ignored", request=_request()),
    )

    assert [_provider_error_code(error) for error in errors] == [
        "provider_retryable_error",
        "provider_retryable_error",
        "provider_retryable_error",
        "provider_retryable_error",
    ]


def test_arbitrary_exception_message_does_not_trigger_retry() -> None:
    class ProviderFailure(Exception):
        pass

    assert _provider_error_code(ProviderFailure("timed out, retry please")) == "provider_error"


def test_only_allowlisted_retryable_hermes_turn_failure_reasons_are_transient() -> None:
    allowlisted = (
        "rate_limit",
        "upstream_rate_limit",
        "overloaded",
        "server_error",
        "timeout",
    )
    assert all(
        _provider_error_code(
            {"failure_reason": reason, "failure_retryable": True}
        )
        == "provider_retryable_error"
        for reason in allowlisted
    )
    assert _provider_error_code(
        {"failure_reason": "rate_limit", "failure_retryable": False}
    ) == "provider_error"
    assert _provider_error_code(
        {"failure_reason": "configuration_error", "failure_retryable": True}
    ) == "provider_error"
    assert _provider_error_code(
        {"failure_reason": "unknown", "failure_retryable": True, "error": "timeout"}
    ) == "provider_error"
