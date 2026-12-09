"""Hermes v1.0.0 direct-library entrypoint for the POC subprocess."""

from __future__ import annotations

import contextlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

if __package__:
    from .protocol import MAX_FRAME_BYTES, HermesExecutionEnvelope, HermesExecutionEvent, HermesExecutionResult
    from .pinned_hermes_patch import apply_pinned_hermes_single_request_patch
else:
    # The POC launches this file directly, so establish only the package root
    # needed for the local protocol. Hermes itself remains on the explicit
    # PYTHONPATH supplied by the runner.
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
    from modules.agent.infra.execution.hermes_worker_poc.protocol import (
        MAX_FRAME_BYTES,
        HermesExecutionEnvelope,
        HermesExecutionEvent,
        HermesExecutionResult,
    )
    from modules.agent.infra.execution.hermes_worker_poc.pinned_hermes_patch import (
        apply_pinned_hermes_single_request_patch,
    )

_PROTOCOL_STDOUT = sys.stdout


def _emit(frame: dict[str, Any]) -> None:
    _PROTOCOL_STDOUT.write(json.dumps(frame, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
    _PROTOCOL_STDOUT.flush()


def _event(envelope: HermesExecutionEnvelope) -> HermesExecutionEvent:
    return HermesExecutionEvent(
        request_id=envelope.request_id,
        event_id=f"{envelope.request_id[:110]}:worker-started",
        source_sequence=1,
        name="worker.started",
        data={},
    )


def _delta_callback(envelope: HermesExecutionEnvelope):
    sequence = 1

    def emit_delta(text: object) -> None:
        nonlocal sequence
        if not isinstance(text, str) or not text:
            return
        # Keep every event comfortably below the strict frame byte limit, even
        # when Hermes hands the callback a large provider chunk.
        for offset in range(0, len(text), 1024):
            sequence += 1
            event = HermesExecutionEvent(
                request_id=envelope.request_id,
                event_id=f"{envelope.request_id[:96]}:delta:{sequence}",
                source_sequence=sequence,
                name="assistant.delta",
                data={"text": text[offset : offset + 1024]},
            )
            _emit(event.to_mapping())

    return emit_delta


def _write_result(envelope: HermesExecutionEnvelope, result: HermesExecutionResult) -> None:
    payload = json.dumps(result.to_mapping(), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(payload.encode("utf-8")) > MAX_FRAME_BYTES:
        result = HermesExecutionResult(
            request_id=envelope.request_id,
            scope_id=envelope.scope_id,
            status="failed",
            output="",
            error_code="worker_error",
        )
    _emit(result.to_mapping())


def _load_profile_soul() -> str | None:
    """Read the parent-materialized SOUL without enabling Hermes' ambient context loader."""
    hermes_home = os.environ.get("HERMES_HOME")
    if not hermes_home:
        return None
    home = Path(hermes_home)
    if home.is_symlink() or not home.is_dir():
        raise ValueError("materialized Hermes home is invalid")
    soul_path = home / "SOUL.md"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(soul_path, flags)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FRAME_BYTES:
            raise ValueError("materialized Hermes SOUL is not a bounded file")
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(fd, min(8192, MAX_FRAME_BYTES + 1 - total)):
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_FRAME_BYTES:
                raise ValueError("materialized Hermes SOUL exceeds the size limit")
        return b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)


def _provider_error_code(value: Any) -> str:
    """Classify only bounded transient status evidence; never expose error text."""
    if isinstance(value, dict):
        retry_reason = value.get("failure_reason")
        if value.get("failure_retryable") is True and retry_reason in {
            "rate_limit",
            "upstream_rate_limit",
            "overloaded",
            "server_error",
            "timeout",
        }:
            return "provider_retryable_error"
        status = next(
            (
                value.get(key)
                for key in ("status_code", "http_status", "status")
                if type(value.get(key)) is int
            ),
            None,
        )
    else:
        status = getattr(value, "status_code", None)
        if type(status) is not int:
            response = getattr(value, "response", None)
            status = getattr(response, "status_code", None)
    if type(status) is int and (status == 429 or 500 <= status <= 599):
        return "provider_retryable_error"
    if isinstance(value, (TimeoutError, ConnectionError)):
        return "provider_retryable_error"
    exception_type = type(value)
    exception_module = getattr(exception_type, "__module__", "")
    exception_name = getattr(exception_type, "__name__", "")
    if exception_module.split(".", 1)[0] == "openai" and exception_name in {
        "APIConnectionError",
        "APITimeoutError",
    }:
        return "provider_retryable_error"
    if exception_module == "httpx" and exception_name in {
        "ConnectError",
        "ConnectTimeout",
        "PoolTimeout",
        "ReadError",
        "ReadTimeout",
        "RemoteProtocolError",
        "TimeoutException",
        "WriteError",
        "WriteTimeout",
    }:
        return "provider_retryable_error"
    return "provider_error"


def main() -> int:
    try:
        request_bytes = sys.stdin.buffer.readline(MAX_FRAME_BYTES + 1)
        if not request_bytes or len(request_bytes) > MAX_FRAME_BYTES or not request_bytes.endswith(b"\n"):
            return 2
        if sys.stdin.buffer.read(1):
            return 2
        envelope = HermesExecutionEnvelope.from_json_line(request_bytes[:-1])
    except Exception:
        # Invalid frames are protocol failures; never echo the frame or exception.
        return 2

    _emit(_event(envelope).to_mapping())
    agent = None
    result = HermesExecutionResult(
        request_id=envelope.request_id,
        scope_id=envelope.scope_id,
        status="failed",
        output="",
        error_code="worker_error",
    )
    try:
        # The pin's documented direct API is run_agent.AIAgent.run_conversation.
        # stdout is reserved for JSONL frames; upstream logs stay in captured stderr.
        with contextlib.redirect_stdout(sys.stderr):
            from run_agent import AIAgent  # pyright: ignore[reportMissingImports]

            apply_pinned_hermes_single_request_patch(
                hermes_source=os.environ["WHF_HERMES_SOURCE"],
                source_revision=os.environ["WHF_HERMES_SOURCE_REVISION"],
            )

            profile_soul = _load_profile_soul()

            agent = AIAgent(
                base_url=envelope.base_url,
                api_key=os.environ["OPENAI_API_KEY"],
                provider=envelope.provider,
                model=envelope.model,
                max_tokens=envelope.max_output_tokens,
                request_overrides={"temperature": envelope.temperature},
                max_iterations=1,
                enabled_toolsets=[],
                disabled_toolsets=[],
                quiet_mode=True,
                stream_delta_callback=_delta_callback(envelope),
                ephemeral_system_prompt=profile_soul,
                skip_context_files=True,
                load_soul_identity=False,
                skip_memory=True,
                skip_background_review=True,
                save_trajectories=False,
                cwd=os.getcwd(),
            )
            # Empty enabled_toolsets is defense in depth, not a UI preference.
            # Fail closed if this pinned revision exposes any tool to the model.
            tools = getattr(agent, "tools", None)
            if not isinstance(tools, list) or tools:
                result = HermesExecutionResult(
                    request_id=envelope.request_id,
                    scope_id=envelope.scope_id,
                    status="failed",
                    output="",
                    error_code="tools_not_empty",
                )
            else:
                turn = agent.run_conversation(
                    envelope.prompt,
                    conversation_history=[
                        message.to_mapping()
                        for message in envelope.conversation_history
                    ],
                )
                output = turn.get("final_response") if isinstance(turn, dict) else None
                completed = isinstance(turn, dict) and turn.get("completed") is True
                if completed and isinstance(output, str) and len(output) <= 48 * 1024:
                    result = HermesExecutionResult(
                        request_id=envelope.request_id,
                        scope_id=envelope.scope_id,
                        status="completed",
                        output=output,
                        error_code=None,
                    )
                else:
                    result = HermesExecutionResult(
                        request_id=envelope.request_id,
                        scope_id=envelope.scope_id,
                        status="failed",
                        output="",
                        error_code=_provider_error_code(turn),
                    )
    except Exception as exc:
        # Provider messages and upstream exceptions can include secrets. The POC
        # emits only a bounded error code, never raw upstream text or traceback.
        result = HermesExecutionResult(
            request_id=envelope.request_id,
            scope_id=envelope.scope_id,
            status="failed",
            output="",
            error_code=_provider_error_code(exc),
        )
    finally:
        if agent is not None:
            with contextlib.redirect_stdout(sys.stderr):
                try:
                    agent.close()
                except Exception:
                    pass

    _write_result(envelope, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
