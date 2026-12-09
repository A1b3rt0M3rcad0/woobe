"""Deterministic, scope-isolated Hermes profile assets for the bridge POC.

This materializer projects the Woobe Agent/Release snapshot into Hermes' native
``config.yaml`` and ``SOUL.md`` files. It is intentionally not a public Profile
entity, does not resolve credentials, and does not start Hermes CLI or gateway
services.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from collections.abc import Iterator, Mapping
from typing import Any
from uuid import UUID

from modules.agent.application.dtos.behavior_dtos import canonicalize_behavior_spec
from modules.agent.application.interfaces.engine_registry import HERMES_ENGINE_REVISION
from modules.agent.domain.system_instructions import assemble_canonical_system_instructions
from modules.agent.infra.execution.hermes_worker_poc.protocol import HermesProtocolError, _loopback_base_url
from modules.agent.infra.execution.hermes_worker_poc.source_pin import (
    HermesSourcePinError,
    registered_source_fingerprint,
)

PROFILE_SCHEMA_VERSION = 1
PROFILE_ENGINE = "hermes"
MAX_PROFILE_FILE_BYTES = 64 * 1024
_ENVIRONMENTS = frozenset({"draft", "staging", "production"})
_SENSITIVE_KEYS = frozenset({"apikey", "accesstoken", "authorization", "password", "secret", "privatekey"})
_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class HermesProfileError(ValueError):
    """A profile snapshot is invalid or would materialize unsafe data."""


class HermesProfilePathError(HermesProfileError):
    """A managed path is outside its root, symlinked, or not a directory."""


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise HermesProfileError("profile contains a non-JSON value") from exc


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _reference(value: Any, label: str) -> str:
    if isinstance(value, bytes):
        raw = value
    elif isinstance(value, (str, int, UUID)) and not isinstance(value, bool):
        raw = str(value).encode("utf-8")
    else:
        raise HermesProfileError(f"profile {label} is invalid")
    if not raw or len(raw) > 512 or any(byte < 0x20 or byte == 0x7F for byte in raw):
        raise HermesProfileError(f"profile {label} is invalid")
    # User/domain IDs are references only. A stable digest prevents any caller
    # supplied ID, slug, separator, or traversal component becoming a path.
    return _digest(raw)


def _reject_secret_fields(value: Any) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            normalized = re.sub(r"[^a-z]", "", str(key).lower())
            if any(part in normalized for part in _SENSITIVE_KEYS):
                # Credential IDs are opaque references, not resolved values.
                if not normalized.endswith("credentialid"):
                    raise HermesProfileError("profile snapshot contains a secret field")
            _reject_secret_fields(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _reject_secret_fields(child)


def _ensure_directory(path: Path, *, mode: int, root: Path) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise HermesProfilePathError("managed directory escapes profile root") from exc
    current = root
    if current.is_symlink() or not current.is_dir():
        raise HermesProfilePathError("profile root must be a real directory")
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise HermesProfilePathError(f"managed directory contains a symlink: {current.name}")
        try:
            current.mkdir(mode=mode)
        except FileExistsError:
            pass
        if current.is_symlink() or not current.is_dir():
            raise HermesProfilePathError(f"managed path is not a directory: {current.name}")
        current.chmod(mode)


def _safe_file_bytes(path: Path, *, max_bytes: int = MAX_PROFILE_FILE_BYTES) -> bytes:
    if path.is_symlink():
        raise HermesProfilePathError(f"profile file is a symlink: {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise HermesProfilePathError(f"profile file cannot be opened safely: {path.name}") from exc
    try:
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size > max_bytes:
            raise HermesProfilePathError(f"profile file is not a bounded regular file: {path.name}")
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(fd, min(8192, max_bytes + 1 - total)):
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise HermesProfilePathError(f"profile file exceeds size limit: {path.name}")
        return b"".join(chunks)
    finally:
        os.close(fd)


@contextmanager
def _exclusive_lock(path: Path) -> Iterator[None]:
    if path.is_symlink():
        raise HermesProfilePathError("profile lock path cannot be a symlink")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise HermesProfilePathError("profile lock could not be opened safely") from exc
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


@dataclass(frozen=True, slots=True)
class HermesMaterializedProfile:
    """Resolved immutable asset plus one scope's private Hermes home."""

    storage_root: Path
    asset_digest: str
    scope_digest: str
    engine_revision: str
    engine_source_sha256: str
    provider: str
    model: str
    base_url: str
    environment: str
    asset_root: Path
    state_root: Path

    @property
    def config_path(self) -> Path:
        return self.state_root / "config.yaml"

    @property
    def soul_path(self) -> Path:
        return self.state_root / "SOUL.md"

    @property
    def manifest_path(self) -> Path:
        return self.state_root / "woobe-profile.json"

    @property
    def runtime_environment(self) -> dict[str, str]:
        """Environment values to inject into one child, never the parent process."""
        return {
            "HERMES_HOME": str(self.state_root),
            "XDG_STATE_HOME": str(self.state_root / ".local" / "state"),
        }

    def verify(self) -> bool:
        try:
            expected_source_sha256 = registered_source_fingerprint(self.engine_revision)
        except HermesSourcePinError as exc:
            raise HermesProfileError("materialized profile engine revision is not registered") from exc
        if self.engine_source_sha256 != expected_source_sha256:
            raise HermesProfileError("materialized profile engine source digest is invalid")
        if self.storage_root.is_symlink() or not self.storage_root.is_dir():
            raise HermesProfilePathError("materialized profile storage root is missing or symlinked")
        root = self.storage_root.resolve(strict=True)
        for managed_parent in (root / "assets", root / "scopes"):
            if managed_parent.is_symlink() or not managed_parent.is_dir():
                raise HermesProfilePathError("managed profile directory is missing or symlinked")
        for path, expected_parent in (
            (self.asset_root, root / "assets"),
            (self.state_root, root / "scopes"),
        ):
            if path.is_symlink() or not path.is_dir():
                raise HermesProfilePathError("materialized profile root is missing or symlinked")
            try:
                path.resolve(strict=True).relative_to(expected_parent.resolve(strict=True))
            except (OSError, ValueError) as exc:
                raise HermesProfilePathError("materialized profile root escapes its managed directory") from exc
        if not _HEX_DIGEST.fullmatch(self.asset_digest) or not _HEX_DIGEST.fullmatch(self.scope_digest):
            raise HermesProfileError("materialized profile digest is invalid")

        asset_config = _safe_file_bytes(self.asset_root / "config.yaml")
        asset_soul = _safe_file_bytes(self.asset_root / "SOUL.md")
        asset_manifest_bytes = _safe_file_bytes(self.asset_root / "woobe-profile.json")
        home_config = _safe_file_bytes(self.config_path)
        home_soul = _safe_file_bytes(self.soul_path)
        home_manifest_bytes = _safe_file_bytes(self.manifest_path)
        if (asset_config, asset_soul) != (home_config, home_soul):
            raise HermesProfileError("scope profile assets differ from immutable assets")
        if {path.name for path in self.asset_root.iterdir()} != {"config.yaml", "SOUL.md", "woobe-profile.json"}:
            raise HermesProfileError("immutable asset directory contains unexpected files")
        if stat.S_IMODE(self.asset_root.stat().st_mode) != 0o500:
            raise HermesProfileError("immutable asset directory is writable")
        if stat.S_IMODE(self.state_root.stat().st_mode) != 0o700:
            raise HermesProfilePathError("scope state directory permissions changed")
        for path in (self.asset_root / "config.yaml", self.asset_root / "SOUL.md", self.asset_root / "woobe-profile.json"):
            if stat.S_IMODE(path.stat().st_mode) != 0o400:
                raise HermesProfileError(f"immutable asset file is writable: {path.name}")
        for path in (self.config_path, self.soul_path, self.manifest_path):
            if stat.S_IMODE(path.stat().st_mode) != 0o400:
                raise HermesProfileError(f"scope profile file permissions changed: {path.name}")
        local_root = self.state_root / ".local"
        xdg_state_root = local_root / "state"
        if (
            local_root.is_symlink()
            or not local_root.is_dir()
            or xdg_state_root.is_symlink()
            or not xdg_state_root.is_dir()
        ):
            raise HermesProfilePathError("scope state directory is missing or symlinked")
        if any(stat.S_IMODE(path.stat().st_mode) != 0o700 for path in (local_root, xdg_state_root)):
            raise HermesProfilePathError("scope state directory permissions changed")
        asset_manifest = json.loads(asset_manifest_bytes)
        manifest = json.loads(home_manifest_bytes)
        if (
            asset_manifest.get("asset_digest") != self.asset_digest
            or asset_manifest.get("engine_revision") != self.engine_revision
            or asset_manifest.get("engine_source_sha256") != self.engine_source_sha256
            or asset_manifest.get("config_sha256") != _digest(asset_config)
            or asset_manifest.get("soul_sha256") != _digest(asset_soul)
            or manifest.get("asset_digest") != self.asset_digest
            or manifest.get("scope_digest") != self.scope_digest
            or manifest.get("engine_revision") != self.engine_revision
            or manifest.get("engine_source_sha256") != self.engine_source_sha256
            or manifest.get("provider") != self.provider
            or manifest.get("model") != self.model
            or manifest.get("base_url") != self.base_url
            or manifest.get("environment") != self.environment
            or manifest.get("config_sha256") != _digest(home_config)
            or manifest.get("soul_sha256") != _digest(home_soul)
        ):
            raise HermesProfileError("materialized profile manifest does not match its files")
        return True


class HermesProfileMaterializer:
    """Materialize Hermes native config/SOUL with immutable release assets and scoped homes."""

    def __init__(self, storage_root: str | Path) -> None:
        requested_root = Path(storage_root).expanduser().absolute()
        if requested_root.is_symlink():
            raise HermesProfilePathError("profile root cannot be a symlink")
        requested_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if requested_root.is_symlink() or not requested_root.is_dir():
            raise HermesProfilePathError("profile root must be a real directory")
        requested_root.chmod(0o700)
        self.root = requested_root.resolve(strict=True)

    def materialize(
        self,
        snapshot: Mapping[str, Any],
        *,
        release_id: str,
        scope_id: str,
        environment: str,
        credential_handle: str,
        engine_revision: str = HERMES_ENGINE_REVISION,
    ) -> HermesMaterializedProfile:
        if not isinstance(snapshot, Mapping):
            raise HermesProfileError("profile source snapshot must be a mapping")
        _reject_secret_fields(snapshot)
        if environment not in _ENVIRONMENTS:
            raise HermesProfileError("profile environment must be draft, staging, or production")
        if not isinstance(credential_handle, str) or not credential_handle or len(credential_handle) > 512:
            raise HermesProfileError("credential handle reference is invalid")
        if any(char in credential_handle for char in "\x00\r\n"):
            raise HermesProfileError("credential handle reference is invalid")
        if not isinstance(engine_revision, str) or not re.fullmatch(r"[A-Fa-f0-9]{40}", engine_revision):
            raise HermesProfileError("Hermes engine revision must be a pinned commit")
        normalized_engine_revision = engine_revision.lower()
        try:
            engine_source_sha256 = registered_source_fingerprint(normalized_engine_revision)
        except HermesSourcePinError as exc:
            raise HermesProfileError("Hermes engine revision is not registered") from exc

        project_ref = _reference(snapshot.get("project_id"), "Project reference")
        agent_ref = _reference(snapshot.get("agent_id"), "Agent reference")
        release_ref = _reference(release_id, "Release reference")
        scope_ref = _reference(scope_id, "session scope reference")
        credential_ref = _reference(credential_handle, "credential handle")
        provider = snapshot.get("provider")
        model = snapshot.get("model")
        if provider != "openai" or not isinstance(model, str) or not model or len(model) > 128:
            raise HermesProfileError("Hermes POC profile requires an OpenAI-compatible provider and model")
        try:
            base_url = _loopback_base_url(snapshot.get("base_url"))
        except HermesProtocolError as exc:
            raise HermesProfileError("Hermes POC profile requires an explicit loopback endpoint") from exc

        name = snapshot.get("name")
        description = snapshot.get("description")
        if name is not None and not isinstance(name, str):
            raise HermesProfileError("profile Agent name must be text")
        if description is not None and not isinstance(description, str):
            raise HermesProfileError("profile Agent description must be text")
        behavior_raw = snapshot.get("behavior_spec")
        behavior = canonicalize_behavior_spec(behavior_raw) if behavior_raw is not None else None
        legacy_prompt = snapshot.get("system_prompt") or ""
        if not isinstance(legacy_prompt, str):
            raise HermesProfileError("legacy profile instructions must be text")
        soul_text = (
            assemble_canonical_system_instructions(name, description, behavior)
            if behavior is not None
            else legacy_prompt
        )
        if len(soul_text.encode("utf-8")) > MAX_PROFILE_FILE_BYTES:
            raise HermesProfileError("profile SOUL exceeds the size limit")
        if credential_handle in soul_text:
            raise HermesProfileError("credential handle cannot appear in profile instructions")

        # Hermes v1.0.0's documented config surface. Empty toolsets preserve the
        # POC's fail-closed contract; the runner passes model/provider/endpoint
        # explicitly, and no credential is written to config.yaml.
        config = {
            "model": {"default": model, "provider": provider, "base_url": base_url},
            # Hermes' documented request-compatibility policy keeps streaming on
            # while removing stream_options, whose rejection otherwise triggers
            # a hidden compatibility reissue inside one Woobe worker.
            "model_overrides": {
                "openai": {
                    model: {
                        "stream_usage": False,
                        "unsupported_params": ["stream_options"],
                    },
                },
            },
            "toolsets": [],
            # Hermes' own transient retry loop would hide provider attempts from
            # Woobe metering. One API attempt per worker lets the outer adapter
            # enforce and record its bounded retry/fallback policy.
            "agent": {"api_max_retries": 1, "auto_recovery_cycles": 0},
        }
        config_bytes = _canonical_json(config)
        soul_bytes = soul_text.encode("utf-8")
        identity = {
            "schema_version": PROFILE_SCHEMA_VERSION,
            "engine": PROFILE_ENGINE,
            "engine_revision": normalized_engine_revision,
            "engine_source_sha256": engine_source_sha256,
            "environment": environment,
            "provider": provider,
            "model": model,
            "base_url": base_url,
            "project_ref": project_ref,
            "agent_ref": agent_ref,
            "release_ref": release_ref,
            "credential_handle_ref": credential_ref,
            "config_sha256": _digest(config_bytes),
            "soul_sha256": _digest(soul_bytes),
        }
        asset_digest = _digest(_canonical_json(identity))
        scope_data = {
            "project_ref": project_ref,
            "agent_ref": agent_ref,
            "release_ref": release_ref,
            "scope_ref": scope_ref,
            "environment": environment,
            "asset_digest": asset_digest,
        }
        scope_digest = _digest(_canonical_json(scope_data))
        asset_manifest = {
            **identity,
            "asset_digest": asset_digest,
        }
        asset_manifest_bytes = _canonical_json(asset_manifest) + b"\n"
        scope_manifest_bytes = _canonical_json({**asset_manifest, "scope_digest": scope_digest}) + b"\n"

        assets_root = self.root / "assets"
        scopes_root = self.root / "scopes"
        locks_root = self.root / ".locks"
        for directory in (assets_root, scopes_root, locks_root):
            _ensure_directory(directory, mode=0o700, root=self.root)

        asset_root = assets_root / asset_digest
        state_root = scopes_root / scope_digest
        lock_path = locks_root / f"{asset_digest}.lock"
        with _exclusive_lock(lock_path):
            self._ensure_immutable_assets(asset_root, config_bytes, soul_bytes, asset_manifest_bytes)
            self._ensure_scope_home(state_root, asset_root, config_bytes, soul_bytes, scope_manifest_bytes)

        materialized = HermesMaterializedProfile(
            storage_root=self.root,
            asset_digest=asset_digest,
            scope_digest=scope_digest,
            engine_revision=normalized_engine_revision,
            engine_source_sha256=engine_source_sha256,
            provider=provider,
            model=model,
            base_url=base_url,
            environment=environment,
            asset_root=asset_root,
            state_root=state_root,
        )
        materialized.verify()
        return materialized

    def _ensure_immutable_assets(
        self,
        asset_root: Path,
        config_bytes: bytes,
        soul_bytes: bytes,
        manifest_bytes: bytes,
    ) -> None:
        if asset_root.is_symlink():
            raise HermesProfilePathError("immutable asset root cannot be a symlink")
        if asset_root.exists():
            self._verify_directory_files(asset_root, config_bytes, soul_bytes, manifest_bytes)
            if stat.S_IMODE(asset_root.stat().st_mode) != 0o500:
                raise HermesProfileError("immutable asset directory permissions changed")
            return
        parent = asset_root.parent
        stage = Path(tempfile.mkdtemp(prefix=f".{asset_root.name}.", suffix=".tmp", dir=parent))
        try:
            self._write_file(stage / "config.yaml", config_bytes, 0o400)
            self._write_file(stage / "SOUL.md", soul_bytes, 0o400)
            self._write_file(stage / "woobe-profile.json", manifest_bytes, 0o400)
            stage.chmod(0o500)
            os.replace(stage, asset_root)
        except Exception:
            if stage.exists() and not stage.is_symlink():
                stage.chmod(0o700)
                shutil.rmtree(stage, ignore_errors=True)
            raise
        self._verify_directory_files(asset_root, config_bytes, soul_bytes, manifest_bytes)

    def _ensure_scope_home(
        self,
        state_root: Path,
        asset_root: Path,
        config_bytes: bytes,
        soul_bytes: bytes,
        manifest_bytes: bytes,
    ) -> None:
        if state_root.is_symlink():
            raise HermesProfilePathError("scope state root cannot be a symlink")
        if state_root.exists():
            self._verify_directory_files(state_root, config_bytes, soul_bytes, manifest_bytes)
            return
        parent = state_root.parent
        stage = Path(tempfile.mkdtemp(prefix=f".{state_root.name}.", suffix=".tmp", dir=parent))
        try:
            self._write_file(stage / "config.yaml", config_bytes, 0o400)
            self._write_file(stage / "SOUL.md", soul_bytes, 0o400)
            self._write_file(stage / "woobe-profile.json", manifest_bytes, 0o400)
            local_state = stage / ".local" / "state"
            local_state.mkdir(parents=True, mode=0o700)
            os.chmod(stage / ".local", 0o700)
            os.chmod(local_state, 0o700)
            stage.chmod(0o700)
            os.replace(stage, state_root)
        except Exception:
            if stage.exists() and not stage.is_symlink():
                stage.chmod(0o700)
                shutil.rmtree(stage, ignore_errors=True)
            raise
        if asset_root.is_symlink():
            raise HermesProfilePathError("immutable asset root cannot be a symlink")
        self._verify_directory_files(state_root, config_bytes, soul_bytes, manifest_bytes)

    @staticmethod
    def _write_file(path: Path, content: bytes, mode: int) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
        try:
            view = memoryview(content)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        path.chmod(mode)

    @staticmethod
    def _verify_directory_files(
        directory: Path,
        config_bytes: bytes,
        soul_bytes: bytes,
        manifest_bytes: bytes,
    ) -> None:
        if directory.is_symlink() or not directory.is_dir():
            raise HermesProfilePathError("profile directory is missing or symlinked")
        for name, expected in (
            ("config.yaml", config_bytes),
            ("SOUL.md", soul_bytes),
            ("woobe-profile.json", manifest_bytes),
        ):
            if _safe_file_bytes(directory / name) != expected:
                raise HermesProfileError(f"materialized profile file changed: {name}")

    def cleanup_scope(self, profile: HermesMaterializedProfile) -> None:
        if profile.storage_root.resolve(strict=True) != self.root:
            raise HermesProfilePathError("scope belongs to a different materializer")
        scopes_root = self.root / "scopes"
        if scopes_root.is_symlink() or not scopes_root.is_dir() or profile.state_root.is_symlink():
            raise HermesProfilePathError("scope cleanup path is missing or symlinked")
        if (
            not _HEX_DIGEST.fullmatch(profile.scope_digest)
            or profile.state_root != scopes_root / profile.scope_digest
            or profile.asset_root != self.root / "assets" / profile.asset_digest
        ):
            raise HermesProfilePathError("scope cleanup target is not the materialized profile")
        try:
            resolved_state = profile.state_root.resolve(strict=False)
            resolved_state.relative_to(scopes_root.resolve(strict=True))
        except (OSError, ValueError) as exc:
            raise HermesProfilePathError("scope cleanup path escapes managed state root") from exc
        if resolved_state == scopes_root.resolve(strict=True):
            raise HermesProfilePathError("cannot remove the complete managed scope root")
        lock_path = self.root / ".locks" / f"{profile.asset_digest}.lock"
        with _exclusive_lock(lock_path):
            if profile.state_root.exists():
                shutil.rmtree(profile.state_root)
