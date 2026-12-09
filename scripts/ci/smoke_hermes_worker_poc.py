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
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERMES_PIN = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
PROMPT = "Return the exact phrase: Hermes fake-provider single turn passed."
EXPECTED = "Hermes fake-provider single turn passed."
RELEASE_MARKER = "WHF_PROFILE_RELEASE_V1"
DRAFT_V1_MARKER = "WHF_PROFILE_DRAFT_V1"
DRAFT_V2_MARKER = "WHF_PROFILE_DRAFT_V2"
SMOKE_BEHAVIOR = {
    "schema_version": 1,
    "objective": "Preserve the profile marker provided in the immutable SOUL asset.",
    "responsibilities": [],
    "allowed_behaviors": [],
    "disallowed_behaviors": [],
    "operating_instructions": "Use only the synthetic local fake provider.",
    "response_guidelines": "Be concise.",
    "additional_instructions": "",
}


class FakeProviderHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    observed_requests: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _record_request(self, *, model: Any = None, tools: Any = None, messages: Any = None) -> None:
        self.observed_requests.append({
            "method": self.command,
            "path": self.path,
            "host": self.headers.get("Host"),
            "model": model,
            "tools": tools,
            "messages": messages,
        })

    def do_GET(self) -> None:
        self._record_request()
        self.send_error(404)

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(size))
        self._record_request(
            model=request.get("model"), tools=request.get("tools"), messages=request.get("messages")
        )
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
    from modules.agent.infra.execution.hermes_worker_poc.protocol import (
        HermesConversationMessage,
        HermesExecutionEnvelope,
    )
    from modules.agent.infra.execution.hermes_worker_poc.profile_materializer import HermesProfileMaterializer
    from modules.agent.infra.execution.hermes_worker_poc.runner import HermesProcessRunner
    from modules.agent.infra.execution.hermes_worker_poc.source_pin import verify_registered_hermes_source

    source_fingerprint = verify_registered_hermes_source(hermes_source, HERMES_PIN)
    runner = HermesProcessRunner(python_executable=hermes_python, hermes_source=hermes_source)
    with tempfile.TemporaryDirectory(prefix="whf227-profiles-") as storage_root:
        materializer = HermesProfileMaterializer(storage_root)

        def source(objective_marker: str) -> dict[str, Any]:
            behavior = {**SMOKE_BEHAVIOR, "objective": f"{SMOKE_BEHAVIOR['objective']} {objective_marker}"}
            return {
                "project_id": "synthetic-project-scope",
                "agent_id": "synthetic-agent",
                "provider": "openai",
                "model": "fake-model",
                "base_url": endpoint,
                "name": "Hermes managed profile smoke",
                "description": "Hermes WHF-006 profile lifecycle fixture",
                "behavior_spec": behavior,
                "system_prompt": "",
            }

        release_snapshot = source(RELEASE_MARKER)
        frozen_release = materializer.materialize(
            release_snapshot,
            release_id="synthetic-release-v1",
            scope_id="synthetic-session-one",
            environment="staging",
            credential_handle="synthetic-credential-handle-release",
        )
        draft_snapshot = source(DRAFT_V1_MARKER)
        draft_v1 = materializer.materialize(
            draft_snapshot,
            release_id="synthetic-draft",
            scope_id="synthetic-session-one",
            environment="draft",
            credential_handle="synthetic-credential-handle-draft",
        )
        release_digest = frozen_release.asset_digest
        release_soul = frozen_release.soul_path.read_bytes()

        draft_snapshot["behavior_spec"] = {**SMOKE_BEHAVIOR, "objective": f"Updated {DRAFT_V2_MARKER}"}
        draft_v2 = materializer.materialize(
            draft_snapshot,
            release_id="synthetic-draft",
            scope_id="synthetic-session-one",
            environment="draft",
            credential_handle="synthetic-credential-handle-draft",
        )
        if frozen_release.asset_digest != release_digest or frozen_release.soul_path.read_bytes() != release_soul:
            raise SystemExit("editing Draft mutated immutable Release assets")
        if draft_v1.asset_digest == draft_v2.asset_digest or draft_v1.state_root == draft_v2.state_root:
            raise SystemExit("a changed Draft reused its previous profile revision/state root")

        events: list[str] = []
        results = []
        for request_id, scope_id, profile in (
            ("whf227-release-run", "synthetic-scope-release", frozen_release),
            ("whf227-draft-run", "synthetic-scope-draft", draft_v2),
        ):
            envelope = HermesExecutionEnvelope(
                request_id=request_id,
                scope_id=scope_id,
                provider="openai",
                model="fake-model",
                base_url=endpoint,
                prompt=PROMPT,
                deadline_seconds=60.0,
                conversation_history=(
                    HermesConversationMessage("user", "Earlier synthetic question."),
                    HermesConversationMessage("assistant", "Earlier synthetic answer."),
                ),
            )
            result = await runner.execute(
                envelope,
                provider_api_key="fake-only-whf227-key",
                profile=profile,
                on_event=lambda event: events.append(event.name),
            )
            results.append(result)
        materializer.cleanup_scope(frozen_release)
        materializer.cleanup_scope(draft_v1)
        materializer.cleanup_scope(draft_v2)
    return {
        "statuses": [result.status for result in results],
        "outputs": [result.output for result in results],
        "error_codes": [result.error_code for result in results],
        "event_names": events,
        "release_digest": release_digest,
        "draft_v1_digest": draft_v1.asset_digest,
        "draft_v2_digest": draft_v2.asset_digest,
        "hermes_source_python_sha256": source_fingerprint,
    }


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
        ("GET", "/api/v1/models"): 2,
        ("GET", "/api/tags"): 2,
        ("GET", "/v1/props"): 2,
        ("GET", "/props"): 2,
        ("GET", "/version"): 2,
        ("GET", "/v1/models"): 4,
        ("GET", "/models"): 2,
        ("POST", "/api/show"): 2,
        ("POST", "/v1/chat/completions"): 2,
    })
    if request_counts != expected_request_counts:
        raise SystemExit(f"unexpected fake-endpoint probe set or count; observed={requests}")
    expected_host = f"127.0.0.1:{server.server_port}"
    if any(request["host"] != expected_host for request in requests):
        raise SystemExit(f"a Hermes request reached a host other than the fake provider {expected_host}: {requests}")
    if chat_requests[0]["tools"] not in (None, []):
        raise SystemExit("Hermes exposed tools to the fake provider")
    if summary["statuses"] != ["completed", "completed"] or summary["outputs"] != [EXPECTED, EXPECTED]:
        raise SystemExit(f"Hermes profile smoke failed: {summary}, chat_requests={chat_requests}")
    prompt_payloads = [json.dumps(request["messages"], ensure_ascii=False) for request in chat_requests]
    if not any(RELEASE_MARKER in payload for payload in prompt_payloads):
        raise SystemExit("the frozen Release SOUL was not loaded into the Hermes request")
    if not any(DRAFT_V2_MARKER in payload for payload in prompt_payloads):
        raise SystemExit("the updated Draft SOUL was not loaded after restarting the worker")
    if any(DRAFT_V1_MARKER in payload for payload in prompt_payloads):
        raise SystemExit("the superseded Draft SOUL leaked into a worker")
    if any("Earlier synthetic question." not in payload for payload in prompt_payloads):
        raise SystemExit("the Woobe conversation history was not mapped into the Hermes request")
    if summary["event_names"] != [
        "worker.started",
        "assistant.delta",
        "worker.started",
        "assistant.delta",
    ]:
        raise SystemExit(f"Hermes POC smoke emitted unexpected events: {summary['event_names']}")
    summary.pop("error_codes")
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
