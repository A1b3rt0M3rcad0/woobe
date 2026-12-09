"""Explicit compatibility patch for the registered Hermes v1.0.0 source pin.

The pin can add a non-streaming probe after an HTTP 5xx and rebuild/retry the
primary client after a transport failure. Those hidden requests violate Woobe's
per-worker metering boundary. This module disables only those two reissue paths,
and only when the source revision and exact upstream target hashes match the
registered pin.
"""

from __future__ import annotations

import hashlib
import inspect
from pathlib import Path
from types import ModuleType
from typing import Any

HERMES_PIN = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
PATCH_ID = "whf-010-hermes-v1-single-provider-request"
_CHAT_HELPERS_FILE_SHA256 = "e86cb4b8471a4201c4f3426692226024b4b164844726db21def10a62f1b2c9a3"
_FIVE_XX_PROBE_METHOD_SHA256 = "b5fea5e7cbbcbd6f0f738f6484497d6a9424f46c6f42cc3880ef5f8e8edfc4a2"
_TURN_ERROR_SOURCE_DIGEST = "29e06b0cea4fcd10bafbe11de6315e8879a7a27a002c807c28c689a6bb409463"
_PRIMARY_REBUILD_METHOD_SHA256 = "22defefc0d7da0e90a68ef7067902b5acbfb10a3ecfa70ea117f203b268f6cdd"


class HermesPinnedPatchError(RuntimeError):
    """The selected Hermes source is outside this patch's registered pin."""


def _no_nonstreaming_reissue(_stream_call: object, _error: Exception) -> bool:
    """Propagate the original 5xx to Hermes' typed error/fallback path."""
    return False


def _no_primary_transport_rebuild(
    _agent: Any,
    _api_error: Any,
    _retry: Any,
    _retry_count: int,
    _max_retries: int,
) -> bool:
    """Return the original transport failure so Woobe owns the next attempt."""
    return False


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
    """Disable two pin-specific request reissues after verifying exact targets."""
    if source_revision != HERMES_PIN:
        raise HermesPinnedPatchError("Hermes request patch only supports the registered source pin")

    source_root = Path(hermes_source).resolve()
    try:
        # Import the optional pin only in the isolated worker process.
        from agent import chat_completion_helpers, turn_api_error  # pyright: ignore[reportMissingImports, reportAttributeAccessIssue]

        five_xx_target = _verified_target(
            source_root=source_root,
            module=chat_completion_helpers,
            file_name="chat_completion_helpers.py",
            file_sha256=_CHAT_HELPERS_FILE_SHA256,
            owner_name="_StreamingCall",
            method_name="_unmask_server_error_with_nonstreaming",
            method_sha256=_FIVE_XX_PROBE_METHOD_SHA256,
        )
        primary_rebuild_target = _verified_target(
            source_root=source_root,
            module=turn_api_error,
            file_name="turn_api_error.py",
            file_sha256=_TURN_ERROR_SOURCE_DIGEST,
            owner_name=None,
            method_name="_rebuild_primary_once",
            method_sha256=_PRIMARY_REBUILD_METHOD_SHA256,
        )
    except Exception as exc:
        if isinstance(exc, HermesPinnedPatchError):
            raise
        raise HermesPinnedPatchError("Hermes request patch target is unavailable") from exc

    setattr(_no_nonstreaming_reissue, "__woobe_patch_id__", PATCH_ID)
    setattr(_no_primary_transport_rebuild, "__woobe_patch_id__", PATCH_ID)
    setattr(five_xx_target[0], five_xx_target[1], _no_nonstreaming_reissue)
    setattr(primary_rebuild_target[0], primary_rebuild_target[1], _no_primary_transport_rebuild)
    return PATCH_ID
