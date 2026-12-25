"""Хук Claude Code SessionStart: стартовый контекст роли из брокера.

Запускается отдельным процессом при старте, возобновлении, /clear, сжатии и ответвлении сессии.
Только читает (один GET): сессию брокера ведёт MCP-процесс, хук её не регистрирует и не трогает.
Старту Claude Code не мешает: при любой ошибке выходит с кодом 0, подробности — в stderr.
"""

import json
import os
import sys
from urllib.parse import quote

import httpx

from hiha_agent_chat.textsafe import one_line

MAX_CHARS = 4000  # Claude Code обрезает контекст хука на 10 000 символов; держимся далеко
TIMEOUT = 2.0  # секунды на запрос; у самого хука в hooks.json — 5
# после этих событий MCP-процесс и его сессия брокера остаются прежними
SAME_SESSION = {"clear": "cleared", "compact": "compacted"}


def _broker_url() -> str:
    url = os.environ.get("HIHA_BROKER_URL")
    if not url:
        from hiha_agent_chat.transports.mcp.broker import Broker

        url = Broker._default_url()  # тот же адрес, что возьмёт MCP-процесс
    return url.rstrip("/")


def _topic_line(topic: dict, me: str, seat: str) -> str:
    """seat — что сказать о теме, которую уже ведёт сессия роли (пусто — ничего)."""
    opener = "you" if topic["opened_by"] == me else one_line(str(topic["opened_by"]))
    parts = [topic["status"]]
    if topic["priority"] != "normal":
        parts.append(topic["priority"])
    parts += [f"opened by {opener}", f"messages: {topic['messages']}"]
    taken = bool(seat and topic.get("seat_taken"))
    if topic["waiting"] and not taken:  # письма занятой темы достанутся той, кто её ведёт
        parts.append(f"awaiting your answer: {topic['waiting']}")
    if taken:
        parts.append(seat)
    return f'- #{topic["id"]} "{one_line(str(topic["title"]))[:120]}" — {", ".join(parts)}'


def render(context: dict, source: str = "") -> str:
    """Текст для агента. Названия и роли — чужой текст: в одну строку, без управляющих символов."""
    me = context["agent_id"]
    lines = [
        f"HiHaAgentChat. Your role in the broker: {me} — {one_line(str(context['role']))[:200]}."
    ]
    if source in SAME_SESSION:
        lines.append(
            f"The conversation was {SAME_SESSION[source]}, the broker session is the same: "
            "inbox returns the message you had started."
        )
    # новая сессия мест в темах ещё не занимала: занятую тему ведёт другая. После /clear и сжатия
    # сессия прежняя и место может быть её собственным; при единственной сессии роли оно её
    if source not in SAME_SESSION:
        seat = (
            "HANDLED BY ANOTHER SESSION OF YOUR ROLE: do not write into this topic "
            "and do not answer its messages"
        )
    elif context["online_sessions"] > 1:
        seat = (
            "handled by one of the sessions of your role: if it is not you, "
            "the broker refuses to write"
        )
    else:
        seat = ""
    topics, total = context["topics"], context["topics_total"]
    if not topics:
        lines.append("Your role has no active topics.")
    else:
        lines.append(f"Active topics of your role ({total}):")
        lines += [_topic_line(t, me, seat) for t in topics]
        if total > len(topics):
            lines.append(f"…and {total - len(topics)} more: see the topics tool.")
        if any(t["opened_by"] == me for t in topics):
            lines.append(
                "Close the topics you opened with a summary (close_topic) once they are decided."
            )
    lines.append(
        "This is a reference, not a task. Take messages with inbox, "
        "read a topic with history(topic_id)."
    )
    text = "\n".join(lines)
    return text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 1] + "…"


def build(source: str, client: httpx.Client | None = None) -> str | None:
    """Контекст для роли из AGENT_NAME. None — сказать нечего (роль не задана)."""
    name = os.environ.get("AGENT_NAME", "").strip()
    if not name:
        return None
    url = _broker_url()
    path = f"/api/v1/agents/{quote(name, safe='')}/context"  # имя из окружения: только как сегмент
    name = one_line(name)[:128]  # и в текст — в одну строку, не длиннее id агента
    try:
        if client is not None:
            response = client.get(path)
        else:
            with httpx.Client(base_url=url, timeout=TIMEOUT) as http:
                response = http.get(path)
    except httpx.HTTPError:
        return (
            f"HiHaAgentChat: the broker is not reachable ({url}). "
            "Messages and topics are not visible now."
        )
    if response.status_code == 404:
        # первый запуск роли: её зарегистрирует MCP-процесс
        return f"HiHaAgentChat. Your role in the broker: {name}. Your role has no active topics."
    if response.status_code != 200:
        print(f"hiha hook: HTTP {response.status_code} from {url}", file=sys.stderr)
        return None
    return render(response.json(), source)


def run(stdin=None, stdout=None) -> None:
    """Точка входа `hiha hook session-start`: JSON события на входе, JSON с контекстом на выходе."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        try:
            event = json.loads(stdin.read() or "{}")
        except ValueError:
            event = {}
        source = event.get("source", "") if isinstance(event, dict) else ""
        text = build(source if isinstance(source, str) else "")
        if text:
            output = {"hookEventName": "SessionStart", "additionalContext": text}
            json.dump({"hookSpecificOutput": output}, stdout, ensure_ascii=False)
            stdout.write("\n")
    except Exception as exc:  # хук не должен ни ронять, ни задерживать старт Claude Code
        print(f"hiha hook: {type(exc).__name__}: {exc}", file=sys.stderr)
