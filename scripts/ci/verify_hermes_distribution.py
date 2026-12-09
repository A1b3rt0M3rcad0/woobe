#!/usr/bin/env python3
"""Verify the pinned, isolated Hermes distribution inputs and output."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path


UPSTREAM_COMMIT = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
UPSTREAM_TAG = "v1.0.0"
PM_LOCKED_PYTHON = "3.14.9"
EXPECTED_MANIFESTS = 95
LOCK_DIGESTS = {
    "flake.lock": "f58b8a4f5191671555507b1d3e852e6b535b6cfd441d2177ced0860de5123055",
    "uv.lock": "b2809c540cc550b192e2112c415183e559ce7472bea6f0be61238c3830aa4dea",
    "pm/lock.json": "992c874b1d3993e8a4343a2b9fb2b109022cd89a3c9b33fc084514e3288a6163",
}
LEGAL_DIGESTS = {
    "LICENSE": "15557f5853f3906298ffc1da1b977def39b65bd7f7c63d6cc3d5161ea5c505e3",
    "plugins/hermes-achievements/LICENSE": "5c6bbd852eeff017e73830408977d26e4379c5f9bb6edb03fce171f81db5fe43",
    "plugins/security-guidance/LICENSE": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    "plugins/security-guidance/NOTICE": "adc3dd09b90dd9240f56d5b9c782986028a312ab150c84a208de1a5d2b948227",
}


class VerificationError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_digests(root: Path, expected: dict[str, str]) -> dict[str, str]:
    actual: dict[str, str] = {}
    for relative, expected_hash in expected.items():
        path = root / relative
        if not path.is_file():
            raise VerificationError(f"required input is missing: {relative}")
        actual[relative] = sha256(path)
        if actual[relative] != expected_hash:
            raise VerificationError(
                f"digest mismatch for {relative}: expected {expected_hash}, got {actual[relative]}"
            )
    return actual


def plugin_license(path: str) -> tuple[str, str]:
    """Map a bundled plugin file to its controlling license text at this pin."""
    if path.startswith("plugins/security-guidance/"):
        return "Apache-2.0", "plugins/security-guidance/LICENSE"
    if path.startswith("plugins/hermes-achievements/"):
        return "MIT", "plugins/hermes-achievements/LICENSE"
    return "MIT", "LICENSE"


def plugin_manifests(root: Path) -> list[Path]:
    return sorted((root / "plugins").rglob("plugin.yaml"))


def plugin_files(root: Path) -> list[Path]:
    return sorted(path for path in (root / "plugins").rglob("*") if path.is_file())


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _make_directories_writable(root: Path) -> None:
    directories = [root, *(path for path in root.rglob("*") if path.is_dir())]
    for directory in directories:
        if not directory.is_symlink():
            directory.chmod(directory.stat().st_mode | stat.S_IWUSR)


def prepare_distribution(source: Path, nix_output: Path, destination: Path) -> None:
    """Copy the upstream Nix output and restore its pinned license texts."""
    if destination.exists() or destination.is_symlink():
        raise VerificationError(
            f"distribution destination already exists: {destination}"
        )
    if not nix_output.is_dir():
        raise VerificationError(f"upstream Nix output is missing: {nix_output}")

    shutil.copytree(nix_output, destination, symlinks=True)
    _make_directories_writable(destination)
    share_root = destination / "share"
    if share_root.is_symlink():
        _remove_path(share_root)
        shutil.copytree(nix_output / "share", share_root, symlinks=True)
        _make_directories_writable(share_root)

    hermes_root = share_root / "hermes-agent"
    if hermes_root.is_symlink():
        _remove_path(hermes_root)
        shutil.copytree(nix_output / "share/hermes-agent", hermes_root, symlinks=True)
        _make_directories_writable(hermes_root)

    plugin_root = hermes_root / "plugins"
    source_plugins = nix_output / "share/hermes-agent/plugins"
    if not source_plugins.is_dir():
        raise VerificationError(
            f"upstream Nix output has no plugin tree: {source_plugins}"
        )
    _remove_path(plugin_root)
    shutil.copytree(source_plugins, plugin_root, symlinks=False)
    _make_directories_writable(hermes_root)

    for relative in LEGAL_DIGESTS:
        source_file = source / relative
        destination_file = hermes_root / relative
        destination_file.parent.mkdir(parents=True, exist_ok=True)
        destination_file.unlink(missing_ok=True)
        shutil.copyfile(source_file, destination_file)
        destination_file.chmod(0o644)


def legal_paths(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix()
        for path in (root / "plugins").rglob("*")
        if path.is_file()
        and any(part in path.name.lower() for part in ("license", "notice"))
    )


def git_value(source: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(source), *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def verify_source(source: Path) -> dict[str, object]:
    if git_value(source, "rev-parse", "--is-inside-work-tree") != "true":
        raise VerificationError(f"upstream source is not a Git checkout: {source}")
    commit = git_value(source, "rev-parse", "HEAD")
    if commit != UPSTREAM_COMMIT:
        raise VerificationError(
            f"wrong Hermes commit: expected {UPSTREAM_COMMIT}, got {commit}"
        )
    if git_value(source, "status", "--porcelain"):
        raise VerificationError("Hermes source checkout is not clean")

    locks = verify_digests(source, LOCK_DIGESTS)
    legal = verify_digests(source, LEGAL_DIGESTS)
    observed_legal_paths = legal_paths(source)
    expected_plugin_legal = sorted(
        path for path in LEGAL_DIGESTS if path.startswith("plugins/")
    )
    if observed_legal_paths != expected_plugin_legal:
        raise VerificationError(
            "unexpected plugin LICENSE/NOTICE inventory: "
            f"expected {expected_plugin_legal}, got {observed_legal_paths}"
        )

    pyproject = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))
    requires_python = pyproject["project"]["requires-python"]
    if requires_python != ">=3.11,<3.15":
        raise VerificationError(f"unexpected upstream Python range: {requires_python}")
    pm_lock = json.loads((source / "pm/lock.json").read_text(encoding="utf-8"))
    locked_python = pm_lock["packages"]["python"]["version"]
    if not locked_python.startswith(PM_LOCKED_PYTHON + "+"):
        raise VerificationError(
            f"upstream PM lock does not pin Python {PM_LOCKED_PYTHON}: {locked_python}"
        )

    manifests = plugin_manifests(source)
    if len(manifests) != EXPECTED_MANIFESTS:
        raise VerificationError(
            f"expected {EXPECTED_MANIFESTS} bundled plugin manifests, found {len(manifests)}"
        )
    inventory = []
    for path in manifests:
        relative = path.relative_to(source).as_posix()
        license_id, license_file = plugin_license(relative)
        inventory.append(
            {
                "path": relative,
                "sha256": sha256(path),
                "license": license_id,
                "license_file": license_file,
            }
        )
    file_inventory = []
    for path in plugin_files(source):
        relative = path.relative_to(source).as_posix()
        license_id, license_file = plugin_license(relative)
        file_inventory.append(
            {
                "path": relative,
                "sha256": sha256(path),
                "license": license_id,
                "license_file": license_file,
            }
        )

    return {
        "upstream": {
            "repository": "https://github.com/NousResearch/hermes-agent",
            "tag": UPSTREAM_TAG,
            "commit": commit,
            "project_metadata_version": pyproject["project"]["version"],
            "requires_python": requires_python,
            "pm_locked_python": locked_python,
        },
        "locks_sha256": locks,
        "legal_files_sha256": legal,
        "plugin_manifest_count": len(inventory),
        "plugin_file_count": len(file_inventory),
        "plugin_license_basis": {
            "default": "MIT, as licensed by the pinned source root LICENSE",
            "hermes-achievements": "MIT, per its plugin-scoped LICENSE",
            "security-guidance": "Apache-2.0, per its plugin-scoped LICENSE and NOTICE",
        },
        "plugins": inventory,
        "plugin_files": file_inventory,
    }


def verify_artifact(
    source: Path, artifact: Path, python_version: str
) -> dict[str, object]:
    version = python_version.split("+", 1)[0].split(".")
    if (
        len(version) != 3
        or any(not component.isdigit() for component in version)
        or not (3, 14, 0) <= tuple(int(component) for component in version) < (3, 15, 0)
    ):
        raise VerificationError(
            "built Hermes interpreter must be Python >=3.14,<3.15, "
            f"got {python_version}"
        )
    source_evidence = verify_source(source)
    packaged_root = artifact / "share/hermes-agent"
    if not packaged_root.is_dir():
        raise VerificationError(f"Nix output has no Hermes payload at {packaged_root}")

    verify_digests(packaged_root, LEGAL_DIGESTS)
    source_manifests = [row["path"] for row in source_evidence["plugins"]]
    packaged_manifests = plugin_manifests(packaged_root)
    packaged_paths = [
        p.relative_to(packaged_root).as_posix() for p in packaged_manifests
    ]
    if packaged_paths != source_manifests:
        raise VerificationError(
            "packaged plugin manifest paths differ from the pinned source"
        )
    source_files = source_evidence["plugin_files"]
    packaged_files = plugin_files(packaged_root)
    packaged_file_paths = [
        p.relative_to(packaged_root).as_posix() for p in packaged_files
    ]
    source_file_paths = [row["path"] for row in source_files]
    if packaged_file_paths != source_file_paths:
        raise VerificationError(
            "packaged plugin file paths differ from the pinned source"
        )
    for row, path in zip(source_files, packaged_files, strict=True):
        if sha256(path) != row["sha256"]:
            raise VerificationError(f"packaged plugin file changed: {path}")
    if not (artifact / "bin/hermes").is_file():
        raise VerificationError("Nix output has no hermes CLI launcher")

    return {
        **source_evidence,
        "build": {
            "output_path": str(artifact),
            "nix_python_version": python_version,
            "packaged_plugin_manifest_count": len(packaged_manifests),
            "packaged_plugin_file_count": len(packaged_files),
            "smoke": "hermes --help and --version in a Docker scratch container with --network none",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--python-version")
    parser.add_argument("--prepare-from", type=Path)
    parser.add_argument("--prepare-to", type=Path)
    parser.add_argument("--source-only", action="store_true")
    parser.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args()

    operation = "verification"
    try:
        if args.prepare_from is not None or args.prepare_to is not None:
            if args.prepare_from is None or args.prepare_to is None:
                parser.error(
                    "--prepare-from and --prepare-to must be provided together"
                )
            if (
                args.source_only
                or args.artifact is not None
                or args.python_version is not None
            ):
                parser.error(
                    "distribution preparation cannot be combined with verification flags"
                )
            operation = "preparation"
            verify_source(args.source)
            prepare_distribution(args.source, args.prepare_from, args.prepare_to)
            print(f"Prepared distribution overlay at {args.prepare_to}")
            return 0
        if args.source_only:
            evidence = verify_source(args.source)
        else:
            if args.artifact is None or args.python_version is None:
                parser.error(
                    "--artifact and --python-version are required unless --source-only is set"
                )
            evidence = verify_artifact(args.source, args.artifact, args.python_version)
        args.evidence_dir.mkdir(parents=True, exist_ok=True)
        evidence_path = args.evidence_dir / "hermes-distribution-evidence.json"
        evidence_path.write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        with (args.evidence_dir / "hermes-plugin-file-inventory.csv").open(
            "w", encoding="utf-8", newline=""
        ) as handle:
            writer = csv.DictWriter(
                handle, fieldnames=("path", "sha256", "license", "license_file")
            )
            writer.writeheader()
            writer.writerows(evidence["plugin_files"])
    except (OSError, KeyError, subprocess.CalledProcessError, VerificationError) as exc:
        print(f"Hermes distribution {operation} failed: {exc}", file=sys.stderr)
        return 1

    print(f"Verified Hermes {UPSTREAM_TAG} at {UPSTREAM_COMMIT}")
    print(
        f"Verified {EXPECTED_MANIFESTS} plugin manifests, all plugin files, "
        "and pinned license texts"
    )
    print(f"Evidence: {args.evidence_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
