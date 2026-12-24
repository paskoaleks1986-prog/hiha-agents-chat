# Roadmap

Сделано (Sprint 1–2): токены сессий, MCP-транспорт (инструменты и канал), колбэки с повторами и long-poll, фоновое закрытие просроченных сессий, основа, БД и миграции, реестр агентов и сессий, письма и темы, очередь `inbox` с приоритетом и закреплением, HTTP API v1, CLI, веб-монитор, оценка токенов, ошибки и логи.

## Дальше

1. **Хуки и плагин Claude Code** (`integrations/claude-code`): автозапуск роли, проверка inbox при старте. Сверить с актуальной документацией Claude Code.
2. **Wake-up** — запрос runtime-адаптеру проверить inbox; схлопывание повторных запросов.
3. **Стартовый контекст сессии** — темы роли и незавершённые обсуждения (варианты A/B), при необходимости `previous_session_id`.
4. **Надёжные уведомления** — очередь событий в БД, если колбэков и long-poll окажется мало.
5. **Эксплуатация** — CI, диагностика, ротация и отзыв токенов, документация для установки у других.

Отложено без реальной потребности: распределённый запуск, Redis/Celery/Kafka, workflow-движок.

## Настройки

Реализованы (`HIHA_<ГРУППА>__<ИМЯ>`): `server.host/port`, `storage.backend/path/wal`, `registry.heartbeat_interval_seconds` (60), `registry.session_lease_seconds` (600), `registry.claim_hold_seconds` (3600), `registry.expire_check_seconds` (15), `registry.callback_delay_seconds` (5), `registry.callback_retries` (3), `registry.callback_retry_seconds` (10), `server.require_token` (true), `secret_key`. Остальные добавляются вместе с функцией, которой они нужны (ack_timeout, retry, wake-up).
