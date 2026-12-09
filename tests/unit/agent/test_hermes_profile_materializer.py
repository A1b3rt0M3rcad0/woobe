from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from modules.agent.application.interfaces.engine_registry import HERMES_ENGINE_REVISION
from modules.agent.infra.execution.hermes_worker_poc.profile_materializer import (
    HermesProfileError,
    HermesProfileMaterializer,
    HermesProfilePathError,
)
from modules.agent.infra.execution.hermes_worker_poc.protocol import HermesExecutionEnvelope
from modules.agent.infra.execution.hermes_worker_poc.runner import HermesProcessRunner, HermesWorkerError
from modules.agent.infra.execution.hermes_worker_poc import source_pin
from modules.agent.application.system_instruction_assembler import assemble_system_instructions


def behavior(objective: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "objective": objective,
        "responsibilities": ["Use the frozen release instructions"],
        "allowed_behaviors": ["Answer the synthetic test prompt"],
        "disallowed_behaviors": ["Read protected context"],
        "operating_instructions": "Stay within the authorized project scope.",
        "response_guidelines": "Be concise.",
        "additional_instructions": "",
    }


def snapshot(*, objective: str = "RELEASE_MARKER_V1") -> dict[str, object]:
    return {
        # Unsafe-looking IDs demonstrate these values never become path segments.
        "project_id": "project/../../outside",
        "agent_id": "agent:a/../b",
        "provider": "openai",
        "model": "fake-model",
        "base_url": "http://127.0.0.1:8765/v1",
        "name": "Managed Support",
        "description": "Synthetic Hermes profile fixture",
        "behavior_spec": behavior(objective),
        "system_prompt": "",
        "provider_credential_id": "credential-id-is-reference-only",
    }


def materialize(
    materializer: HermesProfileMaterializer,
    source: dict[str, object],
    *,
    release_id: str = "release/../../one",
    scope_id: str = "session/../../alpha",
    environment: str = "staging",
):
    return materializer.materialize(
        source,
        release_id=release_id,
        scope_id=scope_id,
        environment=environment,
        credential_handle="woobe-secret-handle-reference",
    )


def _source_fixture(root: Path, *, run_agent_source: str) -> str:
    root.mkdir()
    (root / "run_agent.py").write_text(run_agent_source, encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname='fixture'\n", encoding="utf-8")
    (root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (root / "flake.lock").write_text("{}\n", encoding="utf-8")
    (root / "pm").mkdir()
    (root / "pm" / "lock.json").write_text("{}\n", encoding="utf-8")
    return source_pin.fingerprint_hermes_source(root)


def test_profile_assets_are_deterministic_immutable_and_scope_roots_are_separate(tmp_path: Path) -> None:
    materializer = HermesProfileMaterializer(tmp_path / "managed-profiles")
    source = snapshot()

    release_a = materialize(materializer, source, scope_id="session/a")
    release_a_again = materialize(materializer, source, scope_id="session/a")
    release_b = materialize(materializer, source, scope_id="session/b")
    other_tenant = materialize(
        materializer,
        {**source, "project_id": "project/other-tenant"},
        scope_id="session/a",
    )

    assert release_a.asset_digest == release_a_again.asset_digest
    assert release_a.scope_digest == release_a_again.scope_digest
    assert release_a.asset_digest == release_b.asset_digest
    assert release_a.state_root == release_a_again.state_root
    assert release_a.state_root != release_b.state_root
    assert release_a.asset_digest != other_tenant.asset_digest
    assert release_a.state_root != other_tenant.state_root
    assert release_a.state_root.resolve().is_relative_to(materializer.root.resolve())
    assert release_b.state_root.resolve().is_relative_to(materializer.root.resolve())
    assert release_a.config_path.read_bytes() == release_b.config_path.read_bytes()
    assert release_a.soul_path.read_bytes() == release_b.soul_path.read_bytes()

    expected_soul = assemble_system_instructions(
        "Managed Support", "Synthetic Hermes profile fixture", behavior("RELEASE_MARKER_V1")
    )
    assert release_a.soul_path.read_text(encoding="utf-8") == expected_soul
    config = json.loads(release_a.config_path.read_text(encoding="utf-8"))
    assert config == {
        "model": {
            "default": "fake-model",
            "provider": "openai",
            "base_url": "http://127.0.0.1:8765/v1",
        },
        "model_overrides": {
            "openai": {
                "fake-model": {
                    "stream_usage": False,
                    "unsupported_params": ["stream_options"],
                },
            },
        },
        "toolsets": [],
        "agent": {"api_max_retries": 1, "auto_recovery_cycles": 0},
    }
    assert stat.S_IMODE(release_a.asset_root.stat().st_mode) == 0o500
    assert stat.S_IMODE(release_a.asset_root.joinpath("SOUL.md").stat().st_mode) == 0o400
    assert stat.S_IMODE(release_a.config_path.stat().st_mode) == 0o400
    assert release_a.verify()

    all_materialized_files = b"".join(
        path.read_bytes() for path in release_a.asset_root.iterdir() if path.is_file()
    )
    assert b"woobe-secret-handle-reference" not in all_materialized_files
    assert b"fake-only-api-key" not in all_materialized_files
    assert release_a.runtime_environment["HERMES_HOME"] == str(release_a.state_root)
    assert release_a.runtime_environment["XDG_STATE_HOME"].startswith(str(release_a.state_root))


def test_draft_revision_creates_new_assets_without_mutating_release_and_cleanup_is_scoped(tmp_path: Path) -> None:
    materializer = HermesProfileMaterializer(tmp_path / "profiles")
    frozen_release = snapshot(objective="FROZEN_RELEASE_MARKER")
    draft = snapshot(objective="DRAFT_MARKER_V1")

    release = materialize(materializer, frozen_release, release_id="release-1", scope_id="run-release")
    release_soul_before = release.soul_path.read_bytes()
    draft_v1 = materialize(
        materializer,
        draft,
        release_id="draft-current",
        scope_id="run-draft",
        environment="draft",
    )

    draft["behavior_spec"] = behavior("DRAFT_MARKER_V2")
    draft_v2 = materialize(
        materializer,
        draft,
        release_id="draft-current",
        scope_id="run-draft",
        environment="draft",
    )

    assert draft_v1.asset_digest != draft_v2.asset_digest
    assert "DRAFT_MARKER_V1" in draft_v1.soul_path.read_text(encoding="utf-8")
    assert "DRAFT_MARKER_V2" in draft_v2.soul_path.read_text(encoding="utf-8")
    assert release.asset_digest == materialize(
        materializer, frozen_release, release_id="release-1", scope_id="run-release"
    ).asset_digest
    assert release.soul_path.read_bytes() == release_soul_before
    assert "FROZEN_RELEASE_MARKER" in release.soul_path.read_text(encoding="utf-8")
    assert draft_v1.state_root != draft_v2.state_root

    materializer.cleanup_scope(draft_v1)
    assert not draft_v1.state_root.exists()
    assert draft_v2.state_root.exists()
    assert draft_v1.asset_root.exists()


def test_profile_materializer_rejects_secret_fields_and_symlinked_roots(tmp_path: Path) -> None:
    materializer = HermesProfileMaterializer(tmp_path / "profiles")
    unsafe = snapshot()
    unsafe["runtime_config"] = {"providers": {"api_key": "synthetic-never-persist"}}
    with pytest.raises(HermesProfileError, match="secret" ):
        materialize(materializer, unsafe)

    linked_root = tmp_path / "linked"
    outside = tmp_path / "outside"
    linked_root.mkdir()
    outside.mkdir()
    (linked_root / "scopes").symlink_to(outside, target_is_directory=True)
    linked_materializer = HermesProfileMaterializer(linked_root)
    with pytest.raises(HermesProfilePathError, match="symlink"):
        materialize(linked_materializer, snapshot())
    assert list(outside.iterdir()) == []


def test_profile_materializer_rejects_unregistered_engine_revision(tmp_path: Path) -> None:
    materializer = HermesProfileMaterializer(tmp_path / "profiles")

    with pytest.raises(HermesProfileError, match="registered"):
        materializer.materialize(
            snapshot(),
            release_id="release-arbitrary-engine",
            scope_id="scope-arbitrary-engine",
            environment="staging",
            credential_handle="synthetic-handle",
            engine_revision="f" * 40,
        )


def test_profile_verification_rejects_symlinked_scope_parent_and_permissive_state_root(tmp_path: Path) -> None:
    materializer = HermesProfileMaterializer(tmp_path / "profiles")
    profile = materialize(materializer, snapshot(), scope_id="verify-scope")

    profile.state_root.chmod(0o755)
    with pytest.raises(HermesProfilePathError):
        profile.verify()
    profile.state_root.chmod(0o700)

    scopes_root = materializer.root / "scopes"
    original_scopes_root = materializer.root / "scopes-real"
    scopes_root.rename(original_scopes_root)
    scopes_root.symlink_to(original_scopes_root, target_is_directory=True)

    with pytest.raises(HermesProfilePathError):
        profile.verify()


@pytest.mark.asyncio
async def test_runner_rejects_wrong_source_for_valid_materialized_pin_before_spawn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hermes_source = tmp_path / "wrong-hermes-source"
    _source_fixture(hermes_source, run_agent_source="# wrong source at materialization time")
    materializer = HermesProfileMaterializer(tmp_path / "profiles")
    profile = materialize(materializer, snapshot(), scope_id="wrong-source-scope")
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        hermes_source=hermes_source,
        isolation_parent=tmp_path,
    )

    async def unexpected_spawn(*args: object, **kwargs: object) -> None:
        pytest.fail("worker spawn occurred before Hermes source pin verification")

    monkeypatch.setattr("modules.agent.infra.execution.hermes_worker_poc.runner.asyncio.create_subprocess_exec", unexpected_spawn)
    envelope = HermesExecutionEnvelope(
        request_id="wrong-source-run",
        scope_id="wrong-source-scope",
        provider="openai",
        model="fake-model",
        base_url="http://127.0.0.1:8765/v1",
        prompt="synthetic profile probe",
        deadline_seconds=5.0,
    )

    with pytest.raises(HermesWorkerError, match="source does not match"):
        await runner.execute(envelope, provider_api_key="fake-only-api-key", profile=profile)


@pytest.mark.asyncio
async def test_runner_rejects_source_modified_after_registration_before_spawn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    materializer = HermesProfileMaterializer(tmp_path / "profiles")
    hermes_source = tmp_path / "pinned-hermes-source-fixture"
    fixture_fingerprint = _source_fixture(hermes_source, run_agent_source="# registered fixture revision")
    monkeypatch.setitem(
        source_pin._REGISTERED_SOURCE_FINGERPRINTS,
        HERMES_ENGINE_REVISION,
        fixture_fingerprint,
    )
    profile = materializer.materialize(
        snapshot(),
        release_id="release-source-mismatch",
        scope_id="source-mismatch-scope",
        environment="staging",
        credential_handle="synthetic-handle",
        engine_revision=HERMES_ENGINE_REVISION,
    )
    (hermes_source / "run_agent.py").write_text("# modified after pin registration", encoding="utf-8")
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        hermes_source=hermes_source,
        isolation_parent=tmp_path,
    )

    async def unexpected_spawn(*args: object, **kwargs: object) -> None:
        pytest.fail("worker spawn occurred before Hermes source pin verification")

    monkeypatch.setattr("modules.agent.infra.execution.hermes_worker_poc.runner.asyncio.create_subprocess_exec", unexpected_spawn)
    envelope = HermesExecutionEnvelope(
        request_id="source-mismatch-run",
        scope_id="source-mismatch-scope",
        provider="openai",
        model="fake-model",
        base_url="http://127.0.0.1:8765/v1",
        prompt="synthetic profile probe",
        deadline_seconds=5.0,
    )

    with pytest.raises(HermesWorkerError, match="source does not match"):
        await runner.execute(envelope, provider_api_key="fake-only-api-key", profile=profile)


def test_profile_materializer_is_atomic_under_concurrent_same_release_writes(tmp_path: Path) -> None:
    materializer = HermesProfileMaterializer(tmp_path / "profiles")
    source = snapshot()

    with ThreadPoolExecutor(max_workers=6) as pool:
        profiles = list(
            pool.map(
                lambda index: materialize(materializer, source, scope_id=f"session-{index}"),
                range(12),
            )
        )

    assert len({profile.asset_digest for profile in profiles}) == 1
    assert len({profile.state_root for profile in profiles}) == 12
    assert all(profile.verify() for profile in profiles)
    assert not list((materializer.root / "assets").glob("*.tmp"))
    assert not list((materializer.root / "scopes").glob("*.tmp"))


@pytest.mark.asyncio
async def test_runner_uses_profile_state_and_explicit_child_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hermes_source = tmp_path / "hermes-source"
    fixture_fingerprint = _source_fixture(hermes_source, run_agent_source="# synthetic pinned Hermes source")
    monkeypatch.setitem(
        source_pin._REGISTERED_SOURCE_FINGERPRINTS,
        HERMES_ENGINE_REVISION,
        fixture_fingerprint,
    )
    materializer = HermesProfileMaterializer(tmp_path / "profiles")
    profile = materialize(materializer, snapshot(), scope_id="runtime-scope")
    worker = tmp_path / "probe_worker.py"
    worker.write_text(
        textwrap.dedent(
            """
            import json
            import hashlib
            import os
            import sys
            from pathlib import Path

            frame = json.loads(sys.stdin.readline())
            data = {
                "home": os.environ["HOME"],
                "hermes_home": os.environ["HERMES_HOME"],
                "xdg_state_home": os.environ["XDG_STATE_HOME"],
                "ambient_present": "WHF_PROFILE_AMBIENT" in os.environ,
                "credential_digest": hashlib.sha256(os.environ["OPENAI_API_KEY"].encode()).hexdigest(),
                "soul": (Path(os.environ["HERMES_HOME"]) / "SOUL.md").read_text(encoding="utf-8"),
            }
            def emit(value):
                print(json.dumps(value, separators=(",", ":")), flush=True)
            emit({"kind":"event","schema_version":frame["schema_version"],"request_id":frame["request_id"],
                  "event_id":"event-started","source_sequence":1,"name":"worker.started","data":{}})
            emit({"kind":"result","schema_version":frame["schema_version"],"request_id":frame["request_id"],
                  "scope_id":frame["scope_id"],"status":"completed",
                  "output":json.dumps(data),"error_code":None})
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "ambient-hermes-home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "ambient-xdg"))
    monkeypatch.setenv("WHF_PROFILE_AMBIENT", "must-not-inherit")
    runner = HermesProcessRunner(
        python_executable=sys.executable,
        hermes_source=hermes_source,
        worker_entrypoint=worker,
        isolation_parent=tmp_path,
    )
    envelope = HermesExecutionEnvelope(
        request_id="profile-run",
        scope_id="runtime-scope",
        provider="openai",
        model="fake-model",
        base_url="http://127.0.0.1:8765/v1",
        prompt="synthetic profile probe",
        deadline_seconds=5.0,
    )

    result = await runner.execute(envelope, provider_api_key="fake-only-api-key", profile=profile)

    observed = json.loads(result.output)
    assert observed["hermes_home"] == str(profile.state_root)
    assert observed["xdg_state_home"] == profile.runtime_environment["XDG_STATE_HOME"]
    assert observed["home"] != str(profile.state_root)
    assert observed["ambient_present"] is False
    assert observed["credential_digest"] == hashlib.sha256(b"fake-only-api-key").hexdigest()
    assert "RELEASE_MARKER_V1" in observed["soul"]
    assert os.environ["HERMES_HOME"] == str(tmp_path / "ambient-hermes-home")
    materializer.cleanup_scope(profile)
