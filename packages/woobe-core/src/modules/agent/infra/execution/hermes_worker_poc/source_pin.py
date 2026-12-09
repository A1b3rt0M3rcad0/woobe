"""Registered, no-git verification for the Hermes worker source bundle."""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import re
import stat

from modules.agent.application.interfaces.engine_registry import HERMES_ENGINE_REVISION

# Fingerprint computed from the clean, locked checkout pinned by
# scripts/ci/verify_hermes_distribution.py. Keep the revision literal so a
# future registry change cannot silently re-register this old fingerprint.
_REGISTERED_HERMES_REVISION = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
_REGISTERED_SOURCE_FINGERPRINTS: dict[str, str] = {
    _REGISTERED_HERMES_REVISION: "551cba513a16010b73dbfdf55cbc450f36759cd7d6fc076e18806fd095c47a7e",
}
_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_EXCLUDED_DIRECTORIES = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        "tests",
        "evals",
        "docs",
        "website",
        "ui-tui",
        "scripts",
        ".github",
        "nix",
        "docker",
    }
)
_PINNED_MANIFEST_FILES = ("flake.lock", "pyproject.toml", "uv.lock", "pm/lock.json")


class HermesSourcePinError(ValueError):
    """The requested Hermes revision or source tree is not registered."""


def registered_source_fingerprint(engine_revision: str) -> str:
    """Return the source fingerprint registered for one Hermes commit pin."""
    if not isinstance(engine_revision, str):
        raise HermesSourcePinError("Hermes engine revision is not registered")
    normalized = engine_revision.lower()
    if normalized != HERMES_ENGINE_REVISION.lower() or normalized != _REGISTERED_HERMES_REVISION:
        raise HermesSourcePinError("Hermes engine revision is not registered")
    fingerprint = _REGISTERED_SOURCE_FINGERPRINTS.get(normalized)
    if fingerprint is None or not _HEX_DIGEST.fullmatch(fingerprint):
        raise HermesSourcePinError("Hermes engine revision is not registered")
    return fingerprint


def fingerprint_hermes_source(source_root: str | Path) -> str:
    """Fingerprint runtime Python and dependency source without consulting Git.

    Non-runtime trees such as tests, docs, CI scripts, and the web UI are
    excluded. Extra Python modules in runtime trees or changes to dependency
    manifests change the fingerprint.
    """
    requested_root = Path(source_root)
    if requested_root.is_symlink() or not requested_root.is_dir():
        raise HermesSourcePinError("Hermes source root is missing or symlinked")
    root = requested_root.resolve(strict=True)
    tree_digest = hashlib.sha256()
    source_count = 0

    def include_file(path: Path) -> None:
        nonlocal source_count
        if path.is_symlink():
            raise HermesSourcePinError("Hermes source contains a symlinked pinned file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except OSError as exc:
            raise HermesSourcePinError("Hermes source file could not be opened safely") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise HermesSourcePinError("Hermes source contains a non-regular pinned file")
            file_digest = hashlib.sha256()
            while chunk := os.read(fd, 64 * 1024):
                file_digest.update(chunk)
        finally:
            os.close(fd)

        relative_name = path.relative_to(root).as_posix().encode("utf-8")
        tree_digest.update(relative_name)
        tree_digest.update(b"\x00")
        tree_digest.update(file_digest.digest())
        source_count += 1

    for directory, directory_names, file_names in os.walk(root, topdown=True, followlinks=False):
        current = Path(directory)
        kept_directories: list[str] = []
        for name in sorted(directory_names):
            if name in _EXCLUDED_DIRECTORIES:
                continue
            child = current / name
            if child.is_symlink():
                raise HermesSourcePinError("Hermes source contains a symlinked runtime directory")
            kept_directories.append(name)
        directory_names[:] = kept_directories

        for name in sorted(file_names):
            if not name.endswith(".py"):
                continue
            include_file(current / name)

    for relative_name in _PINNED_MANIFEST_FILES:
        include_file(root / relative_name)

    if source_count == 0:
        raise HermesSourcePinError("Hermes source contains no registered runtime files")
    return tree_digest.hexdigest()


def verify_registered_hermes_source(source_root: str | Path, engine_revision: str) -> str:
    """Verify the source tree against the registered revision; returns its digest."""
    expected = registered_source_fingerprint(engine_revision)
    actual = fingerprint_hermes_source(source_root)
    if not hmac.compare_digest(actual, expected):
        raise HermesSourcePinError("Hermes source does not match the registered revision")
    return actual
