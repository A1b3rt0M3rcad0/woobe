#!/usr/bin/env python3
"""Run one Hermes v1.0.0 turn against a local, synthetic OpenAI-compatible server.

Example:
    uv run python scripts/ci/smoke_hermes_worker_poc.py \
      --hermes-source /tmp/hermes-upstream \
      --hermes-python /tmp/hermes-whf225-venv/bin/python
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERMES_PIN = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
PROMPT = "Return the exact phrase: Hermes fake-provider single turn passed."
EXPECTED = "Hermes fake-provider single turn passed."


class FakeProviderHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    observed_requests: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _record_request(self, *, model: Any = None, tools: Any = None) -> None:
        self.observed_requests.append({
            "method": self.command,
            "path": self.path,
            "host": self.headers.get("Host"),
            "model": model,
            "tools": tools,
        })

    def do_GET(self) -> None:
        self._record_request()
        self.send_error(404)

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(size))
        self._record_request(model=request.get("model"), tools=request.get("tools"))
        if self.path != "/v1/chat/completions" or request.get("model") != "fake-model":
            self.send_error(404)
            return
        if request.get("stream"):
            chunks = [
                {
                    "id": "chatcmpl-whf-poc",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "fake-model",
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": EXPECTED}, "finish_reason": None}],
                },
                {
                    "id": "chatcmpl-whf-poc",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "fake-model",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            ]
            payload = b"".join(
                b"data: " + json.dumps(chunk, separators=(",", ":")).encode() + b"\n\n" for chunk in chunks
            ) + b"data: [DONE]\n\n"
            content_type = "text/event-stream"
        else:
            payload = json.dumps(
                {
                    "id": "chatcmpl-whf-poc",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "fake-model",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": EXPECTED}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 7, "total_tokens": 15},
                },
                separators=(",", ":"),
            ).encode()
            content_type = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)


def _verify_pin(source: Path) -> None:
    import subprocess

    head = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "-C", str(source), "status", "--porcelain"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if head != HERMES_PIN or dirty:
        raise SystemExit(f"Hermes source must be clean at {HERMES_PIN}; observed head={head}, dirty={bool(dirty)}")


async def _execute(hermes_source: Path, hermes_python: Path, endpoint: str) -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "packages" / "woobe-core" / "src"))
    from modules.agent.infra.execution.hermes_worker_poc.protocol import HermesExecutionEnvelope
    from modules.agent.infra.execution.hermes_worker_poc.runner import HermesProcessRunner

    runner = HermesProcessRunner(python_executable=hermes_python, hermes_source=hermes_source)
    envelope = HermesExecutionEnvelope(
        request_id="whf004-fake-provider-smoke",
        scope_id="synthetic-scope-a",
        provider="openai",
        model="fake-model",
        base_url=endpoint,
        prompt=PROMPT,
        deadline_seconds=60.0,
    )
    events: list[str] = []
    result = await runner.execute(envelope, provider_api_key="fake-only-whf004-key", on_event=lambda event: events.append(event.name))
    return {"status": result.status, "output": result.output, "error_code": result.error_code, "event_names": events}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-source", required=True, type=Path)
    parser.add_argument("--hermes-python", required=True, type=Path)
    args = parser.parse_args()
    hermes_source = args.hermes_source.resolve()
    hermes_python = args.hermes_python.absolute()
    if not hermes_python.is_file() or not hermes_source.is_dir():
        raise SystemExit("Hermes Python executable or source directory is unavailable")
    _verify_pin(hermes_source)

    FakeProviderHandler.observed_requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeProviderHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="whf004-fake-provider", daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/v1"
    try:
        summary = asyncio.run(_execute(hermes_source, hermes_python, endpoint))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    requests = FakeProviderHandler.observed_requests
    chat_requests = [
        request for request in requests if request["method"] == "POST" and request["path"] == "/v1/chat/completions"
    ]
    request_counts = Counter((request["method"], request["path"]) for request in requests)
    expected_request_counts = Counter({
        ("GET", "/api/v1/models"): 1,
        ("GET", "/api/tags"): 1,
        ("GET", "/v1/props"): 1,
        ("GET", "/props"): 1,
        ("GET", "/version"): 1,
        ("GET", "/v1/models"): 2,
        ("GET", "/models"): 1,
        ("POST", "/api/show"): 1,
        ("POST", "/v1/chat/completions"): 1,
    })
    if request_counts != expected_request_counts:
        raise SystemExit(f"unexpected fake-endpoint probe set or count; observed={requests}")
    expected_host = f"127.0.0.1:{server.server_port}"
    if any(request["host"] != expected_host for request in requests):
        raise SystemExit(f"a Hermes request reached a host other than the fake provider {expected_host}: {requests}")
    if chat_requests[0]["tools"] not in (None, []):
        raise SystemExit("Hermes exposed tools to the fake provider")
    if summary["status"] != "completed" or summary["output"] != EXPECTED:
        raise SystemExit(
            "Hermes POC smoke failed with "
            f"status={summary['status']}, code={summary['error_code']}, chat_request={chat_requests[0]}"
        )
    if summary["event_names"] != ["worker.started"]:
        raise SystemExit(f"Hermes POC smoke emitted unexpected events: {summary['event_names']}")
    summary.pop("error_code")
    print(json.dumps({
        "hermes_commit": HERMES_PIN,
        "fake_provider_host": expected_host,
        "chat_completion_requests": len(chat_requests),
        "local_http_requests": [
            {"method": request["method"], "path": request["path"], "host": request["host"]}
            for request in requests
        ],
        **summary,
    }, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
