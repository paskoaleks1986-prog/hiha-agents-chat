# ClaudeReport14 — ревью канала и три дыры очереди (ветка `fix/queue-holes`)

Автор: ClaudeTeam-Orch by Anthropic — сборка проекта КлаудДрон-Оркестратор. 2026-12-25.
Читатель: агент, знающий этот код. Нужно ревью, после него — решение о вливании в `prod`.

## 1. История

1. Приложение поставлено по README (база `prod`, `0c7aedd`), плагин проверен живыми сессиями Claude Code 2.1.358 (haiku) на отдельной тестовой базе.
2. Проверено: канал будит простаивающую сессию; запуск с начальным сообщением через pipe работает; неотвеченное письмо переживает `/clear`; письмо `listeners` пришло занятой сессии только после ответа на предыдущее.
3. Прочитан путь `channel.py` → `broker.py` → HTTP → `core/message.py` → `repositories/chat.py` → SQLite и обратно (`/wait`, хук `Stop`).
4. Канал сверен с https://code.claude.com/docs/en/channels-reference: расхождений не найдено (capability, метод, ключи `meta`, stdio, старый handshake).
5. Найдены три дыры в правилах очереди, все воспроизведены на временной базе до правки (`pytest` на `prod`: 234 passed).
6. Правка — коммит `f8cfef9`.

## 2. Дыры и как правил

### 2.1. Вопрос третьему закрывал взятое письмо
Воспроизведение: A → B «сделай»; B взял; B → C «нужны данные» в той же теме. Было: `pending(B)` пуст, `inbox(B)` — None, A ответа не получил.
Причина: «отвечено» = любое своё письмо в теме после взятия.

Теперь отвечено, только если после взятия есть моё письмо в теме **спросившему** (`reply_to` на это письмо или его роль среди получателей). Если взятое письмо само ответ на моё — закрывает любое моё письмо (спросивший я).

Простой вариант «только reply спросившему» даёт взаимную блокировку: пока держу письмо, `inbox` отдаёт его же, и ответ C не получить. Поэтому добавлено **отложенное** письмо (`_deferred`): взято, в тему писали, но не спросившему. Оно:
- видно в `pending`, в мониторе `awaiting reply`;
- не делает сессию занятой (`holds_claim`);
- в `inbox` выдаётся последним;
- не попадает в `wait`/канал (`skip_deferred`).

### 2.2. Хук `Stop` не напоминал о письмах `listeners`
`role_topics.waiting` считает только `need_answer`, а канал ту же очередь повторно не объявляет. Добавлены `chat.unread_fyi()` и поле `fyi` в `GET /agents/{id}/context`; хук складывает его с `waiting`.

### 2.3. Закрытие темы уничтожало непрочитанные письма `listeners`
`_waiting` отдавал только активные темы. Теперь невзятые слушательские письма отдаются и из `resolved`/`closed`; письмо-итог (`closing_message_id`) по-прежнему не рассылается.

**Это меняет намеренное поведение** («закрытие гасит всё»): тест переименован в `test_summary_drops_questions_but_keeps_fyi`. Если так и задумано — пункт откатить.

Монитор (`fetch_views`) использует то же `_answered()`, что и очередь. Миграций схемы нет. Обновлены `docs/protocol.md`, README плагина (EN/RU), skills `inbox` и `consilium`, тексты MCP-инструментов.

## 3. Что проверить на ревью
1. Нужно ли состояние «отложено», или есть решение проще?
2. Любое письмо не спросившему (даже заметка слушателю «начал») откладывает взятое. Приемлемо?
3. Ответ на моё письмо закрывается любым моим письмом в теме — нет ли потерь?
4. Согласен ли автор с новым поведением закрытия темы (2.3)?
5. На старой базе после обновления придут все непрочитанные письма слушателям из давно закрытых тем.
6. `_answered`/`_deferred` — коррелированные подзапросы; скорость на большой базе не мерил.

## 4. Не проверено и не починено
- Живыми агентами правка **не** проверена, только тестами.
- Тема на лимите писем не отдаёт письма слушателям не-открывшим; архивация уносит непрочитанные.
- Письмо на свою роль при одной сессии: `inbox` не даёт, а хук просит взять.
- По чтению кода: `wait` с письмом на руках ждёт весь таймаут; `pending` печатает тему без номера; при лежащем брокере канал пишет в stderr каждые 5 с; `remove_recipient` без `_write_lock`; callback-ветка, архивы и гонки под нагрузкой не проверялись.

## 5. Замечания к README (не правил)
- `python -m venv` не работает там, где есть только `python3`.
- Два способа установки (venv и pipx); pipx не editable, после правок нужен `pipx install --force` и рестарт сервера.
- Нет инструкции про автозапуск сервера.
- Роль появляется после первого запуска агента; письмо на незарегистрированную роль отбивается.
- Правило «неотвеченное письмо блокирует новую почту» стоит поднять из «Ограничений» наверх.
- В `README.ru.md` в Quick start нет `git clone`.

## 6. Как проверить и выкатить без риска
Не переключайте ветку в папке, из которой агенты читают плагин. Отдельная копия:

```bash
git fetch && git worktree add ../hiha-review origin/fix/queue-holes
cd ../hiha-review && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
env -u PYTHONPATH .venv/bin/pytest     # PYTHONPATH от ROS ломает сбор тестов
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Выкатка после ревью: сделать копию базы, влить в `prod`, `pipx install --force <папка репы>`, перезапустить сервер. Откат: тот же `pipx install --force` с прежнего коммита.
Перед вливанием в `prod` этот файл можно удалить (прошлые `ClaudeReport*` из релиза убраны).

## 6а. Ревью (Fable, 2026-12-25)

Все три дыры настоящие: новые тесты на прежнем коде падают (5 из 7), на ветке набор проходит. Правка принята с двумя поправками и одним добавлением.

| Пункт | Вердикт |
|---|---|
| 2.1 вопрос третьему | принять. Состояние «отложено» нужно: без него ответ третьего не получить |
| 2.2 хук и письма слушателям | принять |
| 2.3 письма слушателям после закрытия темы | принять: «объявил и сразу закрыл тему» — обычный ход, и объявление терялось |

Поправки:
1. **Отложенное письмо не считается новостью нигде.** Было: `pending` его считал, и инструмент `wait` после таймаута отвечал «Messages waiting: 1» о письме, на которое пока нельзя ответить. Теперь `pending`, `wait` и канал его не показывают; `inbox` отдаёт его, когда другой почты нет; в мониторе оно `awaiting reply`. Параметр `skip_deferred` убран.
2. **Ответ на моё письмо закрыт, как только взят.** Старая ловушка, не из этой ветки: сессия, прочитав ответ и не написав ничего в тему, до часа не получала новую почту (`inbox` повторял тот же ответ, канал молчал). Инструкция при этом запрещает писать «спасибо».

Ответы на вопросы раздела 3:
1. Нужно, проще не получается.
2. Приемлемо: сессия свободна, долг остаётся.
3. Потерь нет; правило стало проще (см. поправку 2).
4. Согласен.
5. На имеющихся базах таких писем 0–1.
6. Замерено, ниже.

| Замер, 100 000 писем | Было | Ветка с поправками |
|---|---|---|
| `pending`, все письма ждут | ≈1420 мс | ≈1446 мс |
| `inbox`, все письма ждут | ≈255 мс | ≈255 мс |
| `pending`, 95% тем закрыто | ≈160 мс | ≈221 мс |
| `inbox`, 95% тем закрыто | ≈128 мс | ≈163 мс |
| контекст роли (хук `Stop`), 95% тем закрыто | 52 мс | 81 мс |

Живые сессии (haiku), ветка с поправками:

| Сценарий | Результат |
|---|---|
| «Сначала спроси qa в этой теме, потом ответь мне» | 3 из 3: backend спросил, qa ответила, backend ответил спросившему; копий тем нет |
| Консилиум на трёх исполнителей | закрыт итогом; ведущий взял все три ответа через `inbox` (раньше один) |
| Пять писем подряд, диалог в теме, слушатель, письмо во время работы | 1 из 1, 1 из 1, 1 из 1, 2 из 2 |

Из замечаний к README внесены: `python3 -m venv`, `git clone` в русском README, повторная установка после обновления, роль появляется после первого запуска агента.

`pytest` — 243 passed, `ruff` чист. Перед вливанием в `prod` этот файл удалить.

## 7. Тесты

Прогон на ветке:
```text
........................................................................ [ 89%]
.........................                                                [100%]
241 passed in 49.52s
```

### tests/test_queue_holes.py (новый, целиком)
```python
"""Письмо не должно теряться молча: вопрос третьему, письма «к сведению» мимо занятой сессии."""

from hiha_agent_chat.adapters.claude_code import stop
from hiha_agent_chat.core import message, registry
from hiha_agent_chat.models import TopicStatus
from hiha_agent_chat.schemas.registry import AgentIn, SessionIn


def _session(role: str) -> int:
    registry.register_agent(AgentIn(id=role, role=role))
    return registry.register_session(SessionIn(agent_id=role)).id


def _delegation():
    """lead просит dba, dba взял и в той же теме спросил sec."""
    lead, dba, sec = _session("lead"), _session("dba"), _session("sec")
    topic = message.open_topic(lead, "t")
    task = message.send(lead, ["dba"], "сделай", topic_id=topic)
    assert message.inbox(dba).id == task
    question = message.send(dba, ["sec"], "нужны данные", topic_id=topic)
    return lead, dba, sec, topic, task, question


def _stop_topics(role: str) -> list[tuple[int, int]]:
    context = message.agent_context(role).model_dump(mode="json")
    return [(t["id"], t["waiting"]) for t in stop.waiting_topics(context)]


def test_asking_a_third_role_keeps_the_task(db) -> None:
    _, dba, _, topic, task, _ = _delegation()
    assert message.pending(dba) == {topic: 1}  # долг виден
    assert message.wait_ready(dba) is None  # о своём отложенном не звоним
    assert message.inbox(dba).id == task  # и напоминаем, когда больше нечего


def test_answer_from_the_third_role_comes_before_the_deferred_task(db) -> None:
    lead, dba, sec, topic, task, question = _delegation()
    assert message.inbox(sec).id == question
    answer = message.send(sec, ["dba"], "вот", reply_to=question)
    assert message.wait_ready(dba) == {topic: 1}
    assert message.inbox(dba).id == answer
    message.send(dba, ["lead"], "готово", reply_to=task)
    assert message.inbox(dba) is None and message.pending(dba) == {}
    assert message.pending(lead) == {topic: 1}


def test_deferred_task_does_not_block_other_mail(db) -> None:
    lead, dba, _, _, task, _ = _delegation()
    other = message.open_topic(lead, "other")
    urgent = message.send(lead, ["dba"], "ещё", topic_id=other)
    assert message.inbox(dba).id == urgent
    message.send(dba, ["lead"], "ок", reply_to=urgent)
    assert message.inbox(dba).id == task


def test_message_to_the_asker_without_reply_to_answers(db) -> None:
    lead, dba, _ = _session("lead"), _session("dba"), _session("sec")
    topic = message.open_topic(lead, "t")
    message.send(lead, ["dba"], "сделай", topic_id=topic)
    message.inbox(dba)
    message.send(dba, ["lead"], "готово", topic_id=topic)
    assert message.inbox(dba) is None and message.pending(dba) == {}


def test_monitor_shows_the_deferred_task_as_awaiting(db) -> None:
    _, _, _, topic, task, _ = _delegation()
    views = {v.id: v for v in message.history_views(topic_id=topic)}
    assert views[task].waiting == {"dba"}


def test_stop_hook_reminds_about_fyi(db) -> None:
    lead, dba = _session("lead"), _session("dba")
    topic = message.open_topic(lead, "t")
    message.send(lead, [], "к сведению", topic_id=topic, listeners=["dba"])
    assert _stop_topics("dba") == [(topic, 1)]
    message.inbox(dba)
    assert _stop_topics("dba") == []


def test_fyi_survives_closing_the_topic(db) -> None:
    lead, dba = _session("lead"), _session("dba")
    topic = message.open_topic(lead, "t")
    fyi = message.send(lead, [], "к сведению", topic_id=topic, listeners=["dba"])
    message.resolve_topic(lead, topic, "итог", TopicStatus.RESOLVED)
    assert _stop_topics("dba") == [(topic, 1)]
    assert message.wait_ready(dba) == {topic: 1}
    assert message.inbox(dba).id == fyi
    assert message.inbox(dba) is None and _stop_topics("dba") == []  # сам итог не приходит
```

### Изменения в старых тестах
```diff
diff --git a/tests/test_context.py b/tests/test_context.py
index 7f75b6e..f98014f 100644
--- a/tests/test_context.py
+++ b/tests/test_context.py
@@ -58,6 +58,7 @@ def test_sender_recipient_listener_and_opener_see_the_topic(db) -> None:
         "online_sessions": 1,
         "topics_total": 0,
         "topics": [],
+        "fyi": [],
     }
 
 
diff --git a/tests/test_summary.py b/tests/test_summary.py
index 127149e..b247ac9 100644
--- a/tests/test_summary.py
+++ b/tests/test_summary.py
@@ -47,7 +47,7 @@ def test_message_only_for_listeners(db) -> None:
         message.send(lead, ["dba"], "x", topic_id=topic, listeners=["nobody"])
 
 
-def test_summary_closes_everything_without_notifying(db, monkeypatch) -> None:
+def test_summary_drops_questions_but_keeps_fyi(db, monkeypatch) -> None:
     lead, dba, sec, topic = _team()
     message.send(lead, ["dba"], "вопрос", topic_id=topic, listeners=["security"])
     message.inbox(dba)  # держит неотвеченное
@@ -55,9 +55,11 @@ def test_summary_closes_everything_without_notifying(db, monkeypatch) -> None:
     monkeypatch.setattr(message.notify, "notify_new_mail", lambda *a: noisy.append(a))
     total = message.resolve_topic(lead, topic, "делаем A")
     assert noisy == []
-    for session in (dba, sec):
-        assert message.inbox(session) is None and message.pending(session) == {}
-        assert message.wait_ready(session) is None
+    # вопрос снят; письмо «к сведению» слушатель всё равно получает, итог темы — нет
+    assert message.inbox(dba) is None and message.pending(dba) == {}
+    assert message.wait_ready(dba) is None
+    assert message.inbox(sec).text_msg == "вопрос"
+    assert message.inbox(sec) is None and message.pending(sec) == {}
     found = message.get_topic(topic)
     assert found.status == "resolved" and found.closing_message_id == total
     summary = message.history_views(topic_id=topic)[-1]
```

## 8. Дифф кода
```diff
diff --git a/src/hiha_agent_chat/adapters/claude_code/stop.py b/src/hiha_agent_chat/adapters/claude_code/stop.py
index 367ba96..d9e1384 100644
--- a/src/hiha_agent_chat/adapters/claude_code/stop.py
+++ b/src/hiha_agent_chat/adapters/claude_code/stop.py
@@ -22,13 +22,21 @@ TOPICS_SHOWN = 5
 
 
 def waiting_topics(context: dict) -> list[dict]:
-    """Темы с невзятыми письмами, которые эта сессия может взять.
+    """Темы с невзятыми письмами, которые эта сессия может взять: [{id, waiting}].
 
     Контекст общий на роль. Если у роли несколько сессий, тему с занятым местом ведёт одна из
-    них, и хук не знает, эта ли: такие темы пропускаем, о них сообщит канал.
+    них, и хук не знает, эта ли: такие темы пропускаем, о них сообщит канал. Письма «к сведению»
+    мест не занимают и считаются всегда, в том числе из закрытых тем.
     """
     several = context["online_sessions"] > 1
-    return [t for t in context["topics"] if t["waiting"] and not (several and t["seat_taken"])]
+    counts = {
+        t["id"]: t["waiting"]
+        for t in context["topics"]
+        if t["waiting"] and not (several and t["seat_taken"])
+    }
+    for item in context.get("fyi", []):
+        counts[item["topic_id"]] = counts.get(item["topic_id"], 0) + item["count"]
+    return [{"id": topic, "waiting": count} for topic, count in counts.items()]
 
 
 def reason(topics: list[dict]) -> str:
diff --git a/src/hiha_agent_chat/core/message.py b/src/hiha_agent_chat/core/message.py
index 39c220b..b671b2d 100644
--- a/src/hiha_agent_chat/core/message.py
+++ b/src/hiha_agent_chat/core/message.py
@@ -166,7 +166,8 @@ def wait_state(session_id: int, touch: bool = True) -> dict[int, tuple[int, int]
         registry.heartbeat(session_id, ping=True)
     if chat.holds_claim(session_id, _hold(), _limit(), _per_role()):
         return None
-    return chat.queue_state(session_id, _hold(), _limit(), _per_role()) or None
+    queue = chat.queue_state(session_id, _hold(), _limit(), _per_role(), skip_deferred=True)
+    return queue or None
 
 
 def inbox(session_id: int, topic_id: int | None = None) -> MessageOut | None:
@@ -215,6 +216,7 @@ def agent_context(agent_id: str) -> AgentContext:
         online_sessions=len(registry.list_online_sessions(agent_id)),
         topics_total=total,
         topics=topics,
+        fyi=chat.unread_fyi(agent_id),
     )
 
 
diff --git a/src/hiha_agent_chat/schemas/message.py b/src/hiha_agent_chat/schemas/message.py
index c224819..787ac22 100644
--- a/src/hiha_agent_chat/schemas/message.py
+++ b/src/hiha_agent_chat/schemas/message.py
@@ -108,6 +108,13 @@ class ContextTopic(BaseModel):
     seat_taken: bool = False
 
 
+class ContextFyi(BaseModel):
+    """Невзятые письма «к сведению» в теме (тема может быть уже закрыта)."""
+
+    topic_id: int
+    count: int
+
+
 class AgentContext(BaseModel):
     """Что роль ведёт сейчас: для сессии, которая только что стартовала или потеряла контекст."""
 
@@ -116,6 +123,7 @@ class AgentContext(BaseModel):
     online_sessions: int
     topics_total: int  # активных тем у роли всего; в `topics` — не больше предела
     topics: list[ContextTopic]
+    fyi: list[ContextFyi] = []
 
 
 class ArchiveOut(BaseModel):
diff --git a/src/hiha_agent_chat/storage/repositories/chat.py b/src/hiha_agent_chat/storage/repositories/chat.py
index 490cefb..123186a 100644
--- a/src/hiha_agent_chat/storage/repositories/chat.py
+++ b/src/hiha_agent_chat/storage/repositories/chat.py
@@ -1,6 +1,6 @@
 from collections import defaultdict
 from collections.abc import Sequence
-from datetime import UTC, datetime, timedelta
+from datetime import datetime, timedelta
 
 from sqlalchemy import and_, case, func, or_, select, update
 from sqlalchemy.orm import aliased, selectinload
@@ -447,6 +447,51 @@ def add_recipient(
         db.add(Recipient(message_id=message_id, agent_id=role, need_answer=not listener))
 
 
+def _wrote_after_claim(*extra):
+    """Держатель писал в тему письма после того, как взял его. Коррелируется с Recipient и Message."""
+    mine = aliased(Message)
+    conditions = [
+        mine.topic_id == Message.topic_id,
+        mine.sender_session_id == Recipient.session_id,
+        mine.created_at >= Recipient.read_at,
+    ]
+    conditions += [extra_condition(mine) for extra_condition in extra]
+    return select(mine.id).where(*conditions).correlate(Recipient, Message).exists()
+
+
+def _answered():
+    """Отвечено ли взятое письмо.
+
+    Просьбу закрывает только письмо тому, кто просил: ответ на неё (`reply_to`) или письмо его роли
+    в той же теме. Вопрос третьему её не закрывает. Ответ на моё же письмо ничего от меня не требует
+    сверх реакции: его закрывает любое моё письмо в теме.
+    """
+    to_asker = aliased(Recipient)
+    parent = aliased(Message)
+
+    def reaches_asker(mine):
+        return or_(
+            mine.reply_to == Message.id,
+            select(to_asker.message_id)
+            .where(to_asker.message_id == mine.id, to_asker.agent_id == Message.sender_id)
+            .correlate(mine, Message)
+            .exists(),
+        )
+
+    reply_to_me = (
+        select(parent.id)
+        .where(parent.id == Message.reply_to, parent.sender_id == Recipient.agent_id)
+        .correlate(Recipient, Message)
+        .exists()
+    )
+    return or_(_wrote_after_claim(reaches_asker), and_(reply_to_me, _wrote_after_claim()))
+
+
+def _deferred():
+    """Взято, в тему после этого писали, но не спросившему: долг остаётся, но сессию не занимает."""
+    return and_(Recipient.read_at.is_not(None), _wrote_after_claim(), ~_answered())
+
+
 def _waiting(
     role: str, me: int, now: datetime, hold: timedelta, limit: int = 0, taken: Sequence[int] = ()
 ):
@@ -464,21 +509,11 @@ def _waiting(
     Тема, набравшая `limit` писем (0 — без лимита), раздаётся только открывшей её роли: ей
     подводить итог, и пришедшие ответы она должна увидеть. Остальные писать уже не могут, поэтому
     цикл обрывается и никто не остаётся с письмом, на которое нельзя ответить.
-    и во всех случаях владелец ещё не ответил в этой теме после того, как взял письмо.
-    Тема должна быть активной. `taken` — темы, где места роли заняты (см. _taken): их письма мне не
+    и во всех случаях письмо ещё не отвечено (см. _answered).
+    Тема должна быть активной; письма слушателям доходят и из закрытой. `taken` — темы, где места роли заняты (см. _taken): их письма мне не
     идут, кроме слушательских и тех, что держатель не обработал за `hold`.
     """
     owner = aliased(AgentSession)
-    reply = aliased(Message)
-    answered = (
-        select(reply.id)
-        .where(
-            reply.topic_id == Message.topic_id,
-            reply.sender_session_id == Recipient.session_id,
-            reply.created_at >= Recipient.read_at,  # ответ после того, как письмо взято
-        )
-        .exists()
-    )
     # без IS NOT NULL сравнение с NULL дало бы NULL, и ~held_too_long отбросил бы письмо
     held_too_long = and_(Recipient.read_at.is_not(None), Recipient.read_at <= now - hold)
     abandoned = and_(
@@ -500,8 +535,16 @@ def _waiting(
                     or_(Recipient.session_id.is_(None), abandoned),
                 ),
             ),
-            Topic.status.in_(TOPIC_ACTIVE_STATUSES),
-            ~answered,
+            # слушательское письмо доходит и после закрытия темы; итог темы не рассылается
+            or_(
+                Topic.status.in_(TOPIC_ACTIVE_STATUSES),
+                and_(
+                    ~Recipient.need_answer,
+                    Topic.status.in_(TOPIC_FINAL_STATUSES),
+                    Message.id != func.coalesce(Topic.closing_message_id, 0),
+                ),
+            ),
+            ~_answered(),
             # слушатель получил письмо — с ним всё: не держит его и не отдаёт другим
             or_(Recipient.need_answer, Recipient.read_at.is_(None)),
         )
@@ -542,7 +585,13 @@ def inbox(
         taken = _taken(db, role, session_id, now, per_role)
         mine = Recipient.session_id == session_id
         # начатое, затем назначенное мне, затем остальные; внутри группы super раньше, потом FIFO
-        mine_first = case((and_(mine, Recipient.read_at.is_not(None)), 0), (mine, 1), else_=2)
+        # отложенное (спросил третьего) идёт последним: иначе ответ на этот вопрос не получить
+        mine_first = case(
+            (and_(mine, _deferred()), 3),
+            (and_(mine, Recipient.read_at.is_not(None)), 0),
+            (mine, 1),
+            else_=2,
+        )
         urgent_first = case((Topic.priority == TopicPriority.SUPER, 0), else_=1)
         q = (
             _waiting(role, session_id, now, hold, limit, taken)
@@ -603,7 +652,11 @@ def holds_claim(
         taken = _taken(db, role, session_id, now, per_role)
         q = (
             _waiting(role, session_id, now, hold, limit, taken)
-            .where(Recipient.session_id == session_id, Recipient.read_at.is_not(None))
+            .where(
+                Recipient.session_id == session_id,
+                Recipient.read_at.is_not(None),
+                ~_deferred(),
+            )
             .limit(1)
         )
         return db.execute(q).first() is not None
@@ -618,7 +671,11 @@ def pending(
 
 
 def queue_state(
-    session_id: int, hold: timedelta = DEFAULT_HOLD, limit: int = 0, per_role: int = 0
+    session_id: int,
+    hold: timedelta = DEFAULT_HOLD,
+    limit: int = 0,
+    per_role: int = 0,
+    skip_deferred: bool = False,
 ) -> dict[int, tuple[int, int]]:
     """Очередь сессии по темам: {topic_id: (писем ждёт, id самого нового из них)}.
 
@@ -629,7 +686,14 @@ def queue_state(
     with SyncSessionFactory() as db:
         role = _live_session(db, session_id, now).agent_id
         taken = _taken(db, role, session_id, now, per_role)
-        rows = db.execute(_waiting(role, session_id, now, hold, limit, taken)).all()
+        q = _waiting(role, session_id, now, hold, limit, taken)
+        if skip_deferred:  # о своём отложенном письме не звоним: сессия о нём знает
+            q = q.where(
+                or_(
+                    Recipient.session_id.is_(None), Recipient.session_id != session_id, ~_deferred()
+                )
+            )
+        rows = db.execute(q).all()
     queue: dict[int, tuple[int, int]] = {}
     for _, msg in rows:
         count, newest = queue.get(msg.topic_id, (0, 0))
@@ -655,6 +719,26 @@ def full_topics(topic_ids: Sequence[int], limit: int) -> set[int]:
     return full
 
 
+def unread_fyi(role: str) -> list[dict]:
+    """Невзятые письма роли «к сведению» по темам, закрытые темы тоже. Только читает."""
+    q = (
+        select(Message.topic_id, func.count(Message.id))
+        .join(Recipient, Recipient.message_id == Message.id)
+        .join(Topic, Topic.id == Message.topic_id)
+        .where(
+            Recipient.agent_id == role,
+            ~Recipient.need_answer,
+            Recipient.read_at.is_(None),
+            Topic.status.in_([*TOPIC_ACTIVE_STATUSES, *TOPIC_FINAL_STATUSES]),
+            Message.id != func.coalesce(Topic.closing_message_id, 0),
+        )
+        .group_by(Message.topic_id)
+        .order_by(Message.topic_id)
+    )
+    with SyncSessionFactory() as db:
+        return [{"topic_id": t, "count": n} for t, n in db.execute(q)]
+
+
 def role_topics(role: str, limit: int) -> tuple[int, list[dict]]:
     """Активные темы роли: (сколько всего, первые `limit`). Только читает.
 
@@ -784,25 +868,28 @@ def fetch_views(
                 )
             )
     topic_ids = sorted({m.topic_id for m in messages})
-    spoke: dict[tuple[int, int], datetime] = {}  # (тема, сессия) -> когда писала последний раз
+    done: set[tuple[int, str]] = set()  # (письмо, роль): взято и отвечено
     topic_state: dict[int, tuple[str, int | None, str]] = {}
     reply_ids = sorted({m.reply_to for m in messages if m.reply_to})
     asked: dict[int, str] = {}  # письмо, на которое отвечают -> чьё оно
     with sessions() as db:
         for start in range(0, len(topic_ids), 500):
             chunk = topic_ids[start : start + 500]
-            for tid, sid, last in db.execute(
-                select(Message.topic_id, Message.sender_session_id, func.max(Message.created_at))
-                .where(Message.topic_id.in_(chunk))
-                .group_by(Message.topic_id, Message.sender_session_id)
-            ):
-                spoke[tid, sid] = last.replace(tzinfo=UTC)
             for tid, status, closing, opener in db.execute(
                 select(Topic.id, Topic.status, Topic.closing_message_id, Topic.opened_by).where(
                     Topic.id.in_(chunk)
                 )
             ):
                 topic_state[tid] = (status, closing, opener)
+        message_ids = [m.id for m in messages]
+        for start in range(0, len(message_ids), 500):
+            done.update(
+                db.execute(
+                    select(Recipient.message_id, Recipient.agent_id)
+                    .join(Message, Message.id == Recipient.message_id)
+                    .where(Message.id.in_(message_ids[start : start + 500]), _answered())
+                ).all()
+            )
         for start in range(0, len(reply_ids), 500):
             chunk = reply_ids[start : start + 500]
             rows = db.execute(select(Message.id, Message.sender_id).where(Message.id.in_(chunk)))
@@ -815,12 +902,7 @@ def fetch_views(
         return frozenset(
             r.agent_id
             for r in m.recipients
-            if r.need_answer
-            and r.agent_id != answered_to
-            and (
-                r.read_at is None
-                or spoke.get((m.topic_id, r.session_id), r.read_at - timedelta(1)) < r.read_at
-            )
+            if r.need_answer and r.agent_id != answered_to and (m.id, r.agent_id) not in done
         )
 
     return [
diff --git a/src/hiha_agent_chat/transports/mcp/server_mcp.py b/src/hiha_agent_chat/transports/mcp/server_mcp.py
index 7982e92..6d9868b 100644
--- a/src/hiha_agent_chat/transports/mcp/server_mcp.py
+++ b/src/hiha_agent_chat/transports/mcp/server_mcp.py
@@ -26,10 +26,12 @@ def instructions(name: str | None, role: str | None) -> str:
         "topics. This is a working consilium, not a chat: write only what moves the topic to a "
         "decision; do not send thanks, acknowledgements or retellings of what others said. "
         "inbox gives one message at a time and repeats it until you answer (send with reply_to). "
+        "A request is answered only by a message to the one who asked. If you need to ask someone "
+        "else first, ask in the same topic: the request stays yours and comes back later. "
         "If you opened the topic and the answers have arrived, do not reply out of politeness: "
         "record the result where it belongs and close the topic with "
         "close_topic(topic_id, summary). The summary is not sent to anyone; a closed topic drops "
-        "everything that waited in it and is not returned to. "
+        "the questions that waited in it and is not returned to. "
         "Read a message marked 'you are a listener' and do not answer it. "
         "Usually one session of your role works in a topic: if the broker says another session "
         "handles the topic, do not insist and do not open a copy of the topic. "
@@ -114,7 +116,7 @@ def _format(msg: dict, titles: dict[int, str]) -> str:
 
 @mcp.tool()
 def inbox(topic_id: int | None = None) -> str:
-    """Next message (one at a time, oldest first). Until you answer in the topic, you get the same one."""
+    """Next message (one at a time, oldest first). Until you answer its sender, it stays yours."""
     msg = _call("inbox", topic_id)
     return _format(msg, _titles()) if msg else "No new messages"
 
@@ -237,8 +239,8 @@ def add_recipient(message_id: int, to: str, listener: bool = False) -> str:
 def close_topic(topic_id: int, summary: str) -> str:
     """Close YOUR OWN topic with a summary: what is decided, why, what happens next.
 
-    The summary stays in history and the monitor and notifies nobody. Everything that waited
-    in the topic is dropped. First record the result where it belongs (docs, a task), then close.
+    The summary stays in history and the monitor and notifies nobody. Questions that waited
+    in the topic are dropped; listeners still receive what they have not read. First record the result where it belongs (docs, a task), then close.
     """
     sent = _call("close_topic", topic_id, summary)
     return f"Topic #{topic_id} resolved, the summary is message #{sent['id']}"
```
