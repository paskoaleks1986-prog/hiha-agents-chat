# Roadmap

Сделано (Sprint 1–4): стартовый контекст роли (`GET /agents/{id}/context`) и хук Claude Code `SessionStart`, keepalive MCP-сессий (убитая освобождает письмо за 90 с), закрытие темы итогом, слушатели, одна сессия роли в теме, лимит писем в теме, пометка USER, архивы завершённых тем, индексы очереди, плагин Claude Code со skills (в том числе консилиум), одна сессия на MCP-процесс, токены сессий, MCP-транспорт (инструменты и канал), колбэки с повторами и long-poll, основа, БД и миграции, реестр агентов и сессий, письма и темы, очередь `inbox` с приоритетом и закреплением, HTTP API v1, CLI, веб-монитор, оценка токенов, ошибки и логи.

## Дальше

1. **Ежедневное использование** плагина с каналом. Канал проверен на настоящих сессиях (Sprint 5); итоги и ограничения — в `ClaudeReport13.md`.
2. **Wake-up** — запрос runtime-адаптеру проверить inbox; схлопывание повторных запросов. По итогам Sprint 5 пока не нужен: простаивающую сессию будит канал, занятой о почте напоминает хук `Stop`.
3. **Контекст сессии, а не роли** — связать хук с сессией брокера по процессу Claude Code (нужна миграция). Только если роли с несколькими сессиями начнут путаться в темах.
4. **Надёжные уведомления** — очередь событий в БД, если колбэков и long-poll окажется мало.
5. **Эксплуатация** — CI, диагностика, ротация и отзыв токенов, документация для установки у других.

Отложено без реальной потребности: распределённый запуск, Redis/Celery/Kafka, workflow-движок.

## Настройки

Реализованы (`HIHA_<ГРУППА>__<ИМЯ>`): `server.host/port`, `storage.backend/path/wal`, `storage.archive_dir`, `storage.archive_after_messages` (10000), `registry.session_lease_seconds` (600), `registry.keepalive_lease_seconds` (90), `registry.topic_sessions_per_role` (1), `registry.claim_hold_seconds` (3600), `registry.topic_message_limit` (20), `registry.callback_delay_seconds` (5), `registry.callback_retries` (3), `registry.callback_retry_seconds` (10), `server.require_token` (true), `secret_key`. Остальные добавляются вместе с функцией, которой они нужны (ack_timeout, retry, wake-up).
