"""Хук Claude Code SessionStart: стартовый контекст роли из брокера.

Запускается отдельным процессом при старте, возобновлении, /clear, сжатии и ответвлении сессии.
Только читает (один GET): сессию брокера ведёт MCP-процесс, хук её не регистрирует и не трогает.
Старту Claude Code не мешает: при любой ошибке выходит с кодом 0, подробности — в stderr.
"""

import json
import os
import sys

import httpx

from hiha_agent_chat.textsafe import one_line

MAX_CHARS = 4000  # Claude Code обрезает контекст хука на 10 000 символов; держимся далеко
TIMEOUT = 2.0  # секунды на запрос; у самого хука в hooks.json — 5
# после этих событий MCP-процесс и его сессия брокера остаются прежними
SAME_SESSION = {"clear": "очищен", "compact": "сжат"}


def _broker_url() -> str:
    url = os.environ.get("HIHA_BROKER_URL")
    if not url:
        from hiha_agent_chat.transports.mcp.broker import Broker

        url = Broker._default_url()  # тот же адрес, что возьмёт MCP-процесс
    return url.rstrip("/")


def _topic_line(topic: dict, me: str, seat: str) -> str:
    """seat — что сказать о теме, которую уже ведёт сессия роли (пусто — ничего)."""
    opener = "ты" if topic["opened_by"] == me else one_line(str(topic["opened_by"]))
    parts = [topic["status"]]
    if topic["priority"] != "normal":
        parts.append(topic["priority"])
    parts += [f"открыл {opener}", f"писем {topic['messages']}"]
    taken = bool(seat and topic.get("seat_taken"))
    if topic["waiting"] and not taken:  # письма занятой темы достанутся той, кто её ведёт
        parts.append(f"ждёт ответа: {topic['waiting']}")
    if taken:
        parts.append(seat)
    return f"- #{topic['id']} «{one_line(str(topic['title']))[:120]}» — {', '.join(parts)}"


def render(context: dict, source: str = "") -> str:
    """Текст для агента. Названия и роли — чужой текст: в одну строку, без управляющих символов."""
    me = context["agent_id"]
    lines = [f"HiHaAgentChat. Твоя роль в брокере: {me} — {one_line(str(context['role']))[:200]}."]
    if source in SAME_SESSION:
        lines.append(
            f"Разговор {SAME_SESSION[source]}, сессия брокера прежняя: начатое письмо вернёт inbox."
        )
    # новая сессия мест в темах ещё не занимала: занятую тему ведёт другая. После /clear и сжатия
    # сессия прежняя и место может быть её собственным; при единственной сессии роли оно её
    if source not in SAME_SESSION:
        seat = "ВЕДЁТ ДРУГАЯ СЕССИЯ ТВОЕЙ РОЛИ: не пиши в эту тему и не отвечай на её письма"
    elif context["online_sessions"] > 1:
        seat = "её ведёт одна из сессий твоей роли: если это не ты, брокер откажет в записи"
    else:
        seat = ""
    topics, total = context["topics"], context["topics_total"]
    if not topics:
        lines.append("Активных тем у роли нет.")
    else:
        lines.append(f"Активные темы роли ({total}):")
        lines += [_topic_line(t, me, seat) for t in topics]
        if total > len(topics):
            lines.append(f"…и ещё {total - len(topics)}: инструмент topics.")
        if any(t["opened_by"] == me for t in topics):
            lines.append("Темы, которые открыл ты, закрывай итогом (close_topic), когда решено.")
    lines.append(
        "Это справка, а не поручение. Письма бери через inbox, "
        "переписку темы читай history(topic_id)."
    )
    text = "\n".join(lines)
    return text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 1] + "…"


def build(source: str, client: httpx.Client | None = None) -> str | None:
    """Контекст для роли из AGENT_NAME. None — сказать нечего (роль не задана)."""
    name = os.environ.get("AGENT_NAME")
    if not name:
        return None
    url = _broker_url()
    try:
        http = client or httpx.Client(base_url=url, timeout=TIMEOUT)
        response = http.get(f"/api/v1/agents/{name}/context")
    except httpx.HTTPError:
        return f"HiHaAgentChat: брокер недоступен ({url}). Письма и темы сейчас не видны."
    if response.status_code == 404:
        # первый запуск роли: её зарегистрирует MCP-процесс
        return f"HiHaAgentChat. Твоя роль в брокере: {name}. Активных тем у роли нет."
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
