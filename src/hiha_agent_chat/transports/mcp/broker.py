"""Клиент брокера для MCP-процесса: HTTP API v1 с токеном сессии.

MCP-сервер не ходит в БД напрямую, он такой же клиент API, как любой другой runtime.
Сессия регистрируется лениво, при первом обращении, и перерегистрируется, если брокер
считает её закрытой (lease истёк, пока Claude молчал): письма старой сессии вернутся в очередь.
"""

import logging
import os
from typing import Any

import httpx

from hiha_agent_chat.config import get_settings

API = "/api/v1"

logging.getLogger("httpx").setLevel(logging.WARNING)  # его INFO-строки на каждый запрос лишние


class BrokerError(Exception):
    """Ошибка брокера: текст и код приходят из его ответа, английские."""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


class Broker:
    def __init__(
        self,
        agent: str,
        *,
        role: str | None = None,
        runtime_session_id: str | None = None,
        cwd: str | None = None,
        client: httpx.Client | None = None,
    ):
        self.agent = agent
        self.role = role or agent
        self.runtime_session_id = runtime_session_id
        self.cwd = cwd or os.getcwd()
        self.base_url = os.environ.get("HIHA_BROKER_URL") or self._default_url()
        self.client = client or httpx.Client(base_url=self.base_url, timeout=5)
        self.session_id: int | None = None
        self.token: str | None = None

    @staticmethod
    def _default_url() -> str:
        server = get_settings().server
        return f"http://{server.host}:{server.port}"

    # --- запросы ---

    def _send(self, method: str, path: str, *, auth: bool, **kwargs: Any) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.token}"} if auth else {}
        try:
            return self.client.request(
                method, API + path.replace("{sid}", str(self.session_id)), headers=headers, **kwargs
            )
        except httpx.TransportError:
            raise BrokerError(
                f"Broker is not reachable at {self.base_url}; is `hiha_agent_chat server start` running?",
                "unreachable",
            ) from None

    def _call(self, method: str, path: str, *, session: bool = False, **kwargs: Any) -> Any:
        """session=True: действие от имени сессии, `{sid}` в пути подставляется."""
        if session and self.session_id is None:
            self.connect()
        if "params" in kwargs:  # None в query httpx отправил бы пустой строкой
            kwargs["params"] = {k: v for k, v in kwargs["params"].items() if v is not None}
        response = self._send(method, path, auth=session, **kwargs)
        if session and response.status_code in (401, 409) and self._lost(response):
            self.connect()  # сессию закрыли: берём новую и повторяем один раз
            response = self._send(method, path, auth=True, **kwargs)
        if response.status_code >= 400:
            body = self._json(response)
            raise BrokerError(
                body.get("detail", f"HTTP {response.status_code}"), body.get("code", "error")
            )
        return None if response.status_code == 204 else response.json()

    @staticmethod
    def _json(response: httpx.Response) -> dict:
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def _lost(self, response: httpx.Response) -> bool:
        return self._json(response).get("code") in ("session_expired", "unauthorized")

    # --- сессия ---

    def connect(self) -> None:
        """Агент (если его нет) и новая сессия; токен хранится только здесь."""
        if self._send("GET", f"/agents/{self.agent}", auth=False).status_code == 404:
            self._call("POST", "/agents", json={"id": self.agent, "role": self.role})
        started = self._call(
            "POST",
            "/sessions",
            json={
                "agent_id": self.agent,
                "runtime_session_id": self.runtime_session_id,
                "cwd": self.cwd,
                "pid": os.getpid(),
            },
        )
        self.session_id, self.token = started["id"], started["token"]

    def close(self) -> None:
        """Штатный выход: сессия становится offline, её письма возвращаются в очередь."""
        if self.session_id is None:
            return
        try:
            self._send("DELETE", "/sessions/{sid}", auth=True)
        except BrokerError:
            pass  # брокер недоступен: сессию закроет истечение lease
        self.session_id = self.token = None

    # --- операции ---

    def agents(self) -> list[dict]:
        return self._call("GET", "/agents")

    def online_sessions(self) -> list[dict]:
        return self._call("GET", "/sessions", params={"online": True})

    def topics(self) -> list[dict]:
        return self._call("GET", "/topics")

    def history(self, limit: int = 10, agent_id: str | None = None) -> list[dict]:
        return self._call("GET", "/messages", params={"limit": limit, "agent_id": agent_id})

    def tokens(self, topic_id: int | None = None) -> dict:
        return self._call("GET", "/messages/tokens", params={"topic_id": topic_id})

    def inbox(self, topic_id: int | None = None) -> dict | None:
        return self._call(
            "POST", "/sessions/{sid}/inbox", session=True, params={"topic_id": topic_id}
        )

    def pending(self) -> list[dict]:
        return self._call("GET", "/sessions/{sid}/pending", session=True)

    def wait(self, timeout: int = 30) -> list[dict] | None:
        """Long-poll: список ждущих писем или None. Вызов продлевает lease сессии."""
        return self._call(
            "GET",
            "/sessions/{sid}/wait",
            session=True,
            params={"timeout": timeout},
            timeout=timeout + 10,
        )

    def open_topic(self, title: str, priority: str = "normal") -> dict:
        return self._call(
            "POST",
            "/sessions/{sid}/topics",
            session=True,
            json={"title": title, "priority": priority},
        )

    def update_topic(
        self, topic_id: int, status: str | None = None, priority: str | None = None
    ) -> dict:
        body = {k: v for k, v in (("status", status), ("priority", priority)) if v}
        return self._call("PATCH", f"/sessions/{{sid}}/topics/{topic_id}", session=True, json=body)

    def send(self, **body: Any) -> dict:
        """body: to, to_sessions, text_msg, topic_id, reply_to, files, links."""
        return self._call("POST", "/sessions/{sid}/messages", session=True, json=body)
