"""Spawn-argument contract for every SDK launch path.

Each test launches a small recorder executable in place of ``droid``. The
recorder saves the argv, working directory and selected environment it was
started with, then exits, so assertions see what the operating system
actually passed to the child process.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import TYPE_CHECKING, Any

import pytest

import droid_sdk._high_level._client as client_module
from droid_sdk import Runtime, Session, list_models, run
from droid_sdk.client import DroidClient
from droid_sdk.errors import DroidError
from droid_sdk.query import query
from droid_sdk.transport import ProcessTransport
from tests.helpers import InMemoryTransport

if TYPE_CHECKING:
    from pathlib import Path

PAIRED_DEFAULT_ARGV = [
    "exec",
    "--input-format",
    "stream-jsonrpc",
    "--output-format",
    "stream-jsonrpc",
]

RUNTIME_ARGS_CASES = [
    pytest.param((), id="runtime-args-empty"),
    pytest.param(("--example",), id="runtime-args-nonempty"),
    pytest.param(
        ("--output-format", "stream-json"),
        id="runtime-args-duplicate-format-flag",
    ),
    pytest.param(("--", "--literal"), id="runtime-args-double-dash"),
]

_RECORDED_ENV_KEYS = ("SPAWN_ARGS_MARKER", "FACTORY_API_KEY")

_RECORDER_SOURCE = """\
#!{python}
import json
import os
import sys

record_path = os.environ["SPAWN_ARGS_RECORD"]
record = {{
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "env": {{key: os.environ.get(key) for key in {env_keys!r}}},
}}
with open(record_path + ".tmp", "w") as handle:
    json.dump(record, handle)
os.replace(record_path + ".tmp", record_path)
"""


class Recorder:
    def __init__(self, directory: Path) -> None:
        self.executable = directory / "fake-droid"
        self.record_path = directory / "spawn-record.json"
        self.executable.write_text(
            _RECORDER_SOURCE.format(python=sys.executable, env_keys=_RECORDED_ENV_KEYS)
        )
        self.executable.chmod(0o755)

    async def read(self, timeout: float = 10.0) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + timeout
        while not self.record_path.exists():
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError("recorder was never started")
            await asyncio.sleep(0.01)
        record: dict[str, Any] = json.loads(self.record_path.read_text())
        return record


@pytest.fixture
def recorder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Recorder:
    tool_dir = tmp_path / "bin"
    tool_dir.mkdir()
    instance = Recorder(tool_dir)
    monkeypatch.setenv("SPAWN_ARGS_RECORD", str(instance.record_path))
    monkeypatch.delenv("SPAWN_ARGS_MARKER", raising=False)
    monkeypatch.delenv("FACTORY_API_KEY", raising=False)
    return instance


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


def _runtime(recorder: Recorder, args: tuple[str, ...]) -> Runtime:
    return Runtime(
        executable=recorder.executable,
        args=args,
        env={"SPAWN_ARGS_MARKER": "from-runtime-env"},
    )


def _assert_high_level_spawn(
    record: dict[str, Any], args: tuple[str, ...], workdir: Path
) -> None:
    assert record["argv"] == [*PAIRED_DEFAULT_ARGV, *args]
    assert record["cwd"] == str(workdir.resolve())
    assert record["env"] == {
        "SPAWN_ARGS_MARKER": "from-runtime-env",
        "FACTORY_API_KEY": "test-key",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("args", RUNTIME_ARGS_CASES)
async def test_run_spawn_args(
    recorder: Recorder, workdir: Path, args: tuple[str, ...]
) -> None:
    with pytest.raises(DroidError):
        await asyncio.wait_for(
            run(
                "hello",
                cwd=workdir,
                runtime=_runtime(recorder, args),
                api_key="test-key",
            ),
            timeout=20,
        )
    _assert_high_level_spawn(await recorder.read(), args, workdir)


@pytest.mark.asyncio
@pytest.mark.parametrize("args", RUNTIME_ARGS_CASES)
async def test_session_open_spawn_args(
    recorder: Recorder, workdir: Path, args: tuple[str, ...]
) -> None:
    session = Session(
        cwd=workdir,
        runtime=_runtime(recorder, args),
        api_key="test-key",
    )
    try:
        with pytest.raises(DroidError):
            await asyncio.wait_for(session.open(), timeout=20)
    finally:
        await session.close()
    _assert_high_level_spawn(await recorder.read(), args, workdir)


@pytest.mark.asyncio
@pytest.mark.parametrize("args", RUNTIME_ARGS_CASES)
async def test_list_models_spawn_args(
    recorder: Recorder, workdir: Path, args: tuple[str, ...]
) -> None:
    with pytest.raises(DroidError):
        await asyncio.wait_for(
            list_models(
                cwd=workdir,
                runtime=_runtime(recorder, args),
                api_key="test-key",
            ),
            timeout=20,
        )
    _assert_high_level_spawn(await recorder.read(), args, workdir)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exec_args", "expected_argv"),
    [
        pytest.param(None, PAIRED_DEFAULT_ARGV, id="exec-args-none-uses-default"),
        pytest.param([], [], id="exec-args-empty-spawns-no-args"),
        pytest.param(
            ["--custom", "--"],
            ["--custom", "--"],
            id="exec-args-list-replaces-default",
        ),
    ],
)
async def test_process_transport_spawn_args(
    recorder: Recorder,
    workdir: Path,
    exec_args: list[str] | None,
    expected_argv: list[str],
) -> None:
    transport = ProcessTransport(
        exec_path=str(recorder.executable),
        exec_args=exec_args,
        cwd=str(workdir),
        env={"SPAWN_ARGS_MARKER": "from-transport-env"},
    )
    await transport.connect()
    try:
        record = await recorder.read()
    finally:
        await transport.close()
    assert record["argv"] == expected_argv
    assert record["cwd"] == str(workdir)
    assert record["env"] == {
        "SPAWN_ARGS_MARKER": "from-transport-env",
        "FACTORY_API_KEY": None,
    }


@pytest.mark.asyncio
async def test_droid_client_exec_path_fallback_spawn_args(
    recorder: Recorder, workdir: Path
) -> None:
    client = DroidClient(
        exec_path=str(recorder.executable),
        cwd=str(workdir),
        env={"SPAWN_ARGS_MARKER": "from-client-env"},
    )
    await client.connect()
    try:
        record = await recorder.read()
    finally:
        await client.close()
    assert record["argv"] == PAIRED_DEFAULT_ARGV
    assert record["cwd"] == str(workdir)
    assert record["env"] == {
        "SPAWN_ARGS_MARKER": "from-client-env",
        "FACTORY_API_KEY": None,
    }


@pytest.mark.asyncio
async def test_query_spawn_args(recorder: Recorder, workdir: Path) -> None:
    async def consume() -> None:
        async for _ in query(
            "hello", exec_path=str(recorder.executable), cwd=str(workdir)
        ):
            pass

    with pytest.raises(DroidError):
        await asyncio.wait_for(consume(), timeout=20)
    record = await recorder.read()
    assert record["argv"] == PAIRED_DEFAULT_ARGV
    assert record["cwd"] == str(workdir)


@pytest.mark.asyncio
async def test_supplied_transport_is_used_without_spawning(
    recorder: Recorder, workdir: Path
) -> None:
    transport = InMemoryTransport()
    await transport.connect()
    runtime = Runtime(
        executable=recorder.executable,
        args=("--example",),
        env={"SPAWN_ARGS_MARKER": "unused"},
        transport=transport,
    )
    selected = client_module._runtime_transport(
        runtime, api_key="test-key", cwd=workdir
    )
    assert selected is transport
    await asyncio.sleep(0.1)
    assert not recorder.record_path.exists()
