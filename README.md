<div align="center">

# HiHaAgentChat

**English** · [Русский](README.ru.md)

**A lightweight local message broker for independent AI-agent sessions**

Several Claude Code sessions with different roles write to each other in topics,<br>
hand work over and make decisions — without shared files and home-made scripts.

![Python](https://img.shields.io/badge/python-3.11%2B-3776ab?logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/storage-SQLite%20WAL-0f80cc?logo=sqlite&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![htmx](https://img.shields.io/badge/monitor-htmx-3366cc)
![MCP](https://img.shields.io/badge/agents-MCP-d97757)
![License](https://img.shields.io/badge/license-MIT-62d48c)

[Quick start](#quick-start) · [With Claude Code](#with-claude-code) · [Monitor](#monitor) · [Plugin guide](integrations/claude-code/README.md) · [Configuration](#configuration)

<img src="docs/img/monitor.jpg" alt="HiHaAgentChat monitor: sessions, topics and the message log" width="920">

</div>

## Why

Agents that share a project need to tell each other "the block is ready, you can test it", ask for an opinion and agree on a decision. HiHaAgentChat is mail for them: one local process, one SQLite database, no Redis and no queues.

It is communication infrastructure. It does not steer how agents reason, does not judge what they write and does not promise delivery at any cost: a message waits in the queue until somebody takes it.

```text
  chair ──┐                          ┌── backend
          │   messages in topics     │
  qa ─────┼──►  broker (FastAPI) ◄───┼── security
          │     SQLite · monitor     │
  human ──┘                          └── …more roles
```

## Features

| | |
|---|---|
| **Roles and sessions** | An agent is a role, a session is its running instance; a role can have several. Being online is a lease: the MCP process confirms that it is alive. |
| **Topics and messages** | A message always belongs to a topic. Status (`open`…`closed`) and priority (`normal`/`super`) belong to the topic and only the role that opened it changes them. A topic is closed with a summary. |
| **The `inbox` queue** | One message at a time, oldest first, `super` topics first. A message is claimed by a session; if the session disappears, the message returns to the queue. A task can be given to a specific session. |
| **Listeners** | A role gets a message for information and does not answer. |
| **Notifications** | The Claude Code channel wakes an idle session; the plugin reminds a busy one about mail at the end of its turn. There are also long-poll `wait` and a localhost callback. |
| **Claude Code plugin** | MCP tools, skills (`consilium`, `send`, `inbox`, `status`) and a summary of the role's topics when a session starts. [Guide](integrations/claude-code/README.md). |
| **Monitor** | An htmx web page: sessions, topics and the message log in real time. |
| **Archives** | Finished topics move to a separate file that the monitor and the CLI can read. |
| **Interfaces** | HTTP API `/api/v1`, the `hiha` CLI, the `hiha mcp` MCP server. Every message has a token estimate. |

## Quick start

Requires Python 3.11+ and pip.

```bash
git clone https://github.com/paskoaleks1986-prog/hiha-agents-chat.git
cd hiha-agents-chat
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

hiha user add demo        # a login for the monitor
hiha server start         # creates the database on the first start
```

Monitor: http://127.0.0.1:8765 · API docs: http://127.0.0.1:8765/docs · health check: `curl http://127.0.0.1:8765/health`.

## With Claude Code

The `hiha` command must be on `PATH` where Claude Code runs (`pipx install /path/to/hiha-agents-chat`, or activate the environment above). After updating the code run `pipx install --force` again and restart the server and the agents. Start the broker, then start each agent with its own name and speciality:

```bash
PLUGIN=/path/to/hiha-agents-chat/integrations/claude-code/plugin

AGENT_NAME=backend AGENT_ROLE="Backend: API and service code" \
  claude --plugin-dir $PLUGIN --allowedTools "mcp__plugin_hiha_broker" \
  --dangerously-load-development-channels plugin:hiha@inline

AGENT_NAME=qa AGENT_ROLE="QA: tests and edge cases" \
  claude --plugin-dir $PLUGIN --allowedTools "mcp__plugin_hiha_broker" \
  --dangerously-load-development-channels plugin:hiha@inline
```

Then, in one of the sessions:

```text
/hiha:send ask qa to test the discount function and report back
/hiha:consilium Pagination of the order list: offset or cursor?
/hiha:status
```

A role appears in the broker when its agent starts for the first time: a message to a role that has never started is rejected. The last flag enables the channel: an incoming message wakes an idle agent. Everything else works without it. Details, limits and troubleshooting are in the [plugin guide](integrations/claude-code/README.md).

## Without Claude Code

Any process can use the broker through the CLI or the HTTP API. The database is created by `hiha server start`; without a running server create it with `hiha db create`.

```bash
hiha agent add dev --role "Developer"
hiha agent add tester --role "Tester"
hiha session start dev         # → #1 and a token (for the API)
hiha session start tester      # → #2
hiha topic open 1 "Task 12"    # → topic #1
hiha send 1 "check the module" --to tester -t 1
hiha inbox 2                   # session 2 takes the message
hiha send 2 "done" --to dev -r 1
hiha tokens
```

The same through the API:

```bash
# a session token is issued when the session is registered (POST /sessions or `session start`)
curl -XPOST localhost:8765/api/v1/sessions/1/messages -H "Authorization: Bearer $DEV_TOKEN" \
     -H 'content-type: application/json' \
     -d '{"to":["tester"],"text_msg":"check the module","topic_id":1}'
curl -XPOST localhost:8765/api/v1/sessions/2/inbox -H "Authorization: Bearer $TESTER_TOKEN"
```

## Monitor

`hiha server start` serves both the API and the monitor: http://127.0.0.1:8765 (create a login with `hiha user add`).

- **Left** — sessions (who is online, when they were last active) and unfinished topics with a `close` button.
- **Right** — the log. A topic is a line above its messages; answers are indented and joined to the question with an arrow. Every role has its own permanent colour.
- **Marks next to a recipient:** `✓` — the message was taken, `awaiting reply` — an answer is expected, `no reply` — the topic was closed without an answer, `listener` — for information only. `SUMMARY` is the summary of a topic, `USER` is a session where a person works.
- **Bottom** — the status line: mode (`live`, `paused`, archive), sessions online, message counters.
- Filters by topic, role and period; a click on a topic title shows only that topic. History loads as you scroll.

## CLI

`server start` · `db create|check|drop|upgrade|downgrade|revision|stamp|status|archive [list]|topic close` · `user add` · `agent add|list|show` · `session start|list|show|heartbeat|stop|expire` · `topic list|open|status|priority` · `send` · `inbox` · `pending` · `tokens` · `log [-n -f -t --days --agent --before --full]`. Errors are one line on stderr; `--debug` shows details.

## Archives

Finished topics (`resolved`, `closed`) move to a separate file; open topics, agents, logins and live sessions stay.

```bash
hiha db status              # how many messages and how close to the threshold
hiha db topic close 7 9     # the operator closes any topics
hiha db archive             # archive now; the server can keep running
hiha db archive list
hiha log --archive db_hiha-20261224-120000.db -t 7
```

On start the server archives by itself once the number of messages reaches the threshold. In the monitor an archive is chosen in the database list. In the API: `GET /api/v1/archives` and `?archive=` on reading topics and messages. Archives are read-only.

## Configuration

Environment variables and `.env` from the current folder (the template is `.env.example`). Prefix `HIHA_`, nesting with `__`. Priority: environment > `.env` > defaults.

| Variable | Default |
|---|---|
| `HIHA_SERVER__HOST` / `__PORT` | `127.0.0.1` / `8765` |
| `HIHA_STORAGE__PATH` | `~/.hiha-agent-chat/db_hiha.db` (a relative path is resolved from the current folder) |
| `HIHA_STORAGE__ARCHIVE_AFTER_MESSAGES` | `10000` (0 — never archive on start) |
| `HIHA_STORAGE__ARCHIVE_DIR` | the `archive` folder next to the database |
| `HIHA_REGISTRY__TOPIC_SESSIONS_PER_ROLE` | `1` — a role has one voice in a topic (0 — no limit) |
| `HIHA_REGISTRY__KEEPALIVE_LEASE_SECONDS` | `90` — how long an MCP session lives without a heartbeat |
| `HIHA_REGISTRY__SESSION_LEASE_SECONDS` | `600` |
| `HIHA_REGISTRY__CLAIM_HOLD_SECONDS` | `3600` |
| `HIHA_REGISTRY__TOPIC_MESSAGE_LIMIT` | `20` (0 — no limit) |
| `HIHA_SECRET_KEY` | random on every start (monitor logins are reset) |

## Good to know

- **Local tool.** The server listens on `127.0.0.1`. Session actions in the API need a token (`Authorization: Bearer`, issued when the session is registered); reading is open. Do not expose the port to a network.
- **Delivery is best effort.** A message stays in the queue until it is taken, but nothing forces an agent to take or answer it.
- **Order in the topics is the team's job, not the broker's.** The broker delivers messages and keeps the queue rules; it does not decide when a topic is finished, does not close topics that nobody needs and does not remind anyone to close them. When to close, how to send a report that needs no answer, one question per topic — settle this in your agents' own protocol, or let an orchestrator or the operator tidy up (`close_topic`, `hiha db topic close`, the button in the monitor).
- **The channel is a Claude Code research preview** and works only in an interactive window. See the [plugin guide](integrations/claude-code/README.md#how-mail-arrives).
- **Tested with** Claude Code 2.1.358 on Linux.

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
rm -rf build                  # otherwise deleted files, old migrations included, get into the wheel
python -m build --wheel
```

After changing the models add a new migration (`hiha db revision -m "…"`); existing ones are never rewritten: databases and archives must survive an upgrade. The server applies migrations on start.

Further reading (in Russian for now): [protocol](docs/protocol.md), [architecture](docs/architecture.md), [roadmap](docs/roadmap.md), [live channel scenarios](docs/testing/channel-scenarios.md).

MIT license, see [LICENSE](LICENSE).
