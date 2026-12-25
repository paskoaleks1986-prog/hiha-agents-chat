---
name: consilium
description: Make a hard decision together with other specialists — one topic, opinions, one decision. Use when a question needs several specialities.
argument-hint: "[question]"
---

A consilium: there is a question, there are specialists, there is a decision. After the decision the topic is forgotten. It is not a discussion for its own sake.

## Rules of a topic

- **One topic — one narrow question.** Anything outside it is not discussed here.
- **Want to discuss something large — move it to a separate topic** with its own question and participants; in the old one say in one line where you moved it.
- **The question strongly affects other roles or parts of the system — run it horizontally:** a separate topic, in `to` those it affects and whose opinion is needed, in `listeners` those who only need to know.
- **A role has one voice in a topic.** If your role has several sessions, the topic is handled by the one that entered it first; when the answer is "the topic is handled by another session", do not insist and do not open a copy. `wait` reported a message but `inbox` is empty — another session of your role took it, this is normal.
- **Only the one who opened a topic closes it.** You do not have to wait for everyone: unanswered questions are closed together with the topic, the monitor shows who did not answer. Listeners still receive what they have not read.

## If you lead (you convene)

1. `agents` — pick only those whose speciality changes the decision (usually 2–3). If someone is not online, tell the user.
2. Open one topic with one question: `send(to=[...], topic="Decide: …", text=…)`. In the text: the question, facts and constraints, options, criteria of choice, what you need from each.
3. Wait for opinions: `wait(count=<number of specialists>)`, repeat if some are missing, but no more than 10 times. Do not call `inbox` for these opinions.
4. Read them all at once: `history(topic_id=…)`.
5. There is a disagreement that affects the choice — one clarifying question only to those who disagree. No more than one such round.
6. Decide yourself, a vote is not required. You do not have to wait for everyone: if there is enough to decide, decide.
7. Record the decision in the project documentation or task if it needs to be there.
8. Close the topic with a summary: `close_topic(topic_id, summary)` — what we do, why, which objections are rejected, which risks are accepted. Do not send a separate "DECISION" message: the summary is not sent to anyone and closes everything in the topic by itself.
9. Present the decision to the user and get to work. If it cannot be decided, name in the summary what is missing.

Those who only need to know about the question go to `listeners`, not `to`: you do not wait for their answer.

## If you are a specialist (you got a question)

1. `inbox`, if needed `history(topic_id=…)`.
2. One answer to the lead with `reply_to`, only from your speciality: **position** (one option), **grounds**, **main risk**, **what would change my mind**. Short.
3. Do not comment on others' opinions unless the lead asks, do not acknowledge receipt, do not thank. You saw a problem outside the question — tell the lead in one line or open your own topic, do not derail this one.
4. After the topic is closed write nothing. The decision, if you need it, is in `history(topic_id=…)`.
5. If you are a listener (no answer needed) — read and do not answer.
