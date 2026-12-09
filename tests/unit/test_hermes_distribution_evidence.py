from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_PATH = Path(__file__).parents[2] / "scripts/ci/verify_hermes_distribution.py"
SPEC = importlib.util.spec_from_file_location("verify_hermes_distribution", MODULE_PATH)
assert SPEC and SPEC.loader
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class HermesDistributionEvidenceTests(unittest.TestCase):
    def test_plugin_licenses_follow_pinned_source_exceptions(self) -> None:
        self.assertEqual(
            verifier.plugin_license("plugins/security-guidance/plugin.yaml"),
            ("Apache-2.0", "plugins/security-guidance/LICENSE"),
        )
        self.assertEqual(
            verifier.plugin_license("plugins/browser/browser_use/plugin.yaml"),
            ("MIT", "LICENSE"),
        )
        self.assertEqual(
            verifier.plugin_license("plugins/hermes-achievements/README.md"),
            ("MIT", "plugins/hermes-achievements/LICENSE"),
        )

    def test_distribution_overlay_materializes_plugins_and_restores_notices(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            nix_output = root / "nix-output"
            distribution = root / "distribution"
            files = {
                "LICENSE": b"root MIT\n",
                "plugins/browser/plugin.yaml": b"name: browser\n",
                "plugins/hermes-achievements/LICENSE": b"achievements MIT\n",
                "plugins/hermes-achievements/README.md": b"achievement source\n",
                "plugins/security-guidance/LICENSE": b"Apache-2.0\n",
                "plugins/security-guidance/NOTICE": b"notice\n",
                "plugins/security-guidance/plugin.yaml": b"name: security\n",
            }
            for relative, content in files.items():
                path = source / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)

            packaged_root = nix_output / "share/hermes-agent"
            (nix_output / "bin").mkdir(parents=True)
            (nix_output / "bin/hermes").write_text("#!/bin/sh\n", encoding="utf-8")
            packaged_root.mkdir(parents=True)
            (packaged_root / "plugins").symlink_to(
                source / "plugins", target_is_directory=True
            )

            legal = {
                path: digest(content)
                for path, content in files.items()
                if path == "LICENSE" or path.endswith(("/LICENSE", "/NOTICE"))
            }
            with patch.object(verifier, "LEGAL_DIGESTS", legal):
                verifier.prepare_distribution(source, nix_output, distribution)

            materialized_plugins = distribution / "share/hermes-agent/plugins"
            self.assertTrue(materialized_plugins.is_dir())
            self.assertFalse(materialized_plugins.is_symlink())
            for relative, content in files.items():
                packaged = distribution / "share/hermes-agent" / relative
                self.assertEqual(packaged.read_bytes(), content)
            self.assertTrue((packaged_root / "plugins").is_symlink())

    def test_digest_check_fails_when_a_pinned_file_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "uv.lock").write_bytes(b"changed")
            with self.assertRaisesRegex(verifier.VerificationError, "digest mismatch"):
                verifier.verify_digests(root, {"uv.lock": digest(b"pinned")})

    def test_source_verification_records_the_pin_and_plugin_license_map(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            files = {
                "flake.lock": b"flake lock\n",
                "uv.lock": b"python lock\n",
                "pm/lock.json": json.dumps(
                    {"packages": {"python": {"version": "3.14.9+fixture"}}}
                ).encode(),
                "pyproject.toml": (
                    '[project]\nname = "hermes-agent"\nversion = "0.0.0"\n'
                    'requires-python = ">=3.11,<3.15"\n'
                ).encode(),
                "LICENSE": b"root MIT\n",
                "plugins/hermes-achievements/LICENSE": b"achievements MIT\n",
                "plugins/hermes-achievements/README.md": b"achievement source\n",
                "plugins/security-guidance/LICENSE": b"Apache-2.0\n",
                "plugins/security-guidance/NOTICE": b"notice\n",
                "plugins/security-guidance/plugin.yaml": b"name: security\n",
                "plugins/browser/plugin.yaml": b"name: browser\n",
            }
            for relative, content in files.items():
                path = source / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)

            subprocess.run(["git", "-C", str(source), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(source), "add", "."], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(source),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-qm",
                    "fixture",
                ],
                check=True,
            )

            locks = {
                path: digest(content)
                for path, content in files.items()
                if path
                in {
                    "flake.lock",
                    "uv.lock",
                    "pm/lock.json",
                }
            }
            legal = {
                path: digest(content)
                for path, content in files.items()
                if path == "LICENSE" or path.endswith(("/LICENSE", "/NOTICE"))
            }
            with (
                patch.object(
                    verifier,
                    "UPSTREAM_COMMIT",
                    verifier.git_value(source, "rev-parse", "HEAD"),
                ),
                patch.object(verifier, "LOCK_DIGESTS", locks),
                patch.object(verifier, "LEGAL_DIGESTS", legal),
                patch.object(verifier, "EXPECTED_MANIFESTS", 2),
            ):
                evidence = verifier.verify_source(source)

            self.assertEqual(evidence["plugin_manifest_count"], 2)
            self.assertEqual(
                [plugin["license"] for plugin in evidence["plugins"]],
                ["MIT", "Apache-2.0"],
            )
            achievements = [
                item
                for item in evidence["plugin_files"]
                if item["path"].startswith("plugins/hermes-achievements/")
            ]
            self.assertEqual(len(achievements), 2)
            self.assertTrue(
                all(
                    item["license_file"] == "plugins/hermes-achievements/LICENSE"
                    for item in achievements
                )
            )

    def test_packaged_manifest_bytes_must_match_the_pinned_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            artifact = root / "artifact"
            packaged_root = artifact / "share/hermes-agent"
            (packaged_root / "plugins/example").mkdir(parents=True)
            (packaged_root / "plugins/example/plugin.yaml").write_bytes(b"expected\n")
            (packaged_root / "plugins/security-guidance").mkdir()
            (packaged_root / "plugins/security-guidance/LICENSE").write_bytes(
                b"apache\n"
            )
            (packaged_root / "plugins/security-guidance/NOTICE").write_bytes(
                b"notice\n"
            )
            (packaged_root / "plugins/hermes-achievements").mkdir()
            (packaged_root / "plugins/hermes-achievements/LICENSE").write_bytes(
                b"mit plugin\n"
            )
            (packaged_root / "plugins/hermes-achievements/README.md").write_bytes(
                b"achievement source\n"
            )
            (packaged_root / "LICENSE").write_bytes(b"root mit\n")
            (artifact / "bin").mkdir()
            (artifact / "bin/hermes").write_text("#!/bin/sh\n", encoding="utf-8")

            legal = {
                "LICENSE": digest(b"root mit\n"),
                "plugins/hermes-achievements/LICENSE": digest(b"mit plugin\n"),
                "plugins/security-guidance/LICENSE": digest(b"apache\n"),
                "plugins/security-guidance/NOTICE": digest(b"notice\n"),
            }
            source_record = {
                "plugins": [
                    {
                        "path": "plugins/example/plugin.yaml",
                        "sha256": digest(b"expected\n"),
                        "license": "MIT",
                        "license_file": "LICENSE",
                    }
                ],
                "plugin_files": [],
            }
            plugin_contents = {
                "plugins/example/plugin.yaml": b"expected\n",
                "plugins/security-guidance/LICENSE": b"apache\n",
                "plugins/security-guidance/NOTICE": b"notice\n",
                "plugins/hermes-achievements/LICENSE": b"mit plugin\n",
                "plugins/hermes-achievements/README.md": b"achievement source\n",
            }
            for path in sorted(plugin_contents):
                content = plugin_contents[path]
                license_id, license_file = verifier.plugin_license(path)
                source_record["plugin_files"].append(
                    {
                        "path": path,
                        "sha256": digest(content),
                        "license": license_id,
                        "license_file": license_file,
                    }
                )
            with (
                patch.object(verifier, "EXPECTED_MANIFESTS", 1),
                patch.object(verifier, "LEGAL_DIGESTS", legal),
                patch.object(verifier, "verify_source", return_value=source_record),
            ):
                evidence = verifier.verify_artifact(source, artifact, "3.14.8")
                self.assertEqual(evidence["build"]["packaged_plugin_manifest_count"], 1)
                self.assertEqual(evidence["build"]["packaged_plugin_file_count"], 5)
                (packaged_root / "plugins/example/plugin.yaml").write_bytes(
                    b"changed\n"
                )
                with self.assertRaisesRegex(
                    verifier.VerificationError, "plugin file changed"
                ):
                    verifier.verify_artifact(source, artifact, "3.14.8")

    def test_artifact_runtime_must_fit_supported_python_range(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for version in ("3.13.9", "3.15.0", "3.14.8rc1"):
                with self.subTest(version=version):
                    with self.assertRaisesRegex(
                        verifier.VerificationError, "Python >=3.14,<3.15"
                    ):
                        verifier.verify_artifact(root, root, version)


if __name__ == "__main__":
    unittest.main()
