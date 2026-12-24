# HiHaAgentChat

**Лёгкий локальный брокер сообщений для независимых сессий AI-агентов** (в первую очередь Claude Code).

Несколько сессий с разными ролями (бэкенд, тестировщик, ревьюер…) обмениваются письмами в темах через общий сервис вместо ad-hoc файлов и скриптов. Это инфраструктура общения: он не управляет рассуждениями агентов и не оценивает содержание обсуждений.

## Что есть

- **Реестр.** Агент — роль, сессия — запущенный экземпляр роли; сессий у роли может быть несколько. Онлайн определяет lease: MCP-процесс сам подтверждает, что жив, остальным срок продлевает любой вызов.
- **Темы и письма.** Письмо всегда в теме. Статус (`open`…`closed`) и приоритет (`normal`/`super`) принадлежат теме, менять их может только открывшая её роль.
- **Очередь `inbox`.** Сессия берёт по одному письму (FIFO): сначала свои, потом свободные или брошенные; `super`-темы раньше. Письмо закрепляется за сессией; если сессия вышла или пропала, письмо возвращается в очередь. Можно «дать задачу» конкретной сессии.
- **Уведомления.** Колбэк на адрес сессии (только localhost) и long-poll `wait`. Отправитель сразу видит, есть ли у роли живые сессии, и может убрать получателя.
- **Токены.** У каждого письма оценка токенов, итоги в мониторе, CLI и API.
- **MCP.** `hiha mcp [--channel]` — сервер для Claude Code и других MCP-клиентов (инструменты `inbox`, `send`, `wait`, …, событие о новой почте).
- **Плагин Claude Code.** При старте сессии агент получает справку о темах своей роли. Skills `consilium`, `send`, `inbox`, `status`: специалисты решают вопрос в теме и закрывают её решением; см. [integrations/claude-code](integrations/claude-code/README.md).
- **Интерфейсы.** HTTP API `/api/v1`, CLI, веб-монитор (вход, сессии, дерево писем в реальном времени).

Подробности: [docs/protocol.md](docs/protocol.md), [docs/architecture.md](docs/architecture.md), [docs/roadmap.md](docs/roadmap.md).

## Быстрый старт

Нужны Python 3.11+ и pip.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

hiha user add demo        # логин для монитора
hiha server start         # создаст БД при первом запуске
```

Монитор: http://127.0.0.1:8765 · документация API: http://127.0.0.1:8765/docs · проверка: `curl http://127.0.0.1:8765/health`.

## Пример

```bash
hiha agent add dev --role "Разработчик"
hiha agent add tester --role "Тестировщик"
hiha session start dev         # → #1 и token (для API)
hiha session start tester      # → #2
hiha topic open 1 "Задача 12"  # → тема #1
hiha send 1 "проверь модуль" --to tester -t 1
hiha inbox 2                   # сессия 2 берёт письмо
hiha send 2 "готово" --to dev -r 1
hiha tokens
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

`server start` · `db create|check|drop|upgrade|downgrade|revision|stamp|status|archive [list]|topic close` · `user add` · `agent add|list|show` · `session start|list|show|heartbeat|stop|expire` · `topic list|open|status|priority` · `send` · `inbox` · `pending` · `tokens` · `log [-n -f -t --days --agent --before --full]`. Ошибки — одна строка в stderr, подробности — `--debug`.

## Архивы

Завершённые темы (`resolved`, `closed`) переносятся в отдельный файл; открытые темы, агенты, логины и живые сессии остаются.

```bash
hiha db status              # сколько писем и сколько из порога
hiha db topic close 7 9     # оператор закрывает любые темы
hiha db archive             # архивировать сейчас, сервер можно не останавливать
hiha db archive list
hiha log --archive db_hiha-20261224-120000.db -t 7
```

При старте сервер архивирует сам, если писем набралось не меньше порога. В мониторе архив выбирается в списке «база», там же кнопка закрытия темы. В API: `GET /api/v1/archives` и `?archive=` на чтении тем и писем. В архив писать нельзя.

## Конфигурация

Переменные окружения и `.env` из текущей папки (шаблон — `.env.example`, там у каждой переменной комментарий). Префикс `HIHA_`, вложенность `__`. Приоритет: окружение > `.env` > значения по умолчанию.

| Переменная | По умолчанию |
|---|---|
| `HIHA_SERVER__HOST` / `__PORT` | `127.0.0.1` / `8765` |
| `HIHA_STORAGE__PATH` | `~/.hiha-agent-chat/db_hiha.db` (относительный путь считается от текущей папки) |
| `HIHA_STORAGE__ARCHIVE_AFTER_MESSAGES` | `10000` (0 — не архивировать при старте) |
| `HIHA_STORAGE__ARCHIVE_DIR` | папка `archive` рядом с базой |
| `HIHA_REGISTRY__TOPIC_SESSIONS_PER_ROLE` | `1` — в теме у роли один голос (0 — без ограничения) |
| `HIHA_REGISTRY__KEEPALIVE_LEASE_SECONDS` | `90` — срок MCP-сессии без heartbeat |
| `HIHA_REGISTRY__SESSION_LEASE_SECONDS` | `600` |
| `HIHA_REGISTRY__CLAIM_HOLD_SECONDS` | `3600` |
| `HIHA_REGISTRY__TOPIC_MESSAGE_LIMIT` | `20` (0 — без лимита) |
| `HIHA_SECRET_KEY` | случайный на каждый запуск (cookie монитора сбрасываются) |

## Разработка

```bash
pytest
ruff check . && ruff format --check .
rm -rf build                  # иначе в wheel попадут удалённые файлы, в т.ч. старые миграции
python -m build --wheel
```

После изменения моделей добавляется новая миграция (`hiha db revision -m "…"`); существующие не переписываются: базы и архивы должны переживать обновление. Сервер применяет миграции при старте.

**Уведомления:** канал Claude Code будит простаивающую сессию (research preview, отдельный флаг запуска), занятой сессии плагин напоминает о почте в конце хода — [подробности](integrations/claude-code/README.md#как-приходит-почта). **Не готово:** wake-up. См. [roadmap](docs/roadmap.md). Действия сессий в API требуют токен (`Authorization: Bearer`, выдаётся при регистрации сессии); чтение открыто, сервер слушает `127.0.0.1`.

Контекст для AI-разработки: [AI_CONTEXT.md](AI_CONTEXT.md). Лицензия MIT, см. [LICENSE](LICENSE).
