"""Хук Claude Code Stop: агент закончил ход, а роль ждёт почта — попросить взять её.

Зачем: событие канала, пришедшее посреди работы, Claude Code вкладывает в текущий ход, и агент
обычно доделывает только то, о чём его просили. Канал о той же очереди повторно не сообщает,
поэтому письмо лежало бы до следующего. Конец хода — момент, когда агент свободен.

Только читает (один GET, тот же контекст роли, что у хука SessionStart). Просит один раз за
цепочку: если агент после просьбы всё равно остановился, второй раз не настаивает. Сессию, где
работает человек (HIHA_ATTENDED), и запуск без окна (`claude -p`, SDK) не трогает. При любой ошибке молчит.
"""

import json
import os
import sys
from urllib.parse import quote

import httpx

from hiha_agent_chat.adapters.claude_code.session_start import TIMEOUT, _broker_url

TOPICS_SHOWN = 5


def waiting_topics(context: dict) -> list[dict]:
    """Темы с невзятыми письмами, которые эта сессия может взять: [{id, waiting}].

    Контекст общий на роль. Если у роли несколько сессий, тему с занятым местом ведёт одна из
    них, и хук не знает, эта ли: такие темы пропускаем, о них сообщит канал. Письма «к сведению»
    мест не занимают и считаются всегда, в том числе из закрытых тем.
    """
    several = context["online_sessions"] > 1
    counts = {
        t["id"]: t["waiting"]
        for t in context["topics"]
        if t["waiting"] and not (several and t["seat_taken"])
    }
    for item in context.get("fyi", []):
        counts[item["topic_id"]] = counts.get(item["topic_id"], 0) + item["count"]
    return [{"id": topic, "waiting": count} for topic, count in counts.items()]


def reason(topics: list[dict]) -> str:
    letters = sum(t["waiting"] for t in topics)
    shown = ", ".join(f"#{t['id']}" for t in topics[:TOPICS_SHOWN])
    if len(topics) > TOPICS_SHOWN:
        shown += f" and {len(topics) - TOPICS_SHOWN} more"
    return (
        f"HiHaAgentChat: {letters} message{'' if letters == 1 else 's'} for your role "
        f"{'is' if letters == 1 else 'are'} waiting in topic{'' if len(topics) == 1 else 's'} "
        f"{shown}. Your task is finished, so take the mail now: call inbox and handle it."
    )


def check(event: dict, client: httpx.Client | None = None) -> str | None:
    """Текст просьбы или None, если останавливаться можно."""
    if event.get("stop_hook_active"):  # уже просили в этой цепочке: не зацикливаемся
        return None
    name = os.environ.get("AGENT_NAME", "").strip()
    attended = os.environ.get("HIHA_ATTENDED", "").strip().lower() in ("1", "true", "yes", "on")
    # `claude -p` и SDK отдают наружу только последнее сообщение: после просьбы хука им стал бы
    # отчёт о письме, а не результат задачи (проверено; просьба «повтори результат» не помогла)
    scripted = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")
    if not name or attended or scripted:
        return None
    path = f"/api/v1/agents/{quote(name, safe='')}/context"
    if client is not None:
        response = client.get(path)
    else:
        with httpx.Client(base_url=_broker_url(), timeout=TIMEOUT) as http:
            response = http.get(path)
    if response.status_code != 200:
        return None
    topics = waiting_topics(response.json())
    return reason(topics) if topics else None


def run(stdin=None, stdout=None) -> None:
    """Точка входа `hiha hook stop`: пустой вывод — остановиться можно."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        try:
            event = json.loads(stdin.read() or "{}")
        except ValueError:
            event = {}
        text = check(event if isinstance(event, dict) else {})
        if text:
            json.dump({"decision": "block", "reason": text}, stdout, ensure_ascii=False)
            stdout.write("\n")
    except Exception as exc:  # брокер недоступен и прочее: агенту не мешаем
        print(f"hiha hook: {type(exc).__name__}: {exc}", file=sys.stderr)
