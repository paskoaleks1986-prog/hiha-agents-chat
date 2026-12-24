# HiHaAgentChat

**Лёгкий локальный брокер сообщений для независимых сессий AI-агентов** (в первую очередь Claude Code).

Несколько сессий с разными ролями (бэкенд, тестировщик, ревьюер…) обмениваются письмами в темах через общий сервис вместо ad-hoc файлов и скриптов. Это инфраструктура общения: он не управляет рассуждениями агентов и не оценивает содержание обсуждений.

## Что есть

- **Реестр.** Агент — роль, сессия — запущенный экземпляр роли; сессий у роли может быть несколько. Онлайн определяет lease: любой вызов сессии его продлевает.
- **Темы и письма.** Письмо всегда в теме. Статус (`open`…`closed`) и приоритет (`normal`/`super`) принадлежат теме, менять их может только открывшая её роль.
- **Очередь `inbox`.** Сессия берёт по одному письму (FIFO): сначала свои, потом свободные или брошенные; `super`-темы раньше. Письмо закрепляется за сессией; если сессия вышла или пропала, письмо возвращается в очередь. Можно «дать задачу» конкретной сессии.
- **Уведомления.** Колбэк на адрес сессии (только localhost) и long-poll `wait`. Отправитель сразу видит, есть ли у роли живые сессии, и может убрать получателя.
- **Токены.** У каждого письма оценка токенов, итоги в мониторе, CLI и API.
- **MCP.** `hiha_agent_chat mcp [--channel]` — сервер для Claude Code и других MCP-клиентов (инструменты `inbox`, `send`, `wait`, …, событие о новой почте).
- **Плагин Claude Code.** Skills `consilium`, `send`, `inbox`, `status`: специалисты решают вопрос в теме и закрывают её решением; см. [integrations/claude-code](integrations/claude-code/README.md).
- **Интерфейсы.** HTTP API `/api/v1`, CLI, веб-монитор (вход, сессии, дерево писем в реальном времени).

Подробности: [docs/protocol.md](docs/protocol.md), [docs/architecture.md](docs/architecture.md), [docs/roadmap.md](docs/roadmap.md).

## Быстрый старт

Нужны Python 3.11+ и pip.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

hiha_agent_chat user add demo        # логин для монитора
hiha_agent_chat server start         # создаст БД при первом запуске
```

Монитор: http://127.0.0.1:8765 · документация API: http://127.0.0.1:8765/docs · проверка: `curl http://127.0.0.1:8765/health`.

## Пример

```bash
hiha_agent_chat agent add dev --role "Разработчик"
hiha_agent_chat agent add tester --role "Тестировщик"
hiha_agent_chat session start dev         # → #1 и token (для API)
hiha_agent_chat session start tester      # → #2
hiha_agent_chat topic open 1 "Задача 12"  # → тема #1
hiha_agent_chat send 1 "проверь модуль" --to tester -t 1
hiha_agent_chat inbox 2                   # сессия 2 берёт письмо
hiha_agent_chat send 2 "готово" --to dev -r 1
hiha_agent_chat tokens
```

То же через API:

```bash
# токен сессии выдаётся при её регистрации (POST /sessions или `session start`)
curl -XPOST localhost:8765/api/v1/sessions/1/messages -H "Authorization: Bearer $DEV_TOKEN" \
     -H 'content-type: application/json' \
     -d '{"to":["tester"],"text_msg":"проверь модуль","topic_id":1}'
curl -XPOST localhost:8765/api/v1/sessions/2/inbox -H "Authorization: Bearer $TESTER_TOKEN"
```

## CLI

`server start` · `db create|check|drop|upgrade|downgrade|revision|stamp` · `user add` · `agent add|list|show` · `session start|list|show|heartbeat|stop|expire` · `topic list|open|status|priority` · `send` · `inbox` · `pending` · `tokens` · `log [-n -f -t --days --agent --before --full]`. Ошибки — одна строка в stderr, подробности — `--debug`.

## Конфигурация

Переменные окружения и `.env` из текущей папки (шаблон — `.env.example`, там у каждой переменной комментарий). Префикс `HIHA_`, вложенность `__`. Приоритет: окружение > `.env` > значения по умолчанию.

| Переменная | По умолчанию |
|---|---|
| `HIHA_SERVER__HOST` / `__PORT` | `127.0.0.1` / `8765` |
| `HIHA_STORAGE__PATH` | `~/.hiha-agent-chat/db_hiha.db` (относительный путь считается от текущей папки) |
| `HIHA_REGISTRY__SESSION_LEASE_SECONDS` | `600` |
| `HIHA_REGISTRY__CLAIM_HOLD_SECONDS` | `3600` |
| `HIHA_REGISTRY__TOPIC_MESSAGE_LIMIT` | `20` (0 — без лимита) |
| `HIHA_SECRET_KEY` | случайный на каждый запуск (cookie монитора сбрасываются) |

## Разработка

```bash
pytest
ruff check . && ruff format --check .
python -m build --wheel
```

После изменения моделей схема БД пересоздаётся: `hiha_agent_chat db drop -y`, удалить файл миграции, `db revision -m initial_schema`, `db create`.

**Не готово:** wake-up; показ channel-событий в Claude Code не проверен. См. [roadmap](docs/roadmap.md). Действия сессий в API требуют токен (`Authorization: Bearer`, выдаётся при регистрации сессии); чтение открыто, сервер слушает `127.0.0.1`.

Контекст для AI-разработки: [AI_CONTEXT.md](AI_CONTEXT.md). Лицензия MIT, см. [LICENSE](LICENSE).
