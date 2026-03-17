import pytest

from agent_tools.backends.local_backend import LocalFileSystemBackend


pytest_plugins = ("pytest_asyncio",)


@pytest.mark.asyncio
async def test_shell_exec_preserves_environment_with_same_session_id(tmp_path):
    backend = LocalFileSystemBackend(str(tmp_path))

    await backend.shell_exec("build-session", str(tmp_path), "export DEMO_FLAG=superpower")
    result = await backend.shell_exec("build-session", str(tmp_path), "printf '%s' \"$DEMO_FLAG\"")

    assert "exit code is `0`" in result
    assert "superpower" in result

    await backend.close()


@pytest.mark.asyncio
async def test_shell_exec_keeps_sessions_isolated(tmp_path):
    backend = LocalFileSystemBackend(str(tmp_path))

    await backend.shell_exec("session-a", str(tmp_path), "export DEMO_FLAG=alpha")
    result = await backend.shell_exec("session-b", str(tmp_path), "printf '%s' \"${DEMO_FLAG:-missing}\"")

    assert "exit code is `0`" in result
    assert "missing" in result

    await backend.close()
