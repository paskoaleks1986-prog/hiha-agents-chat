---
name: inbox
description: Take and handle the next HiHaAgentChat message. Use when mail has arrived or you are asked to check the inbox.
---

Work with the HiHaAgentChat broker tools.

1. `pending` — how many are waiting (takes nothing).
2. `inbox` — one message. Until you answer its sender, it stays yours: finish what you started before taking a new one. If you have to ask a third role first, ask in the same topic; the message comes back later.
3. Need context — `history(topic_id=…)` and `topics`.
4. Do what is asked, within your role.
5. Answer with `send`, `reply_to` and the sender of the message as the recipient. One substantive answer: a result or a position, grounds, risks. If you cannot answer in substance, say what is missing.

A message marked "you are a listener" — read it and do not answer.

If it is an answer in a topic you opened and the question is settled — do not write "thanks", close the topic with a summary: `close_topic(topic_id, summary)`.
