"""Explicit compatibility patch for the registered Hermes v1.0.0 source pin.

The pin can reissue provider requests inside streaming and error recovery. Those
hidden requests violate Woobe's per-worker metering boundary. This module makes
each failed Hermes worker terminal while preserving the original classified
error for Woobe. It patches only after the source revision and exact upstream
target hashes match the registered pin.
"""

from __future__ import annotations

import hashlib
import inspect
from pathlib import Path
from types import ModuleType
from typing import Any, NoReturn

HERMES_PIN = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
PATCH_ID = "whf-010-hermes-v1-single-provider-request"
_CHAT_HELPERS_FILE_SHA256 = "e86cb4b8471a4201c4f3426692226024b4b164844726db21def10a62f1b2c9a3"
_TURN_ERROR_SOURCE_DIGEST = "29e06b0cea4fcd10bafbe11de6315e8879a7a27a002c807c28c689a6bb409463"
_CONVERSATION_LOOP_FILE_SHA256 = "169dac4f33497d43495189c92f386d137a16eac9392457f3a9fd7fb2d7a87dca"
_STREAM_ERROR_METHOD_SHA256 = "74a0bf7261b10d5524706945b425d854205be2bd6dbab21ee3fb95c9e5de9d83"
_PARTIAL_STREAM_STUB_METHOD_SHA256 = "a07b32f46be7d9e1c5b4f6b37a93ec49e7f96e01c484f42e0efeec2696815211"
_API_ERROR_HANDLER_METHOD_SHA256 = "96b5d1fb0493c432a9d1ee401e9c246e45848dfd414a7fee705c0e57a760334e"
_hermes_api_error_module: ModuleType | None = None
_original_handle_api_error: Any = None


class HermesPinnedPatchError(RuntimeError):
    """The selected Hermes source is outside this patch's registered pin."""


def _stop_stream_error_reissue(stream_call: Any, error: Exception, _attempt: int, _max_retries: int) -> bool:
    """Save the original stream exception and let the pinned outer handler classify it."""
    stream_call.result["error"] = error
    return False


def _propagate_partial_stream_error(_stream_call: Any, error: Exception) -> NoReturn:
    """Do not turn partial output into a continuation that would call the provider again."""
    raise error


def _return_terminal_api_error(
    agent: Any,
    *,
    api_error: Any,
    _retry: Any,
    thinking_spinner: Any,
    messages: Any,
    api_messages: Any,
    api_kwargs: Any,
    system_message: Any,
    active_system_prompt: Any,
    conversation_history: Any,
    approx_tokens: Any,
    retry_count: Any,
    max_retries: Any,
    compression_attempts: Any,
    max_compression_attempts: Any,
    api_call_count: Any,
    api_request_id: Any,
    api_start_time: Any,
    effective_task_id: Any,
    turn_id: Any,
    current_turn_user_idx: Any = None,
) -> Any:
    """Classify once and return terminal metadata without Hermes inference recovery."""
    module = _hermes_api_error_module
    original = _original_handle_api_error
    if module is None or original is None:
        raise HermesPinnedPatchError("Hermes terminal error patch lost its verified handler")

    if thinking_spinner:
        thinking_spinner.stop("")
        thinking_spinner = None
    if agent.thinking_callback:
        agent.thinking_callback("")

    status_code = getattr(api_error, "status_code", None)
    provider = getattr(agent, "provider", "") or ""
    if status_code in (402, 403) and provider == "nous":
        try:
            from agent.credits_tracker import response_is_usage_window  # pyright: ignore[reportMissingImports]

            response = getattr(api_error, "response", None)
            if response_is_usage_window(response):
                agent._capture_credits(response, refused=True)
        except Exception:
            module.logger.debug(
                "credits ▸ header capture on %s failed (fail-open)",
                status_code,
                exc_info=True,
            )

    from agent.interpreter_shutdown import interpreter_shutting_down  # pyright: ignore[reportMissingImports]

    if interpreter_shutting_down(api_error):
        shutdown_summary = (
            "Turn abandoned: the process was shutting down before the model call could complete."
        )
        return module.ApiErrorVerdict(
            action="return",
            thinking_spinner=thinking_spinner,
            messages=messages,
            active_system_prompt=active_system_prompt,
            conversation_history=conversation_history,
            approx_tokens=approx_tokens,
            retry_count=retry_count,
            max_retries=max_retries,
            compression_attempts=compression_attempts,
            _provider_overflow_recovery_pending=False,
            result={
                "final_response": shutdown_summary,
                "messages": messages,
                "api_calls": api_call_count,
                "completed": False,
                "failed": True,
                "error": shutdown_summary,
                "failure_reason": "interpreter_shutdown",
                "failure_retryable": False,
            },
        )

    model = getattr(agent, "model", "") or ""
    base_url = str(getattr(agent, "base_url", "") or "")
    compressor = getattr(agent, "context_compressor", None)
    context_length = getattr(compressor, "context_length", 200000) if compressor else 200000
    classified = module.classify_api_error(
        api_error,
        provider=provider,
        model=model,
        approx_tokens=approx_tokens,
        context_length=context_length,
        num_messages=len(api_messages) if api_messages else 0,
        base_url=base_url,
        api_key=getattr(agent, "api_key", None),
    )

    summarize = getattr(agent, "_summarize_api_error", None)
    error_summary = str(summarize(api_error) if callable(summarize) else api_error)
    from agent.fallback_notice import record_fallback_trigger  # pyright: ignore[reportMissingImports]

    record_fallback_trigger(agent, classified.reason, error_summary)
    agent._invoke_api_request_error_hook(
        task_id=effective_task_id,
        turn_id=turn_id,
        api_request_id=api_request_id,
        api_call_count=api_call_count,
        api_start_time=api_start_time,
        api_kwargs=api_kwargs,
        error_type=type(api_error).__name__,
        error_message=str(api_error),
        status_code=status_code,
        retry_count=retry_count,
        max_retries=max_retries,
        retryable=bool(classified.retryable),
        reason=classified.reason.value,
    )

    if getattr(agent, "_interrupt_requested", False):
        result = module.abort_turn_on_interrupt(
            agent,
            messages,
            conversation_history,
            api_call_count,
            abort_message="Interrupt detected during error handling, aborting retries.",
            interrupt_text=(
                "Operation interrupted: handling API error "
                f"({type(api_error).__name__}: {agent._clean_error_message(str(api_error))})."
            ),
        )
        return module.ApiErrorVerdict(
            action="return",
            thinking_spinner=thinking_spinner,
            messages=messages,
            active_system_prompt=active_system_prompt,
            conversation_history=conversation_history,
            approx_tokens=approx_tokens,
            retry_count=retry_count,
            max_retries=max_retries,
            compression_attempts=compression_attempts,
            _provider_overflow_recovery_pending=False,
            result=result,
        )

    delivered = module.settle_delivered_partial(agent, messages, current_turn_user_idx)
    if classified.retryable:
        result = module.max_retries_exhausted_result(
            agent,
            api_error,
            classified,
            attempts=1,
            is_rate_limited=classified.reason.value
            in {"rate_limit", "billing", "upstream_rate_limit"},
            error_msg=error_summary,
            api_kwargs=api_kwargs,
            api_messages=api_messages,
            messages=messages,
            conversation_history=conversation_history,
            api_call_count=api_call_count,
            approx_tokens=approx_tokens,
            provider=provider,
            base_url=base_url,
            model=model,
            delivered=delivered,
        )
    else:
        result = module.nonretryable_client_error_result(
            agent,
            api_error,
            classified,
            status_code=status_code,
            api_kwargs=api_kwargs,
            api_messages=api_messages,
            messages=messages,
            conversation_history=conversation_history,
            api_call_count=api_call_count,
            approx_tokens=approx_tokens,
            provider=provider,
            base_url=base_url,
            model=model,
            delivered=delivered,
            current_turn_user_idx=current_turn_user_idx,
        )

    return module.ApiErrorVerdict(
        action="return",
        thinking_spinner=thinking_spinner,
        messages=messages,
        active_system_prompt=active_system_prompt,
        conversation_history=conversation_history,
        approx_tokens=approx_tokens,
        retry_count=retry_count + 1,
        max_retries=max_retries,
        compression_attempts=compression_attempts,
        _provider_overflow_recovery_pending=False,
        result=result,
    )


def _verified_target(
    *,
    source_root: Path,
    module: ModuleType,
    file_name: str,
    file_sha256: str,
    owner_name: str | None,
    method_name: str,
    method_sha256: str,
) -> tuple[object, str]:
    source_file = Path(inspect.getfile(module)).resolve(strict=True)
    expected_file = (source_root / "agent" / file_name).resolve(strict=True)
    if source_file != expected_file:
        raise HermesPinnedPatchError("Hermes patch target is outside the registered source tree")
    if hashlib.sha256(source_file.read_bytes()).hexdigest() != file_sha256:
        raise HermesPinnedPatchError("Hermes patch target file does not match the registered pin")

    owner = getattr(module, owner_name) if owner_name is not None else module
    original = getattr(owner, method_name, None)
    if owner is None or original is None:
        raise HermesPinnedPatchError("Hermes patch method is unavailable")
    if getattr(original, "__woobe_patch_id__", None) == PATCH_ID:
        return owner, method_name
    try:
        method_source = inspect.getsource(original)
    except Exception as exc:
        raise HermesPinnedPatchError("Hermes patch method is unavailable") from exc
    if hashlib.sha256(method_source.encode("utf-8")).hexdigest() != method_sha256:
        raise HermesPinnedPatchError("Hermes patch method does not match the registered pin")
    return owner, method_name


def apply_pinned_hermes_single_request_patch(
    *, hermes_source: str | Path, source_revision: str
) -> str:
    """Disable pin-specific worker reissues after verifying exact targets."""
    global _hermes_api_error_module, _original_handle_api_error

    if source_revision != HERMES_PIN:
        raise HermesPinnedPatchError("Hermes request patch only supports the registered source pin")

    source_root = Path(hermes_source).resolve()
    try:
        # Import the optional pin only in the isolated worker process.
        from agent import chat_completion_helpers, conversation_loop, turn_api_error  # pyright: ignore[reportMissingImports, reportAttributeAccessIssue]

        stream_error_target = _verified_target(
            source_root=source_root,
            module=chat_completion_helpers,
            file_name="chat_completion_helpers.py",
            file_sha256=_CHAT_HELPERS_FILE_SHA256,
            owner_name="_StreamingCall",
            method_name="_handle_stream_error",
            method_sha256=_STREAM_ERROR_METHOD_SHA256,
        )
        partial_stream_target = _verified_target(
            source_root=source_root,
            module=chat_completion_helpers,
            file_name="chat_completion_helpers.py",
            file_sha256=_CHAT_HELPERS_FILE_SHA256,
            owner_name="_StreamingCall",
            method_name="_partial_stream_stub",
            method_sha256=_PARTIAL_STREAM_STUB_METHOD_SHA256,
        )
        api_error_target = _verified_target(
            source_root=source_root,
            module=turn_api_error,
            file_name="turn_api_error.py",
            file_sha256=_TURN_ERROR_SOURCE_DIGEST,
            owner_name=None,
            method_name="handle_api_error",
            method_sha256=_API_ERROR_HANDLER_METHOD_SHA256,
        )
        conversation_loop_target = _verified_target(
            source_root=source_root,
            module=conversation_loop,
            file_name="conversation_loop.py",
            file_sha256=_CONVERSATION_LOOP_FILE_SHA256,
            owner_name=None,
            method_name="handle_api_error",
            method_sha256=_API_ERROR_HANDLER_METHOD_SHA256,
        )
        imported_handler = getattr(conversation_loop_target[0], conversation_loop_target[1])
        original_handler = getattr(api_error_target[0], api_error_target[1])
        if imported_handler is not original_handler:
            raise HermesPinnedPatchError(
                "Hermes conversation loop does not use the registered API error handler"
            )
    except Exception as exc:
        if isinstance(exc, HermesPinnedPatchError):
            raise
        raise HermesPinnedPatchError("Hermes request patch target is unavailable") from exc

    setattr(_stop_stream_error_reissue, "__woobe_patch_id__", PATCH_ID)
    setattr(_propagate_partial_stream_error, "__woobe_patch_id__", PATCH_ID)
    setattr(_return_terminal_api_error, "__woobe_patch_id__", PATCH_ID)
    if _original_handle_api_error is None:
        _original_handle_api_error = original_handler
        _hermes_api_error_module = turn_api_error
    setattr(stream_error_target[0], stream_error_target[1], _stop_stream_error_reissue)
    setattr(partial_stream_target[0], partial_stream_target[1], _propagate_partial_stream_error)
    setattr(api_error_target[0], api_error_target[1], _return_terminal_api_error)
    setattr(conversation_loop_target[0], conversation_loop_target[1], _return_terminal_api_error)
    return PATCH_ID
