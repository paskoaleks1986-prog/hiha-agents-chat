"""Клиент брокера для MCP-процесса: HTTP API v1 с токеном сессии.

MCP-сервер не ходит в БД напрямую, он такой же клиент API, как любой другой runtime.
Одна сессия на MCP-процесс: регистрируется при старте (если брокер недоступен — при первом
обращении) и перерегистрируется, если брокер считает её закрытой (её снял оператор или брокер
был недоступен дольше срока): письма старой сессии вернутся в очередь. Инструменты и канал работают из разных
потоков, поэтому регистрация и закрытие идут под блокировкой.

С keepalive отдельный поток подтверждает, что процесс жив: тогда срок сессии короткий и убитая
сессия быстро освобождает письма, а долго думающая не теряет их.
"""

import logging
import os
import sys
import threading
import traceback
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
        attended: bool = False,
        client: httpx.Client | None = None,
        keepalive: bool = False,
    ):
        self.agent = agent
        self.role = role or agent
        self.role_given = bool(role)  # заданную роль обновляем и у существующего агента
        self.runtime_session_id = runtime_session_id
        self.attended = attended  # переживает перерегистрацию: задан процессу, а не сессии
        self.cwd = cwd or os.getcwd()
        self.base_url = os.environ.get("HIHA_BROKER_URL") or self._default_url()
        self.client = client or httpx.Client(
            # дольше, чем сервер ждёт занятую БД (5 с): иначе клиент считает ушедшее письмо потерянным
            base_url=self.base_url,
            timeout=15,
        )
        self.session_id: int | None = None
        self.token: str | None = None
        self._lock = threading.RLock()
        self._closed = False  # после close() новую сессию не заводим
        self.keepalive = keepalive
        self.heartbeat_seconds = 30.0  # пока брокер не назвал свой
        self._stop = threading.Event()
        self._pulse: threading.Thread | None = None

    @staticmethod
    def _default_url() -> str:
        server = get_settings().server
        return f"http://{server.host}:{server.port}"

    # --- запросы ---

    def _send(
        self, method: str, path: str, *, creds: tuple[int, str] | None = None, **kwargs: Any
    ) -> httpx.Response:
        headers = {}
        if creds is not None:
            path = path.replace("{sid}", str(creds[0]))
            headers["Authorization"] = f"Bearer {creds[1]}"
        try:
            return self.client.request(method, API + path, headers=headers, **kwargs)
        except httpx.TransportError:
            raise BrokerError(
                f"Broker is not reachable at {self.base_url}; is `hiha server start` running?",
                "unreachable",
            ) from None

    def _call(self, method: str, path: str, *, session: bool = False, **kwargs: Any) -> Any:
        """session=True: действие от имени сессии, `{sid}` в пути подставляется."""
        creds = self._credentials() if session else None
        if "params" in kwargs:  # None в query httpx отправил бы пустой строкой
            kwargs["params"] = {k: v for k, v in kwargs["params"].items() if v is not None}
        response = self._send(method, path, creds=creds, **kwargs)
        if creds and response.status_code in (401, 409) and self._lost(response):
            # сессию закрыли: берём новую и повторяем один раз
            response = self._send(method, path, creds=self._credentials(lost=creds[0]), **kwargs)
        if response.status_code >= 400:
            body = self._json(response)
            raise BrokerError(
                body.get("detail", f"HTTP {response.status_code}"), body.get("code", "error")
            )
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError:
            raise self._unexpected() from None

    def _unexpected(self) -> BrokerError:
        """Ответ не по протоколу (на порту не брокер, оборванное тело): подробности в stderr."""
        traceback.print_exc(file=sys.stderr)
        return BrokerError(
            f"Unexpected response from {self.base_url}: is it a HiHaAgentChat broker?",
            "bad_response",
        )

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

    def _credentials(self, lost: int | None = None) -> tuple[int, str]:
        """(id, токен) своей сессии; нет сессии или она равна `lost` — регистрируем новую.

        Если другой поток уже заменил потерянную сессию, берём его замену, а не заводим ещё одну.
        """
        with self._lock:
            if self._closed:
                raise BrokerError("MCP process is shutting down", "closed")
            if self.session_id is None or self.session_id == lost:
                self._register()
            return self.session_id, self.token

    def _register(self) -> None:
        """Агент (если его нет) и новая сессия; токен хранится только здесь."""
        if self.role_given or self._send("GET", f"/agents/{self.agent}").status_code == 404:
            self._call("POST", "/agents", json={"id": self.agent, "role": self.role})
        started = self._call(
            "POST",
            "/sessions",
            json={
                "agent_id": self.agent,
                "runtime_session_id": self.runtime_session_id,
                "cwd": self.cwd,
                "pid": os.getpid(),
                "attended": self.attended,
                "keepalive": self.keepalive,
            },
        )
        try:
            self.session_id, self.token = started["id"], started["token"]
        except (KeyError, TypeError):
            raise self._unexpected() from None
        self.heartbeat_seconds = started.get("heartbeat_seconds") or self.heartbeat_seconds

    def connect(self) -> None:
        """Регистрирует сессию, если её ещё нет. Повторный вызов ничего не делает."""
        self._credentials()

    def start(self) -> None:
        """Регистрация при старте процесса: агент сразу виден и ему можно дать задачу.

        Брокер недоступен — не мешаем запуску, зарегистрируемся при первом обращении.
        """
        try:
            self.connect()
        except BrokerError as exc:  # stdout занят протоколом, пишем в stderr
            print(f"hiha-agent-chat: {exc}", file=sys.stderr, flush=True)
        if self.keepalive and self._pulse is None:
            self._pulse = threading.Thread(target=self._beat, args=(os.getppid(),), daemon=True)
            self._pulse.start()

    def _beat(self, parent: int) -> None:
        """Подтверждает, что процесс жив. Истёкшую сессию заменяет, не дожидаясь вызова агента."""
        failing = False
        while not self._stop.wait(self.heartbeat_seconds):
            if os.getppid() != parent:  # runtime умер, а процесс остался: сессии пора истечь
                return
            try:
                self._call("POST", "/sessions/{sid}/heartbeat", session=True)
                failing = False
            except BrokerError as exc:
                if not failing and exc.code != "closed":  # одна строка на сбой, а не на каждый удар
                    print(f"hiha-agent-chat heartbeat: {exc}", file=sys.stderr, flush=True)
                failing = True
            except Exception:  # поток не должен умирать молча
                traceback.print_exc(file=sys.stderr)

    def close(self) -> None:
        """Штатный выход: сессия становится offline, её письма возвращаются в очередь."""
        self._stop.set()
        with self._lock:
            self._closed = True
            if self.session_id is None:
                return
            try:
                self._send("DELETE", "/sessions/{sid}", creds=(self.session_id, self.token))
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

    def history(
        self, limit: int = 10, agent_id: str | None = None, topic_id: int | None = None
    ) -> list[dict]:
        params = {"limit": limit, "agent_id": agent_id, "topic_id": topic_id}
        return self._call("GET", "/messages", params=params)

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

    def close_topic(self, topic_id: int, text_msg: str) -> dict:
        return self._call(
            "POST",
            f"/sessions/{{sid}}/topics/{topic_id}/close",
            session=True,
            json={"text_msg": text_msg},
        )

    def add_recipient(self, message_id: int, agent_id: str, listener: bool = False) -> dict:
        return self._call(
            "POST",
            f"/sessions/{{sid}}/messages/{message_id}/recipients",
            session=True,
            json={"agent_id": agent_id, "listener": listener},
        )

    def send(self, **body: Any) -> dict:
        """body: to, to_sessions, text_msg, topic_id, reply_to, files, links."""
        return self._call("POST", "/sessions/{sid}/messages", session=True, json=body)
