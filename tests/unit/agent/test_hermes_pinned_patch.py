from __future__ import annotations

import hashlib
import importlib.util
import inspect
from pathlib import Path
import sys
from types import ModuleType

import pytest

from modules.agent.infra.execution.hermes_worker_poc import pinned_hermes_patch


_FAKE_HERMES_SOURCE = """\
class _StreamingCall:
    def _unmask_server_error_with_nonstreaming(self, error):
        return True
"""
_FAKE_TURN_API_ERROR_SOURCE = """\
def _rebuild_primary_once(agent, api_error, retry_state, retry_count, max_retries):
    return True
"""


def _install_fake_hermes_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, ModuleType, ModuleType]:
    source_root = tmp_path / "hermes"
    package = source_root / "agent"
    package.mkdir(parents=True)
    source_file = package / "chat_completion_helpers.py"
    source_file.write_text(_FAKE_HERMES_SOURCE, encoding="utf-8")
    turn_error_file = package / "turn_api_error.py"
    turn_error_file.write_text(_FAKE_TURN_API_ERROR_SOURCE, encoding="utf-8")

    agent_package = ModuleType("agent")
    agent_package.__path__ = [str(package)]  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("agent.chat_completion_helpers", source_file)
    assert spec is not None and spec.loader is not None
    helper_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper_module)
    turn_spec = importlib.util.spec_from_file_location("agent.turn_api_error", turn_error_file)
    assert turn_spec is not None and turn_spec.loader is not None
    turn_error_module = importlib.util.module_from_spec(turn_spec)
    turn_spec.loader.exec_module(turn_error_module)
    monkeypatch.setitem(sys.modules, "agent", agent_package)
    monkeypatch.setitem(sys.modules, "agent.chat_completion_helpers", helper_module)
    monkeypatch.setitem(sys.modules, "agent.turn_api_error", turn_error_module)

    monkeypatch.setattr(pinned_hermes_patch, "_CHAT_HELPERS_FILE_SHA256", hashlib.sha256(source_file.read_bytes()).hexdigest())
    method_source = inspect.getsource(helper_module._StreamingCall._unmask_server_error_with_nonstreaming)
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_FIVE_XX_PROBE_METHOD_SHA256",
        hashlib.sha256(method_source.encode("utf-8")).hexdigest(),
    )
    monkeypatch.setattr(pinned_hermes_patch, "_TURN_ERROR_SOURCE_DIGEST", hashlib.sha256(turn_error_file.read_bytes()).hexdigest())
    rebuild_source = inspect.getsource(turn_error_module._rebuild_primary_once)
    monkeypatch.setattr(
        pinned_hermes_patch,
        "_PRIMARY_REBUILD_METHOD_SHA256",
        hashlib.sha256(rebuild_source.encode("utf-8")).hexdigest(),
    )
    return source_root, helper_module, turn_error_module


def test_pinned_hermes_patch_disables_only_the_verified_reissue_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root, helpers, turn_error = _install_fake_hermes_source(tmp_path, monkeypatch)

    patch_id = pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
        hermes_source=source_root,
        source_revision=pinned_hermes_patch.HERMES_PIN,
    )

    assert patch_id == pinned_hermes_patch.PATCH_ID
    assert helpers._StreamingCall()._unmask_server_error_with_nonstreaming(RuntimeError("HTTP 500")) is False
    assert helpers._StreamingCall._unmask_server_error_with_nonstreaming.__woobe_patch_id__ == patch_id
    assert turn_error._rebuild_primary_once(None, RuntimeError("connection dropped"), None, 1, 1) is False
    assert turn_error._rebuild_primary_once.__woobe_patch_id__ == patch_id
    assert pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
        hermes_source=source_root,
        source_revision=pinned_hermes_patch.HERMES_PIN,
    ) == patch_id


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


def test_pinned_hermes_patch_rejects_changed_target_method(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root, helpers, _turn_error = _install_fake_hermes_source(tmp_path, monkeypatch)
    monkeypatch.setattr(pinned_hermes_patch, "_FIVE_XX_PROBE_METHOD_SHA256", "0" * 64)

    with pytest.raises(pinned_hermes_patch.HermesPinnedPatchError, match="method does not match"):
        pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
            hermes_source=source_root,
            source_revision=pinned_hermes_patch.HERMES_PIN,
        )
    assert helpers._StreamingCall()._unmask_server_error_with_nonstreaming(RuntimeError("HTTP 500")) is True


def test_pinned_hermes_patch_rejects_changed_primary_rebuild_method_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root, helpers, turn_error = _install_fake_hermes_source(tmp_path, monkeypatch)
    monkeypatch.setattr(pinned_hermes_patch, "_PRIMARY_REBUILD_METHOD_SHA256", "0" * 64)

    with pytest.raises(pinned_hermes_patch.HermesPinnedPatchError, match="method does not match"):
        pinned_hermes_patch.apply_pinned_hermes_single_request_patch(
            hermes_source=source_root,
            source_revision=pinned_hermes_patch.HERMES_PIN,
        )

    assert helpers._StreamingCall()._unmask_server_error_with_nonstreaming(RuntimeError("HTTP 500")) is True
    assert turn_error._rebuild_primary_once(None, RuntimeError("connection dropped"), None, 1, 1) is True
