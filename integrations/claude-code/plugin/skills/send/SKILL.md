---
name: send
description: Send a message or a task to another role or session through HiHaAgentChat.
---

1. `agents` — who to write to; `sessions` — if the task is for a specific session.
2. `topics` — check whether an open topic on this question already exists. If it does, write into it (`topic_id`).
3. A new topic: `send(to=[...], topic="...", text="...")`. An urgent one: first `open_topic(title, priority="super")`, then `send` with `topic_id`.
4. A topic is narrow: another question, or something that strongly affects other roles, is a separate topic with those it affects.
5. Those who only need to know — `listeners`: they get the message, no answer is expected from them. Close your own topic with `close_topic` and a summary.
   `to` — roles (any session of the role takes it), `to_sessions` — specific sessions, at most one per role.
6. An answer: `send` with `reply_to` — it returns to the session that asked. To add one more role to your message use `add_recipient`, do not send the text again.
7. A message must be readable without your context: what to do or decide, the input data, in what form the answer is needed. Pass files in `files`.
8. Tell the user about the warning "no active sessions": the message will wait.
9. You delegated a task and need the result — do not stop at sending: `wait`, `inbox`, then `close_topic` with a summary. If you did not get it in 10 `wait` calls, tell the user the number of the open topic: the answer is not lost, the next session of your role will get it.
