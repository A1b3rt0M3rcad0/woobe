from __future__ import annotations

import hashlib
import importlib.util
import inspect
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from modules.agent.infra.execution.hermes_worker_poc import pinned_hermes_patch


_FAKE_CHAT_HELPERS_SOURCE = """\
class _StreamingCall:
    def _handle_stream_error(self, error, attempt, max_retries):
        return True

    def _partial_stream_stub(self, error):
        return "partial-stub"
"""
_FAKE_TURN_API_ERROR_SOURCE = """\
class ApiErrorVerdict:
    def __init__(self, **values):
        self.__dict__.update(values)

def classify_api_error(error, **_kwargs):
    return error.classified

def abort_turn_on_interrupt(agent, messages, conversation_history, api_call_count, **kwargs):
    return {"failure_reason": "interrupted", "failure_retryable": False}

def settle_delivered_partial(agent, messages, user_index):
    return agent.delivered

def max_retries_exhausted_result(agent, api_error, classified, **kwargs):
    return {
        "failure_reason": classified.reason.value,
        "failure_retryable": classified.retryable,
        "terminal_helper": "retryable",
        "delivered": kwargs["delivered"],
    }

def nonretryable_client_error_result(agent, api_error, classified, **kwargs):
    return {
        "failure_reason": classified.reason.value,
        "failure_retryable": classified.retryable,
        "terminal_helper": "nonretryable",
        "delivered": kwargs["delivered"],
    }

def handle_api_error(agent, **kwargs):
    return "original-handler"
"""
_FAKE_CONVERSATION_LOOP_SOURCE = """\
from agent.turn_api_error import handle_api_error
"""


def _load_module(name: str, source_file: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, source_file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_fake_hermes_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, ModuleType, ModuleType, ModuleType, ModuleType]:
    source_root = tmp_path / "hermes"
    package = source_root / "agent"
    package.mkdir(parents=True)
    chat_file = package / "chat_completion_helpers.py"
    chat_file.write_text(_FAKE_CHAT_HELPERS_SOURCE, encoding="utf-8")
    turn_error_file = package / "turn_api_error.py"
    turn_error_file.write_text(_FAKE_TURN_API_ERROR_SOURCE, encoding="utf-8")
    conversation_loop_file = package / "conversation_loop.py"
    conversation_loop_file.write_text(_FAKE_CONVERSATION_LOOP_SOURCE, encoding="utf-8")

    agent_package = ModuleType("agent")
    agent_package.__path__ = [str(package)]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent", agent_package)
    chat_module = _load_module("agent.chat_completion_helpers", chat_file)
    monkeypatch.setitem(sys.modules, "agent.chat_completion_helpers", chat_module)
    turn_error_module = _load_module("agent.turn_api_error", turn_error_file)
    monkeypatch.setitem(sys.modules, "agent.turn_api_error", turn_error_module)
    conversation_loop_module = _load_module("agent.conversation_loop", conversation_loop_file)
    monkeypatch.setitem(sys.modules, "agent.conversation_loop", conversation_loop_module)

    fallback_notice = ModuleType("agent.fallback_notice")
    fallback_notice.calls = []  # type: ignore[attr-defined]

    def record_fallback_trigger(agent: Any, reason: Any, message: str) -> None:
        fallback_notice.calls.append((reason.value, message))  # type: ignore[attr-defined]

    fallback_notice.record_fallback_trigger = record_fallback_trigger  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent.fallback_notice", fallback_notice)
    interpreter_shutdown = ModuleType("agent.interpreter_shutdown")
    interpreter_shutdown.interpreter_shutting_down = lambda _error: False  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent.interpreter_shutdown", interpreter_shutdown)
    monkeypatch.setattr(pinned_hermes_patch, "_hermes_api_error_module", None)
    monkeypatch.setattr(pinned_hermes_patch, "_original_handle_api_error", None)

    monkeypatch.setattr(
        pinned_hermes_patch,
        "_CHAT_HELPERS_FILE_SHA256",
        hashlib.sha256(chat_file.read_bytes()).hexdigest(),
    )
    stream_source = inspect.getsource(chat_module._StreamingCall._handle_stream_error)
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_STREAM_ERROR_METHOD_SHA256",
        hashlib.sha256(stream_source.encode("utf-8")).hexdigest(),
    )
    partial_source = inspect.getsource(chat_module._StreamingCall._partial_stream_stub)
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_PARTIAL_STREAM_STUB_METHOD_SHA256",
        hashlib.sha256(partial_source.encode("utf-8")).hexdigest(),
    )
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_TURN_ERROR_SOURCE_DIGEST",
        hashlib.sha256(turn_error_file.read_bytes()).hexdigest(),
    )
    handler_source = inspect.getsource(turn_error_module.handle_api_error)
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_API_ERROR_HANDLER_METHOD_SHA256",
        hashlib.sha256(handler_source.encode("utf-8")).hexdigest(),
    )
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_CONVERSATION_LOOP_FILE_SHA256",
        hashlib.sha256(conversation_loop_file.read_bytes()).hexdigest(),
    )
    return source_root, chat_module, turn_error_module, conversation_loop_module, fallback_notice


def _api_error_call(
    handler: Any, *, reason: str, retryable: bool, interrupted: bool = False
) -> Any:
    hooks: list[dict[str, Any]] = []
    agent = SimpleNamespace(
        provider="openai",
        model="fixture-model",
        base_url="http://127.0.0.1:9000/v1",
        api_key="synthetic-key",
        context_compressor=None,
        thinking_callback=None,
        delivered="visible partial",
        _interrupt_requested=interrupted,
        _clean_error_message=lambda error: error,
        _summarize_api_error=lambda _error: "redacted fixture error",
        _invoke_api_request_error_hook=lambda **values: hooks.append(values),
    )
    error = SimpleNamespace(
        status_code=402 if reason == "billing" else 429,
        classified=SimpleNamespace(reason=SimpleNamespace(value=reason), retryable=retryable),
    )
    verdict = handler(
        agent,
        api_error=error,
        _retry=object(),
        thinking_spinner=None,
        messages=[{"role": "assistant", "content": "visible partial"}],
        api_messages=[{"role": "user", "content": "synthetic prompt"}],
        api_kwargs={"model": "fixture-model"},
        system_message="system",
        active_system_prompt="system",
        conversation_history=[],
        approx_tokens=12,
        retry_count=0,
        max_retries=1,
        compression_attempts=0,
        max_compression_attempts=0,
        api_call_count=1,
        api_request_id="synthetic-request",
        api_start_time=1.0,
        effective_task_id="synthetic-task",
        turn_id="synthetic-turn",
        current_turn_user_idx=0,
    )
    return verdict, hooks, error


def test_pinned_hermes_patch_installs_worker_terminal_handlers_atomically_and_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root, chat, turn_error, conversation_loop, fallback_notice = _install_fake_hermes_source(
        tmp_path, monkeypatch
    )
    original_handler = turn_error.handle_api_error
    assert conversation_loop.handle_api_error is original_handler

    patch_id = pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
        hermes_source=source_root,
        source_revision=pinned_hermes_patch.HERMES_PIN,
    )

    assert patch_id == pinned_hermes_patch.PATCH_ID
    stream_call = chat._StreamingCall()
    stream_call.result = {}
    original_error = RuntimeError("synthetic HTTP 402")
    assert stream_call._handle_stream_error(original_error, 0, 2) is False
    assert stream_call.result["error"] is original_error
    assert chat._StreamingCall._handle_stream_error.__woobe_patch_id__ == patch_id
    with pytest.raises(RuntimeError) as partial_error:
        stream_call._partial_stream_stub(original_error)
    assert partial_error.value is original_error
    assert chat._StreamingCall._partial_stream_stub.__woobe_patch_id__ == patch_id
    assert turn_error.handle_api_error is conversation_loop.handle_api_error
    assert turn_error.handle_api_error.__woobe_patch_id__ == patch_id
    assert turn_error.handle_api_error is not original_handler

    billing, billing_hooks, _ = _api_error_call(
        conversation_loop.handle_api_error, reason="billing", retryable=False
    )
    assert billing.action == "return"
    assert billing.result == {
        "failure_reason": "billing",
        "failure_retryable": False,
        "terminal_helper": "nonretryable",
        "delivered": "visible partial",
    }
    assert billing_hooks[0]["reason"] == "billing"
    assert fallback_notice.calls == [("billing", "redacted fixture error")]

    retryable, retryable_hooks, _ = _api_error_call(
        conversation_loop.handle_api_error, reason="rate_limit", retryable=True
    )
    assert retryable.result["terminal_helper"] == "retryable"
    assert retryable.result["failure_reason"] == "rate_limit"
    assert retryable.result["failure_retryable"] is True
    assert retryable.result["delivered"] == "visible partial"
    assert retryable_hooks[0]["reason"] == "rate_limit"

    cancelled, _, _ = _api_error_call(
        conversation_loop.handle_api_error,
        reason="rate_limit",
        retryable=True,
        interrupted=True,
    )
    assert cancelled.result == {
        "failure_reason": "interrupted",
        "failure_retryable": False,
    }
    assert cancelled.action == "return"
    assert pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
        hermes_source=source_root,
        source_revision=pinned_hermes_patch.HERMES_PIN,
    ) == patch_id
    assert turn_error.handle_api_error is conversation_loop.handle_api_error
    assert fallback_notice.calls == [
        ("billing", "redacted fixture error"),
        ("rate_limit", "redacted fixture error"),
        ("rate_limit", "redacted fixture error"),
    ]


def test_pinned_hermes_patch_rejects_unregistered_revision_before_import(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_verified_target",
        lambda **_kwargs: pytest.fail("an unsupported source revision must fail before importing Hermes"),
    )

    with pytest.raises(pinned_hermes_patch.HermesPinnedPatchError, match="registered source pin"):
        pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
            hermes_source=tmp_path,
            source_revision="0" * 40,
        )


@pytest.mark.parametrize(
    ("digest_name", "message"),
    [
        ("_STREAM_ERROR_METHOD_SHA256", "method does not match"),
        ("_PARTIAL_STREAM_STUB_METHOD_SHA256", "method does not match"),
        ("_API_ERROR_HANDLER_METHOD_SHA256", "method does not match"),
    ],
)
def test_pinned_hermes_patch_rejects_changed_target_before_any_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    digest_name: str,
    message: str,
) -> None:
    source_root, chat, turn_error, conversation_loop, _ = _install_fake_hermes_source(
        tmp_path, monkeypatch
    )
    original_stream_handler = chat._StreamingCall._handle_stream_error
    original_partial_handler = chat._StreamingCall._partial_stream_stub
    original_api_handler = turn_error.handle_api_error
    monkeypatch.setattr(pinned_hermes_patch, digest_name, "0" * 64)

    with pytest.raises(pinned_hermes_patch.HermesPinnedPatchError, match=message):
        pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
            hermes_source=source_root,
            source_revision=pinned_hermes_patch.HERMES_PIN,
        )

    assert chat._StreamingCall._handle_stream_error is original_stream_handler
    assert chat._StreamingCall._partial_stream_stub is original_partial_handler
    assert turn_error.handle_api_error is original_api_handler
    assert conversation_loop.handle_api_error is original_api_handler


def test_pinned_hermes_patch_rejects_unexpected_conversation_loop_binding_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root, chat, turn_error, conversation_loop, _ = _install_fake_hermes_source(
        tmp_path, monkeypatch
    )
    original_stream_handler = chat._StreamingCall._handle_stream_error
    original_partial_handler = chat._StreamingCall._partial_stream_stub
    original_api_handler = turn_error.handle_api_error
    conversation_loop.handle_api_error = lambda *_args, **_kwargs: "different handler"

    with pytest.raises(pinned_hermes_patch.HermesPinnedPatchError, match="method does not match"):
        pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
            hermes_source=source_root,
            source_revision=pinned_hermes_patch.HERMES_PIN,
        )

    assert chat._StreamingCall._handle_stream_error is original_stream_handler
    assert chat._StreamingCall._partial_stream_stub is original_partial_handler
    assert turn_error.handle_api_error is original_api_handler
