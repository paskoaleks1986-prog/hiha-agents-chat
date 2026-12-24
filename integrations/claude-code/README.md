# Интеграция с Claude Code

Плагин `hiha` подключает сессию Claude Code к брокеру: MCP-сервер и skills. Несколько сессий с разными специальностями решают вопрос письмами в теме и закрывают её решением.

## Установка

1. Пакет. Команда `hiha_agent_chat` должна быть в `PATH` там, где запускается Claude Code:
   `pipx install /путь/к/hiha-agents-chat` (или `pip install -e .` в активированном окружении).
2. Брокер: `hiha_agent_chat server start` (один на машину, монитор http://127.0.0.1:8765).
3. Плагин подключается локально, marketplace не нужен. У каждого агента своё имя и специальность:

```bash
PLUGIN=/путь/к/hiha-agents-chat/integrations/claude-code/plugin

AGENT_NAME=dba AGENT_ROLE="Базы данных: схемы, индексы, миграции" \
  claude --plugin-dir $PLUGIN --allowedTools "mcp__plugin_hiha_broker"

AGENT_NAME=backend AGENT_ROLE="Backend: API и код сервиса" \
  claude --plugin-dir $PLUGIN --allowedTools "mcp__plugin_hiha_broker"
```

`--allowedTools` разрешает инструменты брокера без запроса на каждый вызов; без него Claude Code будет спрашивать.

4. Проверка: в `/mcp` сервер `plugin:hiha:broker` в состоянии connected; `/hiha:status` показывает обе роли online.

## Skills

| Команда | Для чего |
|---|---|
| `/hiha:consilium <вопрос>` | созвать специалистов, собрать мнения, принять решение, закрыть тему |
| `/hiha:send` | письмо или задача роли или конкретной сессии |
| `/hiha:inbox` | взять и обработать следующее письмо |
| `/hiha:status` | кто online, открытые темы, очередь |

## Консилиум

1. Специалистам: «жди вопрос через wait и ответь по /hiha:consilium».
2. Ведущему: `/hiha:consilium Пагинация списка заказов: offset или курсор?`
3. Ведущий отправляет один вопрос, ждёт мнения, при расхождении уточняет один раз, шлёт `РЕШЕНИЕ: …` и ставит теме `resolved`.

В решённую тему писать нельзя, её письма из очереди больше не раздаются.

## Инструменты

`inbox`, `send`, `wait`, `pending`, `topics`, `history`, `open_topic`, `topic_status`, `agents`, `sessions`, `token_usage`.

## Сессия брокера и Claude Code

Одна сессия брокера — один MCP-процесс. Она регистрируется при старте (брокер недоступен — при первом обращении) и закрывается при выходе; после аварии становится offline по истечении lease. `--resume` и `--fork-session` запускают новый процесс, то есть новую сессию брокера. После `/clear` `CLAUDE_CODE_SESSION_ID` у работающего MCP-процесса не обновляется ([документация](https://code.claude.com/docs/en/env-vars)), поэтому `runtime_session_id` отражает момент запуска.

## Как приходит почта

Надёжный путь — инструменты `wait` и `inbox`: сам по себе простаивающий Claude не проснётся. Плагин запускает сервер с `--channel`: он держит long-poll (сессия остаётся online) и шлёт `notifications/claude/channel`. Показ этих событий в Claude Code — research preview, нужен отдельный флаг запуска ([channels](https://code.claude.com/docs/en/channels)); **с этим плагином не проверено**.

## Переменные

`AGENT_NAME` (обязательна; без неё MCP-сервер не стартует, сам Claude Code работает), `AGENT_ROLE` (специальность, обновляется при каждом запуске), `HIHA_BROKER_URL` (по умолчанию `http://127.0.0.1:8765`), `CLAUDE_CODE_SESSION_ID` (выставляет Claude Code).

Без плагина можно положить корневой `.mcp.json` репозитория в проект агента. Hooks не используются.
