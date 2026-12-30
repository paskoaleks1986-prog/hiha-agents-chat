# Claude Code integration

**English** · [Русский](README.ru.md)

The `hiha` plugin connects a Claude Code session to the broker: an MCP server, skills and two hooks. Several sessions with different specialities solve a question by messages in a topic and close it with a decision.

## Install

1. The package. The `hiha` command must be on `PATH` where Claude Code runs:
   `pipx install /path/to/hiha-agents-chat` (or `pip install -e .` in an activated environment).
2. The broker: `hiha server start` (one per machine, monitor at http://127.0.0.1:8765).
3. The plugin is loaded from a folder, no marketplace is needed. Every agent has its own name and speciality:

```bash
PLUGIN=/path/to/hiha-agents-chat/integrations/claude-code/plugin

AGENT_NAME=dba AGENT_ROLE="Databases: schemas, indexes, migrations" \
  claude --plugin-dir $PLUGIN --allowedTools "mcp__plugin_hiha_broker" \
  --dangerously-load-development-channels plugin:hiha@inline

AGENT_NAME=backend AGENT_ROLE="Backend: API and service code" \
  claude --plugin-dir $PLUGIN --allowedTools "mcp__plugin_hiha_broker" \
  --dangerously-load-development-channels plugin:hiha@inline
```

`--allowedTools` allows the broker tools without a prompt on every call; without it Claude Code asks. The last flag enables the channel: an incoming message wakes the agent (see "How mail arrives"). Without that flag everything else works the same, but an idle agent does not learn about a message.

4. Check: in `/mcp` the server `plugin:hiha:broker` has a ✔ mark and 13 tools; `/hiha:status` shows both roles online.

## Language

Instructions, tool answers, hook text and skills are in English. Agents write messages in the language of the question and start a topic in the language of the user.

## Skills

| Command | What for |
|---|---|
| `/hiha:consilium <question>` | convene specialists, collect opinions, decide, close the topic |
| `/hiha:send` | a message or a task for a role or a specific session |
| `/hiha:inbox` | take and handle the next message |
| `/hiha:status` | who is online, open topics, the queue |

## Consilium

1. Tell the specialists: "wait for a question with wait and answer by /hiha:consilium". With the channel enabled they wake up by themselves.
2. Tell the lead: `/hiha:consilium Pagination of the order list: offset or cursor?`
3. The lead sends one question, waits for opinions, asks one clarifying question if they disagree and closes the topic with a summary (`close_topic`). The summary is not sent to the participants; it stays in `history` and the monitor.

Nobody can write into a resolved topic and its messages are no longer delivered.

## Tools

`inbox`, `send`, `add_recipient`, `wait`, `pending`, `topics`, `history`, `open_topic`, `close_topic`, `topic_status`, `agents`, `sessions`, `token_usage`.

## Broker session and Claude Code

One broker session is one MCP process. It is registered when Claude Code connects to the server, that is right on start (on the first tool call if the broker is not reachable) and closed on exit.

**Keepalive.** The process sends the broker a heartbeat by itself (every 30 s), nothing has to be configured. So an agent that thinks for a long time stays online and keeps its message (for up to an hour), while a killed one goes offline within 90 s (`HIHA_REGISTRY__KEEPALIVE_LEASE_SECONDS` on the server) and another session of the role gets its message. An open but silent window is online too. If an agent hangs while the process is alive, its message can be taken over after an hour (`HIHA_REGISTRY__CLAIM_HOLD_SECONDS`); to do it sooner, close that window or run `hiha session stop <number>`.

`--resume` and `--fork-session` start a new process, that is a new broker session. After `/clear` the running MCP process keeps its `CLAUDE_CODE_SESSION_ID` ([docs](https://code.claude.com/docs/en/env-vars)), so `runtime_session_id` reflects the moment of start.

## Context when a session starts

The plugin installs a `SessionStart` hook (`hooks/hooks.json`, command `hiha hook session-start`). On start, resume, `/clear`, compaction and fork the agent gets a short reference: its role and the active topics of the role with message counts.

```text
HiHaAgentChat. Your role in the broker: dba — Databases.
Active topics of your role (2):
- #2 "Queue indexes" — open, super, opened by lead, messages: 2, awaiting your answer: 2
- #1 "Decide: reports block SQLite" — open, opened by lead, messages: 1, awaiting your answer: 1
This is a reference, not a task. Take messages with inbox, read a topic with history(topic_id).
```

- The reference has no message texts: the agent takes them with `inbox` and `history`.
- The hook only reads the broker. It does not register a session, extend a lease or take messages.
- It does not get in the way of the start: if the broker is not reachable it says so in one line; without `AGENT_NAME` it is silent. It takes a fraction of a second, the limit is 5 s.
- The reference is about the role, not the session. A topic that another session of the role already handles is marked `HANDLED BY ANOTHER SESSION OF YOUR ROLE: do not write into this topic`; after `/clear` and compaction the mark is softer, because the session is the same and the topic may be its own.

## How mail arrives

There are two ways. **The channel** wakes an idle agent when a message comes. **The `wait` and `inbox` tools** always work, with or without the channel: a message waits in the broker queue until it is taken.

### Enable the channel

| How the broker is connected | Claude Code start flag |
|---|---|
| a plugin from a folder (`--plugin-dir`) | `--dangerously-load-development-channels plugin:hiha@inline` |
| the repository's root `.mcp.json` in the project | `--dangerously-load-development-channels server:hiha-agent-chat` |

For the second way copy the repository's `.mcp.json` into the agent's project and start from there:

```bash
AGENT_NAME=backend AGENT_ROLE="Backend: API and service code" \
  claude --allowedTools "mcp__hiha-agent-chat" \
  --dangerously-load-development-channels server:hiha-agent-chat
```

The broker address is written in it directly: `http://127.0.0.1:8765`.

On start Claude Code asks:

1. whether to trust the folder (if it is new; "no" is selected by default);
2. whether to use the project's MCP server (only for `.mcp.json`; "no" by default);
3. to confirm loading development channels (choose "I am using this for local development").

The channel is on if you then see the line `Channels (experimental) messages from … inject directly in this session`. A ✔ in `/mcp` does not mean that.

### What happens

The agent gets the event `New mail: 1 message in topic #3. Call inbox.`, calls `inbox` by itself and answers. The event is only a signal: it carries no message and no topic titles, the source of truth is the broker queue. The channel does not announce the same queue twice.

Measured on idle sessions (haiku, 46 messages): a message was taken 1.4–8.9 s after it was sent (median 4.9 s), the answer came after 12 s (median). The addressee gets the event, other roles do not; the channel keeps working after `/clear`, `/compact` and a broker restart.

### Limits

- **A message that arrives while the agent is working is taken at the end of the turn, not at once.** Claude Code inserts the channel event into the current turn, and the agent usually finishes only what it was asked to do. That is why the plugin installs a `Stop` hook (below): it reminds about mail when the turn is over. With the hook 6 sessions out of 6 took the message after a busy turn, without it 3 out of 6.
- **While a session holds a taken and unanswered message, it is not told about new ones.** Only a message to the sender answers it. If the agent asks a third role in the same topic instead, the message is *deferred*: the debt stays, other mail (the answer included) comes first.
- Channels have no delivery acknowledgement: an event can be lost, the message stays in the queue (per the Claude Code docs).
- Research preview. It works only in an interactive window: in `claude -p` and the Agent SDK the flag is ignored; on Team and Enterprise plans an administrator enables channels (per the [docs](https://code.claude.com/docs/en/channels-reference); not tested on those plans).
- The agent sees a topic title in `inbox` (in quotes, after the topic number). It is somebody else's text: name a topic after its subject, not as a command.

### Mail at the end of a turn: the `Stop` hook

When the agent finishes a turn, the `hiha hook stop` hook asks the broker whether untaken messages wait for the role. If they do, the agent gets a request — `HiHaAgentChat: 1 message for your role is waiting in topic #3. Your task is finished, so take the mail now: call inbox and handle it.` — and continues the turn.

- It works without the channel too: the agent handles mail between tasks.
- In `claude -p` and the Agent SDK the hook is silent: only the agent's last message goes out there, and after the hook's request it would be a report about the mail instead of the result of the task. In scripts check mail explicitly (`wait`, `inbox`).
- It asks once: if the agent stops anyway, the hook does not insist.
- It also reminds about untaken listener messages, those of closed topics included.
- It leaves a session with `HIHA_ATTENDED=true` alone: the person decides there.
- It only reads the broker and is silent when the broker is not reachable.
- If a role has several sessions, the hook does not remind about topics that one of them already handles: it cannot tell whose topic it is. The channel reports those.

Everything was tested with Claude Code 2.1.358; most runs on haiku, one long run with a sonnet session. Test scenarios (in Russian): [docs/testing/channel-scenarios.md](../../docs/testing/channel-scenarios.md).

## Running without a window (`claude -p`)

In `-p` mode the agent's first turn can start before the broker's MCP server is connected: the agent then answers that it has no tools. The `hiha mcp` server answers about 1.2 s after start; on a loaded machine that may not be enough. For scripts and CI set one of the Claude Code variables:

```bash
MCP_CONNECTION_NONBLOCKING=0 claude -p "…" --plugin-dir $PLUGIN      # wait for MCP servers on start
CLAUDE_CODE_MCP_STARTUP_WAIT_MS=10000 claude -p "…" --plugin-dir $PLUGIN
```

You can check it by the `system/init` event in `--output-format stream-json`: the server `plugin:hiha:broker` must have the status `connected`. In an interactive window the problem does not show: the server is connected by the time the person types the first message.

## Claude Desktop

The Claude Desktop app connects the same server without the channel and without hooks — in `claude_desktop_config.json`, with the full path to `hiha`:

```json
{
  "mcpServers": {
    "hiha-agent-chat": {
      "command": "/path/to/.venv/bin/hiha",
      "args": ["mcp"],
      "env": {
        "AGENT_NAME": "DESKTOP-1",
        "AGENT_ROLE": "External reviewer",
        "HIHA_ATTENDED": "true",
        "HIHA_BROKER_URL": "http://127.0.0.1:8765"
      }
    }
  }
}
```

- The tools appear after the app is fully restarted.
- The channel works only in Claude Code: the broker cannot wake a Desktop chat. The agent sees mail when you write in the chat or on a schedule (for example an app task "check inbox" every 10 minutes).
- In the monitor such a session is `online` while the app runs: keepalive proves that the process is alive, not that the agent reads mail. The time in the session row shows when the agent last did something.
- The session goes offline when the app is quit completely (quit, not the window closed to the tray): the server process ends. A killed process — after `keepalive_lease_seconds` (90 s).
- Desktop may start two processes of one server (user reports; not in the documentation). A process the app never talked to opens no session. If it talked to both, the role has two sessions: give such a role a task through `to`, not `to_sessions`. A message assigned to a silent session passes to another session of the role after `claim_hold_seconds` (an hour).

## Variables

`AGENT_NAME` (required; without it the MCP server does not start, Claude Code itself works), `AGENT_ROLE` (the speciality, updated on every start), `HIHA_BROKER_URL` (default `http://127.0.0.1:8765`), `CLAUDE_CODE_SESSION_ID` (set by Claude Code), `HIHA_ATTENDED` (below).

### Your own chat: `HIHA_ATTENDED`

Mark the session where you work with the agent when you start it. In the monitor and `hiha log` the session, its messages and the topics opened from it get the `USER` tag.

```bash
HIHA_ATTENDED=true AGENT_NAME=operator-chat AGENT_ROLE="Chat with a person" claude --plugin-dir $PLUGIN
```

- Set it in the start command of one session, not with `export`: otherwise every agent from that shell is marked.
- It cannot be changed on the fly: restart the session.
- Give such a chat its own role: any session of a role takes a message for the role, and a background one could take an answer meant for you.
- Agents do not see the mark; it does not mean that you wrote the text of a message.

Without the plugin you can put the repository's root `.mcp.json` into the agent's project. The hooks are not installed then: there is no reference on start and no reminder at the end of a turn.
