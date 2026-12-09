"""Async subprocess runner for the unregistered Hermes bridge POC."""

from __future__ import annotations

import asyncio
import inspect
import os
import shutil
import signal
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path

from modules.agent.application.interfaces.engine_registry import HERMES_ENGINE_REVISION

from .protocol import (
    MAX_FRAME_BYTES,
    HermesExecutionEnvelope,
    HermesExecutionEvent,
    HermesExecutionResult,
    HermesProtocolError,
    parse_json_frame,
)
from .profile_materializer import HermesMaterializedProfile, HermesProfileError
from .source_pin import HermesSourcePinError, verify_registered_hermes_source

EventCallback = Callable[[HermesExecutionEvent], object | Awaitable[object]]
MAX_STDERR_BYTES = 32 * 1024
MAX_EVENTS = 1024


def _contains_secret(value: object, secret: str) -> bool:
    """Check decoded JSON values so escaped strings cannot bypass secret checks."""
    if isinstance(value, str):
        return secret in value
    if isinstance(value, Mapping):
        return any(
            (isinstance(key, str) and secret in key) or _contains_secret(child, secret)
            for key, child in value.items()
        )
    if isinstance(value, list):
        return any(_contains_secret(child, secret) for child in value)
    return False


class HermesWorkerError(RuntimeError):
    """Worker launch, exit, or protocol failure without upstream details."""


class HermesWorkerTimeout(HermesWorkerError):
    """The worker exceeded its request deadline and was terminated."""


class HermesWorkerCancelled(HermesWorkerError):
    """The caller cancelled the request and its worker process group was stopped."""


class HermesProcessRunner:
    """Launch one Hermes worker with a clean, private filesystem and environment."""

    def __init__(
        self,
        *,
        python_executable: str | Path,
        hermes_source: str | Path,
        worker_entrypoint: str | Path | None = None,
        isolation_parent: str | Path | None = None,
    ) -> None:
        # Preserve venv symlinks: resolving ``.venv/bin/python`` bypasses the
        # environment's site-packages and runs the base interpreter instead.
        self.python_executable = str(Path(python_executable).absolute())
        self.hermes_source = Path(hermes_source).resolve()
        self.worker_entrypoint = Path(worker_entrypoint or Path(__file__).with_name("worker.py")).resolve()
        self.isolation_parent = Path(isolation_parent or tempfile.gettempdir()).resolve()

    async def execute(
        self,
        envelope: HermesExecutionEnvelope,
        *,
        provider_api_key: str,
        on_event: EventCallback | None = None,
        profile: HermesMaterializedProfile | None = None,
    ) -> HermesExecutionResult:
        if not Path(self.python_executable).is_file() or not self.hermes_source.is_dir() or not self.worker_entrypoint.is_file():
            raise HermesWorkerError("worker configuration is unavailable")
        if not self.isolation_parent.is_dir():
            raise HermesWorkerError("isolation parent is unavailable")
        if not isinstance(provider_api_key, str) or not provider_api_key or len(provider_api_key) > 4096:
            raise HermesWorkerError("provider credential is invalid")
        if "\x00" in provider_api_key or "\n" in provider_api_key or "\r" in provider_api_key:
            raise HermesWorkerError("provider credential is invalid")
        if profile is not None:
            if (
                profile.provider != envelope.provider
                or profile.model != envelope.model
                or profile.base_url != envelope.base_url
            ):
                raise HermesWorkerError("materialized profile does not match the request model")
            try:
                profile.verify()
            except HermesProfileError as exc:
                raise HermesWorkerError("materialized profile failed verification") from exc
            try:
                verify_registered_hermes_source(self.hermes_source, profile.engine_revision)
            except HermesSourcePinError as exc:
                raise HermesWorkerError("Hermes source does not match the materialized engine revision") from exc

        request_mapping = envelope.to_mapping()
        request_line = envelope.to_json_line().encode("utf-8")
        if _contains_secret(request_mapping, provider_api_key) or provider_api_key.encode("utf-8") in request_line:
            raise HermesProtocolError("provider credential cannot appear in request frame")

        run_root = Path(tempfile.mkdtemp(prefix="hermes-poc-", dir=self.isolation_parent))
        os.chmod(run_root, 0o700)
        home = run_root / "home"
        hermes_home = profile.state_root if profile is not None else run_root / "hermes-home"
        workdir = run_root / "work"
        for directory in (home, workdir):
            directory.mkdir(mode=0o700)
        if profile is None:
            hermes_home.mkdir(mode=0o700)
            xdg_state_home = home / ".local" / "state"
        else:
            xdg_state_home = Path(profile.runtime_environment["XDG_STATE_HOME"])
        env = self._child_environment(
            home=home,
            hermes_home=hermes_home,
            xdg_state_home=xdg_state_home,
            workdir=workdir,
            provider_api_key=provider_api_key,
        )

        proc: asyncio.subprocess.Process | None = None
        spawn_task: asyncio.Task[asyncio.subprocess.Process] | None = None
        stderr_task: asyncio.Task[None] | None = None
        stderr_capture = bytearray()
        try:
            deadline_at = asyncio.get_running_loop().time() + float(envelope.deadline_seconds)
            spawn_task = asyncio.create_task(
                asyncio.create_subprocess_exec(
                    self.python_executable,
                    str(self.worker_entrypoint),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=workdir,
                    env=env,
                    start_new_session=True,
                    limit=MAX_FRAME_BYTES + 1,
                )
            )
            async with asyncio.timeout_at(deadline_at):
                # Shield spawn so a deadline/cancel race can still retrieve and
                # terminate a process that was created as the await was cancelled.
                running_proc = await asyncio.shield(spawn_task)
                proc = running_proc
                assert running_proc.stdin is not None and running_proc.stdout is not None and running_proc.stderr is not None
                stderr_task = asyncio.create_task(self._drain_stderr(running_proc.stderr, stderr_capture))
                running_proc.stdin.write(request_line)
                await running_proc.stdin.drain()
                running_proc.stdin.close()
                result = await self._read_protocol(running_proc, envelope, provider_api_key, on_event)
            # A worker may not leave background descendants after reporting a result.
            await asyncio.shield(self._stop_process_group(running_proc))
            return result
        except TimeoutError as exc:
            proc = proc or await self._collect_spawn(spawn_task)
            if proc is not None:
                await asyncio.shield(self._stop_process_group(proc))
            raise HermesWorkerTimeout("Hermes worker exceeded its deadline") from exc
        except asyncio.CancelledError as exc:
            proc = proc or await self._collect_spawn(spawn_task)
            if proc is not None:
                await asyncio.shield(self._stop_process_group(proc))
            raise HermesWorkerCancelled("Hermes worker was cancelled") from exc
        except HermesWorkerError:
            if proc is not None:
                await asyncio.shield(self._stop_process_group(proc))
            raise
        except HermesProtocolError:
            if proc is not None:
                await asyncio.shield(self._stop_process_group(proc))
            raise
        except Exception as exc:
            if proc is not None:
                await asyncio.shield(self._stop_process_group(proc))
            raise HermesWorkerError("Hermes worker failed") from exc
        except BaseException:
            proc = proc or await self._collect_spawn(spawn_task)
            if proc is not None:
                await asyncio.shield(self._stop_process_group(proc))
            raise
        finally:
            if stderr_task is not None:
                try:
                    await asyncio.shield(stderr_task)
                except asyncio.CancelledError:
                    pass
            shutil.rmtree(run_root, ignore_errors=True)

    async def _collect_spawn(
        self, spawn_task: asyncio.Task[asyncio.subprocess.Process] | None
    ) -> asyncio.subprocess.Process | None:
        if spawn_task is None:
            return None
        try:
            return await asyncio.wait_for(asyncio.shield(spawn_task), timeout=1.0)
        except asyncio.CancelledError:
            return None
        except Exception:
            return None

    def _child_environment(
        self,
        *,
        home: Path,
        hermes_home: Path,
        xdg_state_home: Path,
        workdir: Path,
        provider_api_key: str,
    ) -> dict[str, str]:
        # This is intentionally not os.environ.copy(): no ambient provider, proxy,
        # cloud, callback, database, or service credentials enter the child.
        return {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "HOME": str(home),
            "HERMES_HOME": str(hermes_home),
            "TMPDIR": str(workdir),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(xdg_state_home),
            "PYTHONPATH": str(self.hermes_source),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HERMES_SAFE_MODE": "1",
            # Supported Hermes controls: one streaming attempt per isolated
            # worker; Woobe owns retry and per-attempt metering.
            "HERMES_STREAM_RETRIES": "0",
            "OPENAI_API_KEY": provider_api_key,
            "WHF_HERMES_SOURCE": str(self.hermes_source),
            "WHF_HERMES_SOURCE_REVISION": HERMES_ENGINE_REVISION,
        }

    async def _drain_stderr(self, reader: asyncio.StreamReader, capture: bytearray) -> None:
        while chunk := await reader.read(4096):
            remaining = MAX_STDERR_BYTES - len(capture)
            if remaining > 0:
                capture.extend(chunk[:remaining])

    async def _read_protocol(
        self,
        proc: asyncio.subprocess.Process,
        envelope: HermesExecutionEnvelope,
        provider_api_key: str,
        on_event: EventCallback | None,
    ) -> HermesExecutionResult:
        assert proc.stdout is not None
        result: HermesExecutionResult | None = None
        event_ids: set[str] = set()
        expected_sequence = 1
        while True:
            try:
                line = await proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError) as exc:
                raise HermesProtocolError("worker frame exceeds byte limit") from exc
            if not line:
                break
            if len(line) > MAX_FRAME_BYTES or not line.endswith(b"\n"):
                raise HermesProtocolError("worker frame exceeds byte limit")
            frame = parse_json_frame(line[:-1])
            if _contains_secret(frame, provider_api_key) or provider_api_key.encode("utf-8") in line:
                raise HermesProtocolError("worker frame contains provider credential")
            kind = frame.get("kind")
            if result is not None:
                raise HermesProtocolError("worker emitted a frame after its result")
            if kind == "event":
                event = HermesExecutionEvent.from_mapping(frame)
                if event.request_id != envelope.request_id:
                    raise HermesProtocolError("event request id mismatch")
                if event.source_sequence != expected_sequence or event.event_id in event_ids:
                    raise HermesProtocolError("event order or id is invalid")
                expected_sequence += 1
                event_ids.add(event.event_id)
                if len(event_ids) > MAX_EVENTS:
                    raise HermesProtocolError("worker event count exceeds limit")
                if on_event is not None:
                    callback_result = on_event(event)
                    if inspect.isawaitable(callback_result):
                        await callback_result
            elif kind == "result":
                result = HermesExecutionResult.from_mapping(frame)
                if result.request_id != envelope.request_id or result.scope_id != envelope.scope_id:
                    raise HermesProtocolError("result identity mismatch")
                if provider_api_key in result.output:
                    raise HermesProtocolError("worker result contains provider credential")
            else:
                raise HermesProtocolError("unknown worker frame kind")

        return_code = await proc.wait()
        if return_code != 0:
            raise HermesWorkerError("Hermes worker exited unsuccessfully")
        if result is None:
            raise HermesProtocolError("worker exited without a result")
        return result

    async def _stop_process_group(self, proc: asyncio.subprocess.Process) -> None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=0.25)
        except TimeoutError:
            pass
        # The worker may have exited while leaving a child in its process group.
        # Escalate against the original group as well as waiting for the leader.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await proc.wait()
