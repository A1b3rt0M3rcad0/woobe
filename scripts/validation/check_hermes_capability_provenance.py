"""Verify the audited Hermes capability source paths at the pinned Git revision."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_MANIFEST = (
    _REPOSITORY_ROOT / "docs/agents/hermes-foundation/HERMES-CAPABILITY-PROVENANCE.json"
)


def _git(checkout: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(checkout), *arguments],
        check=False,
        capture_output=True,
        text=True,
    )


def verify_provenance(checkout: Path, manifest_path: Path) -> int:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    revision = manifest["source_revision"]
    source_paths = manifest["capabilities"]

    head_result = _git(checkout, "rev-parse", "HEAD")
    if head_result.returncode != 0:
        raise ValueError(
            f"Could not read Git HEAD in {checkout}: {head_result.stderr.strip()}"
        )
    actual_head = head_result.stdout.strip()
    if actual_head != revision:
        raise ValueError(
            f"Pinned checkout mismatch: expected {revision}, found {actual_head}"
        )

    checked = 0
    failures: list[str] = []
    for capability_id, paths in source_paths.items():
        if not isinstance(paths, list) or not paths:
            failures.append(f"{capability_id}: source path list is empty or invalid")
            continue
        for source_path in paths:
            if (
                not isinstance(source_path, str)
                or not source_path
                or Path(source_path).is_absolute()
                or ".." in Path(source_path).parts
            ):
                failures.append(f"{capability_id}: unsafe source path {source_path!r}")
                continue
            checked += 1
            result = _git(checkout, "cat-file", "-e", f"{revision}:{source_path}")
            if result.returncode != 0:
                failures.append(
                    f"{capability_id}: missing at pinned revision: {source_path}"
                )

    if failures:
        raise ValueError("\n".join(failures))
    return checked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--checkout",
        type=Path,
        default=Path("/tmp/hermes-pinned"),
        help="local Hermes checkout at the manifest's exact source revision",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=_DEFAULT_MANIFEST,
        help="provenance manifest path",
    )
    arguments = parser.parse_args()

    try:
        checked = verify_provenance(arguments.checkout, arguments.manifest)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"Hermes capability provenance check failed: {exc}", file=sys.stderr)
        return 1

    revision = json.loads(arguments.manifest.read_text(encoding="utf-8"))[
        "source_revision"
    ]
    print(f"Verified {checked} upstream source paths at Hermes {revision}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
