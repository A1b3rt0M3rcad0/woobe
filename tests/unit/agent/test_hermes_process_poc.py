from __future__ import annotations

import asyncio
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
import sys
import textwrap
from pathlib import Path

import pytest

from modules.agent.infra.execution.hermes_worker_poc.protocol import (
    HermesConversationMessage,
    HermesExecutionEnvelope,
    HermesExecutionEvent,
    HermesExecutionResult,
    HermesProtocolError,
    parse_json_frame,
)
from modules.agent.infra.execution.hermes_worker_poc.runner import (
    HermesProcessRunner,
    HermesWorkerCancelled,
    HermesWorkerTimeout,
)
from modules.agent.infra.execution.hermes_worker_poc import worker as hermes_worker


def request(
    *,
    request_id: str = "run-a",
    scope_id: str = "scope-a",
    prompt: str = "hello",
    history: tuple[HermesConversationMessage, ...] = (),
    temperature: float = 0.2,
    max_output_tokens: int = 1000,
) -> HermesExecutionEnvelope:
    return HermesExecutionEnvelope(
        request_id=request_id,
        scope_id=scope_id,
        provider="openai",
        model="fake-model",
        base_url="http://127.0.0.1:8765/v1",
        prompt=prompt,
        deadline_seconds=5.0,
        conversation_history=history,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    )


def write_probe_worker(path: Path) -> Path:
    path.write_text(
        textwrap.dedent(
            """
            import hashlib
            import json
            import os
            import sys
            from pathlib import Path

            frame = json.loads(sys.stdin.readline())
            def emit(value):
                print(json.dumps(value, separators=(",", ":")), flush=True)
            emit({"kind":"event","schema_version":frame["schema_version"],"request_id":frame["request_id"],
                  "event_id":"started-"+frame["request_id"],"source_sequence":1,
                  "name":"worker.started","data":{}})
            def digest(value):
                return hashlib.sha256(value.encode()).hexdigest()
            probe = {
                "home": digest(os.environ["HOME"]),
                "hermes_home": digest(os.environ["HERMES_HOME"]),
                "cwd": digest(os.getcwd()),
                "secret": digest(os.environ["OPENAI_API_KEY"]),
                "scope": frame["scope_id"],
                "ambient_present": "WHF_AMBIENT_CANARY" in os.environ,
                "cloud_ambient_present": "AWS_SECRET_ACCESS_KEY" in os.environ,
                "proxy_ambient_present": "HTTPS_PROXY" in os.environ,
                "database_ambient_present": "DATABASE_URL" in os.environ,
                "safe_mode": os.environ.get("HERMES_SAFE_MODE"),
                "hermes_source": os.environ.get("WHF_HERMES_SOURCE"),
                "stream_retries": os.environ.get("HERMES_STREAM_RETRIES"),
                "hermes_revision": os.environ.get("WHF_HERMES_SOURCE_REVISION"),
            }
            emit({"kind":"result","schema_version":frame["schema_version"],"request_id":frame["request_id"],
                  "scope_id":frame["scope_id"],"status":"completed",
                  "output":json.dumps(probe,sort_keys=True),"error_code":None})
            """
        ),
        encoding="utf-8",
    )
    return path


def write_escaped_secret_event_worker(path: Path) -> Path:
    path.write_text(
        textwrap.dedent(
            """
            import json
            import os
            import sys

            frame = json.loads(sys.stdin.readline())
            event = {
                "kind": "event", "schema_version": frame["schema_version"],
                "request_id": frame["request_id"], "event_id": "secret-event",
                "source_sequence": 1, "name": "worker.started",
                "data": {"detail": "prefix" + os.environ["OPENAI_API_KEY"] + "suffix"},
            }
            encoded = json.dumps(event, separators=(",", ":"))
            assert os.environ["OPENAI_API_KEY"].encode() not in encoded.encode()
            print(encoded, flush=True)
            """
        ),
        encoding="utf-8",
    )
    return path


def write_slow_child_worker(path: Path) -> Path:
    path.write_text(
        textwrap.dedent(
            """
            import json
            import os
            import subprocess
            import sys
            import time

            frame = json.loads(sys.stdin.readline())
            late_url = frame["base_url"].replace("/v1", "/late")
            code = (
                "import time,urllib.request; time.sleep(0.4); "
                "urllib.request.urlopen(" + repr(late_url) + ",timeout=1).read()"
            )
            subprocess.Popen([sys.executable, "-c", code])
            print(json.dumps({"kind":"event","schema_version":frame["schema_version"],
                "request_id":frame["request_id"],"event_id":"started-"+frame["request_id"],
                "source_sequence":1,"name":"worker.started","data":{}},separators=(",",":")),flush=True)
            time.sleep(30)
            """
        ),
        encoding="utf-8",
    )
    return path


def write_result_with_child_worker(path: Path) -> Path:
    path.write_text(
        textwrap.dedent(
            """
            import json
            import subprocess
            import sys

            frame = json.loads(sys.stdin.readline())
            late_url = frame["base_url"].replace("/v1", "/late")
            code = (
                "import time,urllib.request; time.sleep(0.4); "
                "urllib.request.urlopen(" + repr(late_url) + ",timeout=1).read()"
            )
            subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            def emit(value):
                print(json.dumps(value,separators=(",",":")),flush=True)
            emit({"kind":"event","schema_version":frame["schema_version"],"request_id":frame["request_id"],
                  "event_id":"started-"+frame["request_id"],"source_sequence":1,
                  "name":"worker.started","data":{}})
            emit({"kind":"result","schema_version":frame["schema_version"],"request_id":frame["request_id"],
                  "scope_id":frame["scope_id"],"status":"completed","output":"done","error_code":None})
            """
        ),
        encoding="utf-8",
    )
    return path


def write_deadline_worker(path: Path, pid_path: Path) -> Path:
    path.write_text(
        textwrap.dedent(
            f"""
            import json
            import os
            import sys
            import time
            from pathlib import Path

            frame = json.loads(sys.stdin.readline())
            Path({str(pid_path)!r}).write_text(str(os.getpid()), encoding="utf-8")
            time.sleep(30)
            """
        ),
        encoding="utf-8",
    )
    return path


def test_envelope_roundtrips_and_has_no_credential_or_callback_fields() -> None:
    envelope = request(
        history=(
            HermesConversationMessage("user", "synthetic earlier question"),
            HermesConversationMessage("assistant", "synthetic earlier answer"),
        )
    )

    encoded = envelope.to_json_line()
    decoded = HermesExecutionEnvelope.from_json_line(encoded)

    assert decoded == envelope
    assert "OPENAI_API_KEY" not in encoded
    assert "api_key" not in encoded
    assert "callback" not in encoded
    assert "protected_context" not in encoded
    assert "synthetic earlier question" in encoded

    event = HermesExecutionEvent(
        request_id="run-a", event_id="event-a", source_sequence=1, name="worker.started", data={"scope": "scope-a"}
    )
    assert HermesExecutionEvent.from_mapping(event.to_mapping()) == event
    result = HermesExecutionResult(
        request_id="run-a", scope_id="scope-a", status="completed", output="done", error_code=None
    )
    assert HermesExecutionResult.from_mapping(result.to_mapping()) == result


def test_v2_request_frames_keep_documented_default_model_options() -> None:
    current = request(temperature=0.7, max_output_tokens=512).to_mapping()
    current["schema_version"] = 2
    current.pop("temperature")
    current.pop("max_output_tokens")

    decoded = HermesExecutionEnvelope.from_mapping(current)

    assert decoded.temperature == 0.2
    assert decoded.max_output_tokens == 1000


@pytest.mark.parametrize(
    ("temperature", "max_output_tokens"),
    [
        (float("nan"), 1000),
        (2.1, 1000),
        (True, 1000),
        (0.2, True),
        (0.2, 0),
        (0.2, 131073),
    ],
)
def test_envelope_rejects_out_of_range_model_options(temperature, max_output_tokens) -> None:
    with pytest.raises(HermesProtocolError):
        request(temperature=temperature, max_output_tokens=max_output_tokens)


def test_conversation_history_rejects_roles_and_unbounded_content() -> None:
    with pytest.raises(HermesProtocolError, match="role"):
        HermesConversationMessage("system", "untrusted system context")
    with pytest.raises(HermesProtocolError, match="message limit"):
        request(history=tuple(HermesConversationMessage("user", "x") for _ in range(65)))


def test_worker_stream_deltas_remain_protocol_frames_during_upstream_log_redirect(
    monkeypatch,
) -> None:
    protocol_stdout = StringIO()
    redirected_stdout = StringIO()
    monkeypatch.setattr(hermes_worker, "_PROTOCOL_STDOUT", protocol_stdout)
    callback = hermes_worker._delta_callback(request())

    with redirect_stdout(redirected_stdout):
        callback("synthetic delta")

    assert redirected_stdout.getvalue() == ""
    event = HermesExecutionEvent.from_mapping(
        parse_json_frame(protocol_stdout.getvalue().strip())
    )
    assert event.name == "assistant.delta"
    assert event.source_sequence == 2
    assert event.data == {"text": "synthetic delta"}


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "request", "schema_version": 3},
        {"kind": "request", "schema_version": 2, "api_key": "must-not-cross-ipc"},
        {"kind": "request", "schema_version": 2, "callbacks": []},
    ],
)
def test_envelope_rejects_unknown_schema_and_sensitive_fields(payload: dict[str, object]) -> None:
    with pytest.raises(HermesProtocolError):
        HermesExecutionEnvelope.from_mapping(payload)


@pytest.mark.parametrize("base_url", ["http://[::1:8765/v1", "https://example.com/v1", "http://user@127.0.0.1:8765/v1"])
def test_envelope_rejects_malformed_ipv6_and_non_loopback_provider_urls(base_url: str) -> None:
    with pytest.raises(HermesProtocolError):
        HermesExecutionEnvelope(
            request_id="run-url",
            scope_id="scope-url",
            provider="openai",
            model="fake-model",
            base_url=base_url,
            prompt="hello",
            deadline_seconds=5.0,
        )


def test_json_frames_reject_duplicate_keys() -> None:
    with pytest.raises(HermesProtocolError, match="duplicate"):
        parse_json_frame('{"kind":"event","kind":"result"}')


def test_protocol_frames_reject_secret_bearing_events_and_malformed_results() -> None:
    with pytest.raises(HermesProtocolError, match="sensitive"):
        HermesExecutionEvent.from_mapping(
            {
                "kind": "event",
                "schema_version": 2,
                "request_id": "run-a",
                "event_id": "event-a",
                "source_sequence": 1,
                "name": "worker.started",
                "data": {"api_key": "must-not-cross-ipc"},
            }
        )

    with pytest.raises(HermesProtocolError):
        HermesExecutionResult.from_mapping(
            {
                "kind": "result",
                "schema_version": 2,
                "request_id": "run-a",
                "scope_id": "scope-a",
                "status": "completed",
                "output": 123,
                "error_code": None,
            }
        )


@pytest.mark.asyncio
async def test_request_rejects_secret_inside_json_escaped_prompt(tmp_path: Path) -> None:
    secret = "fake-only\tprovider-key"
    envelope = request(prompt=f"echo {secret}")
    encoded = envelope.to_json_line().encode("utf-8")
    assert secret.encode("utf-8") not in encoded
    assert secret in parse_json_frame(encoded[:-1])["prompt"]

    source = tmp_path / "hermes-source"
    source.mkdir()
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=write_probe_worker(tmp_path / "probe_worker.py"),
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    with pytest.raises(HermesProtocolError, match="cannot appear in request"):
        await runner.execute(envelope, provider_api_key=secret)


@pytest.mark.asyncio
async def test_event_rejects_json_escaped_secret_before_callback(tmp_path: Path) -> None:
    secret = "fake-only\tprovider-key"
    source = tmp_path / "hermes-source"
    source.mkdir()
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=write_escaped_secret_event_worker(tmp_path / "escaped_secret_worker.py"),
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    observed_events: list[HermesExecutionEvent] = []
    with pytest.raises(HermesProtocolError, match="contains provider credential"):
        await runner.execute(request(), provider_api_key=secret, on_event=observed_events.append)
    assert observed_events == []


@pytest.mark.asyncio
async def test_concurrent_scopes_get_distinct_home_cwd_and_secret_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper = write_probe_worker(tmp_path / "probe_worker.py")
    source = tmp_path / "hermes-source"
    source.mkdir()
    monkeypatch.setenv("WHF_AMBIENT_CANARY", "must-not-be-inherited")
    monkeypatch.setenv("OPENAI_API_KEY", "ambient-parent-key-must-not-be-used")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "ambient-cloud-key-must-not-be-inherited")
    monkeypatch.setenv("HTTPS_PROXY", "http://ambient-proxy.invalid:8888")
    monkeypatch.setenv("DATABASE_URL", "postgresql://ambient-database.invalid/woobe")
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=helper,
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    first_key = "fake-only-scope-a"
    second_key = "fake-only-scope-b"

    first, second = await asyncio.gather(
        runner.execute(request(request_id="run-a", scope_id="scope-a"), provider_api_key=first_key),
        runner.execute(request(request_id="run-b", scope_id="scope-b"), provider_api_key=second_key),
    )

    first_probe = json.loads(first.output)
    second_probe = json.loads(second.output)
    assert first.scope_id == "scope-a"
    assert second.scope_id == "scope-b"
    assert first_probe["scope"] == "scope-a"
    assert second_probe["scope"] == "scope-b"
    assert first_probe["secret"] == hashlib.sha256(first_key.encode()).hexdigest()
    assert second_probe["secret"] == hashlib.sha256(second_key.encode()).hexdigest()
    assert first_probe["home"] != second_probe["home"]
    assert first_probe["hermes_home"] != second_probe["hermes_home"]
    assert first_probe["cwd"] != second_probe["cwd"]
    assert first_probe["ambient_present"] is False
    assert second_probe["ambient_present"] is False
    assert first_probe["cloud_ambient_present"] is False
    assert second_probe["cloud_ambient_present"] is False
    assert first_probe["proxy_ambient_present"] is False
    assert second_probe["proxy_ambient_present"] is False
    assert first_probe["database_ambient_present"] is False
    assert second_probe["database_ambient_present"] is False
    assert first_probe["safe_mode"] == "1"
    assert second_probe["safe_mode"] == "1"
    assert first_probe["hermes_source"] == str(source)
    assert second_probe["hermes_source"] == str(source)
    assert first_probe["stream_retries"] == "0"
    assert second_probe["stream_retries"] == "0"
    assert first_probe["hermes_revision"] == "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
    assert second_probe["hermes_revision"] == "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
    assert first_key not in first.output and second_key not in second.output


@pytest.mark.asyncio
async def test_cancellation_kills_worker_process_group_without_late_http_effect(
    tmp_path: Path,
) -> None:
    late_requests: list[str] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_line = await reader.readline()
        while await reader.readline() not in (b"\r\n", b"\n", b""):
            pass
        late_requests.append(request_line.decode(errors="replace"))
        writer.write(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    helper = write_slow_child_worker(tmp_path / "slow_worker.py")
    source = tmp_path / "hermes-source"
    source.mkdir()
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=helper,
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    envelope = HermesExecutionEnvelope(
        request_id="run-cancel",
        scope_id="scope-cancel",
        provider="openai",
        model="fake-model",
        base_url=f"http://127.0.0.1:{port}/v1",
        prompt="synthetic cancellation probe",
        deadline_seconds=10.0,
    )
    started = asyncio.Event()

    def observe(event: HermesExecutionEvent) -> None:
        if event.name == "worker.started":
            started.set()

    task = asyncio.create_task(
        runner.execute(envelope, provider_api_key="fake-only-cancel-key", on_event=observe)
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=2.0)
        task.cancel()
        with pytest.raises(HermesWorkerCancelled):
            await task
        await asyncio.sleep(0.6)
        assert late_requests == []
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_deadline_terminates_worker_process(tmp_path: Path) -> None:
    pid_path = tmp_path / "worker.pid"
    helper = write_deadline_worker(tmp_path / "deadline_worker.py", pid_path)
    source = tmp_path / "hermes-source"
    source.mkdir()
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=helper,
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    envelope = HermesExecutionEnvelope(
        request_id="run-deadline",
        scope_id="scope-deadline",
        provider="openai",
        model="fake-model",
        base_url="http://127.0.0.1:8765/v1",
        prompt="synthetic deadline probe",
        deadline_seconds=0.2,
    )

    with pytest.raises(HermesWorkerTimeout):
        await runner.execute(envelope, provider_api_key="fake-only-deadline-key")
    assert pid_path.is_file()
    pid = int(pid_path.read_text(encoding="utf-8"))
    with pytest.raises(ProcessLookupError):
        import os

        os.kill(pid, 0)


@pytest.mark.asyncio
async def test_successful_result_stops_background_process_group_before_late_effect(
    tmp_path: Path,
) -> None:
    late_requests: list[str] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_line = await reader.readline()
        while await reader.readline() not in (b"\r\n", b"\n", b""):
            pass
        late_requests.append(request_line.decode(errors="replace"))
        writer.write(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    helper = write_result_with_child_worker(tmp_path / "result_child_worker.py")
    source = tmp_path / "hermes-source"
    source.mkdir()
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=helper,
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    envelope = HermesExecutionEnvelope(
        request_id="run-result-child",
        scope_id="scope-result-child",
        provider="openai",
        model="fake-model",
        base_url=f"http://127.0.0.1:{port}/v1",
        prompt="synthetic post-result cleanup probe",
        deadline_seconds=5.0,
    )
    try:
        result = await runner.execute(envelope, provider_api_key="fake-only-result-key")
        assert result.output == "done"
        await asyncio.sleep(0.6)
        assert late_requests == []
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_pinned_worker_entrypoint_uses_fake_agent_with_tools_disabled(
    tmp_path: Path,
) -> None:
    source = tmp_path / "fake-hermes-source"
    source.mkdir()
    (source / "run_agent.py").write_text(
        textwrap.dedent(
            """
            class AIAgent:
                def __init__(self, **kwargs):
                    assert kwargs["enabled_toolsets"] == []
                    assert kwargs["disabled_toolsets"] == []
                    assert kwargs["max_iterations"] == 1
                    assert kwargs["max_tokens"] == 512
                    assert kwargs["request_overrides"] == {"temperature": 0.7}
                    assert kwargs["skip_context_files"] is True
                    assert kwargs["skip_memory"] is True
                    assert kwargs["skip_background_review"] is True
                    self.callback = kwargs["stream_delta_callback"]
                    self.tools = []

                def run_conversation(self, prompt, *, conversation_history):
                    assert prompt == "synthetic worker prompt"
                    assert conversation_history == [
                        {"role": "user", "content": "synthetic earlier turn"}
                    ]
                    self.callback("synthetic fake-provider answer")
                    return {"completed": True, "final_response": "synthetic fake-provider answer"}

                def close(self):
                    return None
            """
        ),
        encoding="utf-8",
    )
    worker_wrapper = tmp_path / "fake_worker_entrypoint.py"
    woobe_core_source = Path(__file__).resolve().parents[3] / "packages" / "woobe-core" / "src"
    worker_wrapper.write_text(
        textwrap.dedent(
            f"""
            import sys
            sys.path.insert(0, {str(woobe_core_source)!r})
            from modules.agent.infra.execution.hermes_worker_poc import worker

            # This subprocess fixture is intentionally not the registered Hermes pin.
            # Stub only the pin patch gate so the test can exercise the worker's public
            # envelope/stream/result path with its fake AIAgent.
            worker.apply_pinned_hermes_single_request_patch = lambda **_kwargs: "test-fake-pin"
            worker.main()
            """
        ),
        encoding="utf-8",
    )
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        hermes_source=source,
        worker_entrypoint=worker_wrapper,
        isolation_parent=tmp_path,
    )
    envelope = request(
        request_id="worker-fake-agent",
        scope_id="worker-fake-agent-scope",
        prompt="synthetic worker prompt",
        history=(HermesConversationMessage("user", "synthetic earlier turn"),),
        temperature=0.7,
        max_output_tokens=512,
    )
    events: list[HermesExecutionEvent] = []

    result = await runner.execute(
        envelope,
        provider_api_key="fake-only-worker-key",
        on_event=events.append,
    )

    assert result.status == "completed"
    assert result.output == "synthetic fake-provider answer"
    assert [event.name for event in events] == ["worker.started", "assistant.delta"]
    assert events[1].data == {"text": "synthetic fake-provider answer"}


@pytest.mark.asyncio
async def test_cancelled_scope_does_not_cancel_concurrent_scope(tmp_path: Path) -> None:
    late_requests: list[str] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_line = await reader.readline()
        while await reader.readline() not in (b"\r\n", b"\n", b""):
            pass
        late_requests.append(request_line.decode(errors="replace"))
        writer.write(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    slow_worker = write_slow_child_worker(tmp_path / "slow_scope_worker.py")
    fast_worker = write_probe_worker(tmp_path / "fast_scope_worker.py")
    source = tmp_path / "hermes-source"
    source.mkdir()
    slow_runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=slow_worker,
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    fast_runner = HermesProcessRunner(
        python_executable=sys.executable,
        worker_entrypoint=fast_worker,
        hermes_source=source,
        isolation_parent=tmp_path,
    )
    slow_envelope = HermesExecutionEnvelope(
        request_id="run-cancelled",
        scope_id="scope-cancelled",
        provider="openai",
        model="fake-model",
        base_url=f"http://127.0.0.1:{port}/v1",
        prompt="synthetic concurrent cancellation probe",
        deadline_seconds=5.0,
    )
    fast_envelope = request(request_id="run-survivor", scope_id="scope-survivor")
    slow_started = asyncio.Event()
    fast_started = asyncio.Event()

    def observe_slow(event: HermesExecutionEvent) -> None:
        if event.name == "worker.started":
            slow_started.set()

    def observe_fast(event: HermesExecutionEvent) -> None:
        if event.name == "worker.started":
            fast_started.set()

    slow_task = asyncio.create_task(
        slow_runner.execute(slow_envelope, provider_api_key="fake-only-cancelled-scope", on_event=observe_slow)
    )
    fast_task: asyncio.Task[HermesExecutionResult] | None = None
    try:
        await asyncio.wait_for(slow_started.wait(), timeout=2.0)
        fast_task = asyncio.create_task(
            fast_runner.execute(fast_envelope, provider_api_key="fake-only-survivor-scope", on_event=observe_fast)
        )
        await asyncio.wait_for(fast_started.wait(), timeout=2.0)
        slow_task.cancel()
        with pytest.raises(HermesWorkerCancelled):
            await slow_task
        fast_result = await fast_task
        probe = json.loads(fast_result.output)
        assert fast_result.status == "completed"
        assert fast_result.scope_id == "scope-survivor"
        assert probe["scope"] == "scope-survivor"
        assert probe["secret"] == hashlib.sha256(b"fake-only-survivor-scope").hexdigest()
        await asyncio.sleep(0.6)
        assert late_requests == []
    finally:
        if not slow_task.done():
            slow_task.cancel()
            with pytest.raises(HermesWorkerCancelled):
                await slow_task
        if fast_task is not None and not fast_task.done():
            fast_task.cancel()
            with pytest.raises(HermesWorkerCancelled):
                await fast_task
        server.close()
        await server.wait_closed()
