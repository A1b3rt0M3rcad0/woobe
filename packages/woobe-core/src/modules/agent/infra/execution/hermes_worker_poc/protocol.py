"""Small, strict JSONL protocol for the isolated Hermes POC.

No Hermes classes cross this boundary. Credentials and callbacks are supplied
to the launcher separately, never encoded in a request, event, or result.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlsplit

SCHEMA_VERSION = 3
_READABLE_SCHEMA_VERSIONS = frozenset({2, SCHEMA_VERSION})
MAX_FRAME_BYTES = 64 * 1024
MAX_PROMPT_CHARS = 16 * 1024
MAX_OUTPUT_CHARS = 48 * 1024
MAX_HISTORY_MESSAGES = 64
MAX_HISTORY_CHARS = 48 * 1024
MAX_EVENT_DATA_BYTES = 8 * 1024
MAX_DEADLINE_SECONDS = 300.0

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_NAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,95}$")
_ERROR_CODES = frozenset(
    {
        "provider_error",
        "provider_retryable_error",
        "worker_error",
        "tools_not_empty",
    }
)
_SENSITIVE_KEY_PARTS = frozenset(
    {"apikey", "token", "authorization", "callback", "credential", "password", "protectedcontext", "secret"}
)


class HermesProtocolError(ValueError):
    """An invalid or unsafe frame was received at the bridge boundary."""


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise HermesProtocolError("duplicate JSON field")
        result[key] = value
    return result


def _json_line(raw: str | bytes) -> dict[str, Any]:
    try:
        encoded = raw.encode("utf-8") if isinstance(raw, str) else raw
        if len(encoded) > MAX_FRAME_BYTES:
            raise HermesProtocolError("frame exceeds byte limit")
        value = json.loads(
            encoded.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=lambda _value: (_ for _ in ()).throw(HermesProtocolError("invalid JSON number")),
        )
    except HermesProtocolError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
        raise HermesProtocolError("invalid JSON frame") from exc
    if not isinstance(value, dict):
        raise HermesProtocolError("frame must be an object")
    return value


def parse_json_frame(raw: str | bytes) -> dict[str, Any]:
    """Parse one bounded frame and reject duplicate JSON fields."""
    return _json_line(raw)


def _exact_fields(value: Mapping[str, Any], fields: set[str]) -> None:
    if set(value) != fields:
        raise HermesProtocolError("frame fields do not match schema")


def _check_sensitive_keys(value: Any) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            normalized = re.sub(r"[^a-z]", "", str(key).lower())
            if normalized != "maxoutputtokens" and any(
                part in normalized for part in _SENSITIVE_KEY_PARTS
            ):
                raise HermesProtocolError("sensitive field is forbidden in protocol frames")
            _check_sensitive_keys(child)
    elif isinstance(value, list):
        for child in value:
            _check_sensitive_keys(child)


def _json_size(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise HermesProtocolError("field is not JSON serializable") from exc


def _string(value: Any, field: str, *, max_chars: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value) or len(value) > max_chars or "\x00" in value:
        raise HermesProtocolError(f"invalid {field}")
    return value


def _identifier(value: Any, field: str) -> str:
    result = _string(value, field, max_chars=128)
    if not _ID_RE.fullmatch(result):
        raise HermesProtocolError(f"invalid {field}")
    return result


def _loopback_base_url(value: Any) -> str:
    url = _string(value, "base_url", max_chars=2048)
    parts = None
    try:
        parts = urlsplit(url)
        hostname = (parts.hostname or "").lower()
        is_loopback = hostname == "localhost" or ipaddress.ip_address(hostname).is_loopback
        port = parts.port
    except (ValueError, TypeError):
        is_loopback = False
        port = None
    if (
        parts is None
        or parts.scheme not in {"http", "https"}
        or not is_loopback
        or port is None
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise HermesProtocolError("base_url must be an explicit loopback HTTP endpoint")
    return url.rstrip("/")


def _validated_frame(
    raw: str | bytes | Mapping[str, Any],
    *,
    kind: str,
    fields: set[str],
    readable_versions: frozenset[int] = frozenset({SCHEMA_VERSION}),
) -> dict[str, Any]:
    if isinstance(raw, (str, bytes)):
        value = _json_line(raw)
    elif isinstance(raw, Mapping):
        value = dict(raw)
    else:
        raise HermesProtocolError("frame must be an object")
    _exact_fields(value, fields)
    _check_sensitive_keys(value)
    if (
        value.get("kind") != kind
        or type(value.get("schema_version")) is not int
        or value["schema_version"] not in readable_versions
    ):
        raise HermesProtocolError("unsupported protocol frame kind or schema version")
    return value


@dataclass(frozen=True, slots=True)
class HermesConversationMessage:
    """One previous public conversation message passed to the pinned loop."""

    role: str
    content: str

    def __post_init__(self) -> None:
        if not isinstance(self.role, str) or self.role not in {"user", "assistant"}:
            raise HermesProtocolError("conversation history role is unsupported")
        _string(self.content, "conversation history content", max_chars=MAX_HISTORY_CHARS)

    def to_mapping(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> HermesConversationMessage:
        if set(raw) != {"role", "content"}:
            raise HermesProtocolError("conversation history fields do not match schema")
        return cls(role=raw["role"], content=raw["content"])


@dataclass(frozen=True, slots=True)
class HermesExecutionEnvelope:
    request_id: str
    scope_id: str
    provider: str
    model: str
    base_url: str
    prompt: str
    deadline_seconds: float
    conversation_history: tuple[HermesConversationMessage, ...] = ()
    temperature: float = 0.2
    max_output_tokens: int = 1000

    def __post_init__(self) -> None:
        _identifier(self.request_id, "request_id")
        _identifier(self.scope_id, "scope_id")
        if not isinstance(self.provider, str) or self.provider != "openai":
            raise HermesProtocolError("POC supports only the OpenAI-compatible provider")
        if not isinstance(self.model, str) or not _NAME_RE.fullmatch(self.model) or len(self.model) > 128:
            raise HermesProtocolError("invalid model")
        _loopback_base_url(self.base_url)
        _string(self.prompt, "prompt", max_chars=MAX_PROMPT_CHARS)
        if not isinstance(self.conversation_history, (tuple, list)):
            raise HermesProtocolError("conversation_history must be a bounded sequence")
        if len(self.conversation_history) > MAX_HISTORY_MESSAGES:
            raise HermesProtocolError("conversation_history exceeds message limit")
        normalized_history: list[HermesConversationMessage] = []
        history_chars = 0
        for message in self.conversation_history:
            if isinstance(message, HermesConversationMessage):
                normalized = message
            elif isinstance(message, Mapping):
                normalized = HermesConversationMessage.from_mapping(message)
            else:
                raise HermesProtocolError("conversation_history contains an invalid message")
            history_chars += len(normalized.content.encode("utf-8"))
            if history_chars > MAX_HISTORY_CHARS:
                raise HermesProtocolError("conversation_history exceeds byte limit")
            normalized_history.append(normalized)
        object.__setattr__(self, "conversation_history", tuple(normalized_history))
        if isinstance(self.deadline_seconds, bool) or not isinstance(self.deadline_seconds, (int, float)):
            raise HermesProtocolError("invalid deadline_seconds")
        if not math.isfinite(self.deadline_seconds) or not 0.05 <= self.deadline_seconds <= MAX_DEADLINE_SECONDS:
            raise HermesProtocolError("deadline_seconds outside supported bounds")
        if (
            isinstance(self.temperature, bool)
            or not isinstance(self.temperature, (int, float))
            or not math.isfinite(self.temperature)
            or not 0 <= self.temperature <= 2
        ):
            raise HermesProtocolError("temperature outside supported bounds")
        if (
            type(self.max_output_tokens) is not int
            or not 1 <= self.max_output_tokens <= 131072
        ):
            raise HermesProtocolError("max_output_tokens outside supported bounds")

    def to_mapping(self) -> dict[str, Any]:
        return {
            "kind": "request",
            "schema_version": SCHEMA_VERSION,
            "request_id": self.request_id,
            "scope_id": self.scope_id,
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url.rstrip("/"),
            "prompt": self.prompt,
            "conversation_history": [
                message.to_mapping() for message in self.conversation_history
            ],
            "deadline_seconds": float(self.deadline_seconds),
            "temperature": float(self.temperature),
            "max_output_tokens": self.max_output_tokens,
        }

    def to_json_line(self) -> str:
        payload = json.dumps(self.to_mapping(), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(payload.encode("utf-8")) > MAX_FRAME_BYTES:
            raise HermesProtocolError("request frame exceeds byte limit")
        return payload + "\n"

    @classmethod
    def from_json_line(cls, raw: str | bytes) -> HermesExecutionEnvelope:
        return cls.from_mapping(_json_line(raw))

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> HermesExecutionEnvelope:
        schema_version = raw.get("schema_version")
        fields = {
            "kind", "schema_version", "request_id", "scope_id", "provider",
            "model", "base_url", "prompt", "conversation_history",
            "deadline_seconds",
        }
        if schema_version == SCHEMA_VERSION:
            fields.update({"temperature", "max_output_tokens"})
        value = _validated_frame(
            raw,
            kind="request",
            fields=fields,
            readable_versions=_READABLE_SCHEMA_VERSIONS,
        )
        history = value["conversation_history"]
        if not isinstance(history, list):
            raise HermesProtocolError("conversation_history must be a list")
        messages: list[HermesConversationMessage] = []
        for message in history:
            if not isinstance(message, Mapping):
                raise HermesProtocolError("conversation_history contains an invalid message")
            messages.append(HermesConversationMessage.from_mapping(message))
        return cls(
            request_id=value["request_id"],
            scope_id=value["scope_id"],
            provider=value["provider"],
            model=value["model"],
            base_url=value["base_url"],
            prompt=value["prompt"],
            deadline_seconds=value["deadline_seconds"],
            conversation_history=tuple(messages),
            temperature=value.get("temperature", 0.2),
            max_output_tokens=value.get("max_output_tokens", 1000),
        )


@dataclass(frozen=True, slots=True)
class HermesExecutionEvent:
    request_id: str
    event_id: str
    source_sequence: int
    name: str
    data: dict[str, Any]

    def __post_init__(self) -> None:
        _identifier(self.request_id, "request_id")
        _identifier(self.event_id, "event_id")
        if type(self.source_sequence) is not int or self.source_sequence < 1:
            raise HermesProtocolError("invalid event source_sequence")
        if not _NAME_RE.fullmatch(self.name):
            raise HermesProtocolError("invalid event name")
        if not isinstance(self.data, dict):
            raise HermesProtocolError("event data must be an object")
        _check_sensitive_keys(self.data)
        if _json_size(self.data) > MAX_EVENT_DATA_BYTES:
            raise HermesProtocolError("event data exceeds byte limit")

    def to_mapping(self) -> dict[str, Any]:
        return {
            "kind": "event",
            "schema_version": SCHEMA_VERSION,
            "request_id": self.request_id,
            "event_id": self.event_id,
            "source_sequence": self.source_sequence,
            "name": self.name,
            "data": self.data,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> HermesExecutionEvent:
        value = _validated_frame(
            raw,
            kind="event",
            fields={"kind", "schema_version", "request_id", "event_id", "source_sequence", "name", "data"},
            readable_versions=_READABLE_SCHEMA_VERSIONS,
        )
        return cls(
            request_id=value["request_id"],
            event_id=value["event_id"],
            source_sequence=value["source_sequence"],
            name=value["name"],
            data=value["data"],
        )


@dataclass(frozen=True, slots=True)
class HermesExecutionResult:
    request_id: str
    scope_id: str
    status: str
    output: str
    error_code: str | None

    def __post_init__(self) -> None:
        _identifier(self.request_id, "request_id")
        _identifier(self.scope_id, "scope_id")
        if not isinstance(self.status, str) or self.status not in {"completed", "failed"}:
            raise HermesProtocolError("invalid result status")
        _string(self.output, "output", max_chars=MAX_OUTPUT_CHARS, allow_empty=True)
        if self.error_code is not None and (
            not isinstance(self.error_code, str) or self.error_code not in _ERROR_CODES
        ):
            raise HermesProtocolError("invalid error_code")
        if (self.status == "completed") != (self.error_code is None):
            raise HermesProtocolError("result status and error_code disagree")

    def to_mapping(self) -> dict[str, Any]:
        return {
            "kind": "result",
            "schema_version": SCHEMA_VERSION,
            "request_id": self.request_id,
            "scope_id": self.scope_id,
            "status": self.status,
            "output": self.output,
            "error_code": self.error_code,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> HermesExecutionResult:
        value = _validated_frame(
            raw,
            kind="result",
            fields={"kind", "schema_version", "request_id", "scope_id", "status", "output", "error_code"},
            readable_versions=_READABLE_SCHEMA_VERSIONS,
        )
        return cls(
            request_id=value["request_id"],
            scope_id=value["scope_id"],
            status=value["status"],
            output=value["output"],
            error_code=value["error_code"],
        )
