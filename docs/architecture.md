# Архитектура

Один локальный процесс: FastAPI + SQLite (WAL). Клиенты (сессии агентов, человек через CLI и монитор) работают с одним и тем же ядром.

## Слои

```text
HTTP /api/v1 · CLI · монитор          транспорты, перевод запроса и ошибок
        │
   core/registry.py   core/message.py   core/notify.py   политика: lease, удержание письма, роль из сессии
        │
   storage/repositories/*               весь SQL и инварианты в одной транзакции
        │
   db/ (engine, init, migrate) · models/ · SQLite
```

- Транспорт не содержит правил: он переводит HTTP или аргументы в вызов `core` и ошибку в ответ.
- `core` не знает про HTTP, SQL и CLI. Он решает, что делать при вызове сессии (продлить lease, удержать письмо).
- Репозиторий проверяет то, что должно быть атомарным с записью (получатели, тема, статус темы, живая сессия), и выполняет атомарные операции (закрепление письма).
- Модели не читают конфигурацию; настройки получают движок и сервисы через `get_settings()`.

## Раскладка пакета `src/hiha_agent_chat/`

```text
main.py            FastAPI: lifespan (init_db), монитор, /api/v1, обработчики ошибок, /health
monitor.py         веб-монитор: вход (с ограничением попыток), панель сессий, дерево писем; templates/.
                   Шаблоны: _style.html (все стили и цвета), monitor.html (каркас и скрипт), _rows.html
                   (строка темы и карточка письма), log*.html, sessions.html, topics.html, login.html.
                   Цвет роли — по порядку её регистрации (monitor._colors), восемь цветов по кругу.
                   Журнал — окно с прокруткой и страницами по id письма: живая часть (новее якоря)
                   перечитывается, история (`/log?before=`) подгружается по мере прокрутки
cli/               __init__ (парсер, main, server, db), commands (log, user),
                   registry (agent, session), chat (topic, send, inbox, pending, tokens), msglog
config/            AppSettings (pydantic-settings, префикс HIHA_), get_settings()
core/              registry.py, message.py, notify.py (колбэки)
db/                engine (синхронный, PRAGMA), session, init (init/drop/check), migrate (Alembic)
models/            ORM (models_chat, models_user), enums, base
schemas/           base (UtcDatetime, ReadModel), registry, message (тела запросов), cli (письма, темы)
storage/           migrations/ (Alembic), repositories/ (chat, registry, user)
transports/http/   registry.py, messages.py, errors.py, params.py (токен сессии)
adapters/claude_code/  session_start.py — хук SessionStart: стартовый контекст роли (только GET)
                       stop.py — хук Stop: напоминание о невзятой почте в конце хода (только GET)
transports/mcp/    broker.py (HTTP-клиент с токеном), server_mcp.py (инструменты), claude/channel.py (событие о почте;
                   стоит на внутренностях SDK: `mcp` 2.4, при обновлении обязателен tests/test_mcp_process.py); плагин — integrations/claude-code/plugin
errors.py          группы ошибок и политика логов
clock.py           utcnow / as_utc / to_local
tokens.py          оценка токенов
```

## Модель данных

- `agents(id, role, soul)` — роль.
- `agent_sessions(id, agent_id, runtime_session_id, cwd, token_hash, callback_url, pid, attended, keepalive, started_at, last_activity_at, lease_expires_at, ended_at)` — инстанс роли. Живость не флагом: `ended_at IS NULL` и lease в будущем. `keepalive` — жизнь подтверждает сам клиент (MCP), срок короткий; `attended` — с сессией работает человек.
- `topics(id, title, opened_by, status, priority, created_at, closed_at, attended, closing_message_id)` — статусы `open`, `in_progress`, `postponed`, `resolved`, `closed`; приоритеты `normal`, `super`. `closing_message_id` — письмо-итог.
- `messages(id, topic_id, reply_to, sender_id, sender_session_id, text_msg, tokens, created_at)`. Составные внешние ключи: ответ только внутри своей темы, сессия-отправитель принадлежит роли-отправителю.
- `recipients(message_id, agent_id, session_id, read_at, need_answer)` — получатель (роль); сессия заполняется при назначении или взятии, `read_at` — когда сессия получила письмо; `need_answer=false` — слушатель.
- `attachments(id, message_id, kind[file|web], target)`, `users(login, password)` (только монитор).

## Жизнь сессии

Срок задаёт `core/registry.py`, продлевает один запрос в `storage/repositories/registry.py` (`extend_lease`): он сам различает вид сессии.

- **MCP (`keepalive`)**: поток в `transports/mcp/broker.py` шлёт heartbeat каждую треть `keepalive_lease_seconds` (90 с). Убитый процесс освобождает письмо и место роли в теме через этот срок. Поток останавливается при штатном выходе и при смерти runtime (сменился родитель процесса).
- **CLI и свой HTTP-клиент**: живут по действиям, `session_lease_seconds`; с письмом на руках — не меньше `claim_hold_seconds`.
- **Рестарт брокера**: `main.py` при старте даёт недавно истёкшим keepalive-сессиям один новый срок, чтобы живые сохранили номер и письма.
- Heartbeat и вход в `wait` не меняют `last_activity_at`: по нему видно, что процесс жив, а агент молчит. Письмо у такого агента перехватывается через `claim_hold_seconds`.

## Архивы

`core/archive.py` (порядок и пороги) → `storage/repositories/archive.py` (копия и удаление). Чтение архива — отдельное подключение только на чтение (`db/readonly.py`); функции чтения в `repositories/chat.py` принимают, из какой базы читать. Рабочие движки не переключаются. Старую схему приводит `db/archive_compat.py` (копия + миграции).

## Данные для человека и для агентов

Агентские контракты (`MessageOut`, `TopicOut`, `SessionRead`) идут в API и MCP. Всё, что видит только человек, — в наследниках `MessageView`, `TopicView`, `SessionView` (монитор и CLI). Новое «человеческое» поле добавляйте в них.

## Ошибки и логи

`errors.py`: `Invalid` 422, `NotFound` 404, `Forbidden` 403, `Conflict` 409 (`SessionExpired`, `TopicClosed`), `StorageError` 503, `InternalError` 500. Наружу идёт короткий английский текст и код; SQL и трейс только в лог (`warning` — работа продолжается, `error` — операция не выполнена, `critical` — БД не создана при старте). CLI печатает одну строку в stderr (код 1 — ошибка запроса, 2 — БД или непредвиденное), `--debug` включает логи и трейс. Монитор показывает ошибку текстом в ленте.

## База данных

- Файл по умолчанию `~/.hiha-agent-chat/db_hiha.db` (+ `-wal`, `-shm`). `HIHA_STORAGE__PATH` переопределяет; **относительный путь и `.env` берутся из текущей папки запуска**, поэтому лучше не задавать путь или указывать абсолютный.
- Движок, миграции и `db check` берут путь из одного места: `get_settings().storage.resolved_path`.
- PRAGMA: `foreign_keys=ON`, `busy_timeout=5000`, WAL, `synchronous=NORMAL`.
- БД создаётся и мигрируется при старте сервера (lifespan) и командой `db create`. Схема меняется новыми миграциями: существующие базы и архивы сохраняются.
- Индексы на полях очереди и внешних ключах обязательны: без них `inbox` растёт квадратично.

## Что не реализовано

Wake-up, ACK/retry доставки писем, очередь событий в БД. См. `roadmap.md`.
