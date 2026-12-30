"""Настоящие процессы: брокер и MCP по stdio. Жизненный цикл сессии и события канала.

Канал собран на внутренностях SDK `mcp`, поэтому при его обновлении эти тесты обязательны.
"""

import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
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
        time.sleep(1.5)
        assert online() == []  # клиент ещё не обращался: процесс без клиента сессию не заводит

        def rpc(message: dict) -> None:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            proc.stdin.flush()

        init = {"protocolVersion": "2025-06-18", "capabilities": {}}
        init["clientInfo"] = {"name": "test", "version": "1"}
        rpc({"id": 1, "method": "initialize", "params": init})
        assert "result" in json.loads(proc.stdout.readline())
        assert len(_until(online)) == 1  # зарегистрирован по initialize, без вызова инструментов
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


class ChannelProcess:
    """`hiha mcp --channel` и клиент MCP к нему: ответы и события канала читает отдельный поток."""

    def __init__(self, env: dict, cwd, agent: str) -> None:
        self.proc = subprocess.Popen(
            CLI + ["mcp", "--channel"],
            env=env | {"AGENT_NAME": agent},
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.events: queue.Queue = queue.Queue()
        self.answers: queue.Queue = queue.Queue()
        self.requests = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            message = json.loads(line)
            is_event = message.get("method") == "notifications/claude/channel"
            (self.events if is_event else self.answers).put(message)

    def _write(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        self.requests += 1
        self._write({"id": self.requests, "method": method, "params": params or {}})
        answer = self.answers.get(timeout=15)
        assert answer["id"] == self.requests
        return answer["result"]

    def initialize(self) -> dict:
        info = {"name": "test", "version": "1"}
        params = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": info}
        result = self.request("initialize", params)
        self._write({"method": "notifications/initialized"})
        return result

    def tool(self, name: str, **arguments) -> str:
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        return result["content"][0]["text"]

    def event(self, timeout: float = 5.0) -> dict | None:
        try:
            return self.events.get(timeout=timeout)["params"]
        except queue.Empty:
            return None

    def close(self) -> None:
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()


@pytest.fixture
def channel_agent(broker, tmp_path):
    """Канал роли dev и отправитель chair, который пишет ей письма через HTTP API."""
    client, env = broker
    agent = ChannelProcess(env, tmp_path, "dev")

    def post(path: str, token: str | None = None, **body) -> dict:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = client.post(f"/api/v1{path}", json=body, headers=headers)
        response.raise_for_status()
        return response.json()

    def dev_online() -> list:
        params = {"online": True, "agent_id": "dev"}
        return client.get("/api/v1/sessions", params=params).json()

    try:
        post("/agents", id="chair", role="chair")
        chair = post("/sessions", agent_id="chair")
        base, token = f"/sessions/{chair['id']}", chair["token"]
        topic = post(f"{base}/topics", token, title="t")["id"]

        def send(text: str) -> int:
            _until(dev_online)  # сессия dev заводится по initialize, в фоне
            return post(f"{base}/messages", token, to=["dev"], text_msg=text, topic_id=topic)["id"]

        yield agent, send
    finally:
        agent.close()


def test_channel_rings_only_after_the_client_listed_the_tools(channel_agent) -> None:
    agent, send = channel_agent
    capabilities = agent.initialize()["capabilities"]
    assert capabilities["experimental"]["claude/channel"] == {}  # без этого Claude не канал
    send("one")
    assert agent.event(timeout=3) is None
    agent.request("tools/list")
    event = agent.event()  # то же письмо доходит: молчание было из-за клиента, а не сломанный канал
    assert event and event["meta"] == {"letters": "1", "topic_ids": "1"}


def test_channel_rings_for_a_letter_behind_the_one_in_hand(channel_agent) -> None:
    """D1 на настоящем процессе: письмо 2 приходит, пока письмо 1 взято и не отвечено."""
    agent, send = channel_agent
    agent.initialize()
    agent.request("tools/list")
    first = send("one")
    assert agent.event()
    assert f"#{first} " in agent.tool("inbox")
    send("two")
    agent.tool("send", to=["chair"], text="reply", reply_to=first)
    assert agent.event(), "no event for the second letter"
