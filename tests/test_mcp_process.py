"""Настоящие процессы: брокер и MCP по stdio. Проверяется жизненный цикл сессии."""

import json
import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest

CLI = [sys.executable, "-m", "hiha_agent_chat"]


def _until(check, timeout: float = 15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if result := check():
                return result
        except httpx.TransportError:
            pass
        time.sleep(0.05)
    raise AssertionError("condition was not met in time")


@pytest.fixture
def broker(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = os.environ | {
        "HIHA_STORAGE__PATH": str(tmp_path / "broker.db"),
        "HIHA_SERVER__PORT": str(port),
        "HIHA_BROKER_URL": f"http://127.0.0.1:{port}",
    }
    server = subprocess.Popen(CLI + ["server", "start"], env=env, cwd=tmp_path)
    client = httpx.Client(base_url=env["HIHA_BROKER_URL"])
    _until(lambda: client.get("/health").status_code == 200)
    yield client, env
    server.terminate()
    server.wait(timeout=10)


@pytest.mark.parametrize("mode", [[], ["--channel"]], ids=["tools", "channel"])
@pytest.mark.parametrize("stop", ["eof", "sigterm"])
def test_session_lives_exactly_as_long_as_the_process(broker, tmp_path, mode, stop) -> None:
    client, env = broker

    def online() -> list:
        return client.get("/api/v1/sessions", params={"online": True}).json()

    proc = subprocess.Popen(
        CLI + ["mcp", *mode],
        env=env | {"AGENT_NAME": "dev"},
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert len(_until(online)) == 1  # зарегистрирован при старте, без вызова инструментов

        def rpc(message: dict) -> None:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            proc.stdin.flush()

        init = {"protocolVersion": "2025-06-18", "capabilities": {}}
        init["clientInfo"] = {"name": "test", "version": "1"}
        rpc({"id": 1, "method": "initialize", "params": init})
        assert "result" in json.loads(proc.stdout.readline())
        rpc({"method": "notifications/initialized"})
        rpc({"id": 2, "method": "tools/list"})  # после этого канал начинает long-poll
        assert "result" in json.loads(proc.stdout.readline())
        time.sleep(0.5)
        assert len(online()) == 1

        if stop == "eof":
            proc.stdin.close()
        else:
            proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
        assert online() == []
        assert "Bearer" not in proc.stderr.read()  # токен не попадает в лог
    finally:
        if proc.poll() is None:
            proc.kill()
