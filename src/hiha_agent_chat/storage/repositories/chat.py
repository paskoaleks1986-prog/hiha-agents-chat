from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.orm import aliased, selectinload

from hiha_agent_chat.clock import utcnow
from hiha_agent_chat.db import SyncSessionFactory
from hiha_agent_chat.errors import (
    Conflict,
    Forbidden,
    Invalid,
    NotFound,
    SessionExpired,
    TopicClosed,
    TopicLimit,
    TopicSeat,
    log,
)
from hiha_agent_chat.models import Agent, AgentSession, Attachment, Message, Recipient, Topic
from hiha_agent_chat.models.enums import (
    TOPIC_ACTIVE_STATUSES,
    TOPIC_FINAL_STATUSES,
    AttachmentKind,
    TopicPriority,
    TopicStatus,
)
from hiha_agent_chat.schemas.cli import MessageOut, MessageView, TopicOut, TopicView
from hiha_agent_chat.textsafe import has_control
from hiha_agent_chat.tokens import estimate_tokens

DEFAULT_HOLD = timedelta(hours=1)  # реальное значение приходит из настроек через core.message
_LOAD = (selectinload(Message.recipients), selectinload(Message.attachments))


# --- темы ---


def create_topic(
    title: str,
    opened_by: str,
    priority: TopicPriority = TopicPriority.NORMAL,
    session_id: int | None = None,
) -> int:
    if not title.strip():
        raise Invalid("Topic title must not be empty")
    if has_control(title):
        raise Invalid("Topic title must be a single line without control characters")
    with SyncSessionFactory.begin() as db:
        if db.get(Agent, opened_by) is None:
            raise NotFound(f"Agent {opened_by!r} not found")
        session = db.get(AgentSession, session_id) if session_id else None
        topic = Topic(
            title=title,
            opened_by=opened_by,
            priority=priority,
            attended=bool(session and session.attended),
        )
        db.add(topic)
        db.flush()
        return topic.id


def _own_topic(db, topic_id: int, by: str) -> Topic:
    """Тема, которую вправе менять роль `by`: только та, что её открыла."""
    topic = db.get(Topic, topic_id)
    if topic is None:
        raise NotFound(f"Topic {topic_id} not found")
    if by != topic.opened_by:
        raise Forbidden("Only the agent that opened the topic can change it")
    return topic


def set_status(topic_id: int, status: TopicStatus, by: str) -> None:
    """Меняет статус темы. Правило: меняет только роль, открывшая тему."""
    try:
        status = TopicStatus(status)
    except ValueError:
        raise Invalid(f"Unknown topic status {status!r}") from None
    with SyncSessionFactory.begin() as db:
        topic = _own_topic(db, topic_id, by)
        topic.status = status
        topic.closed_at = utcnow() if status in TOPIC_FINAL_STATUSES else None
        if status not in TOPIC_FINAL_STATUSES:
            topic.closing_message_id = None  # открыли снова: прежний итог уже не итог


def close_topic(topic_id: int) -> None:
    """Закрытие оператором (CLI, монитор): он не участник темы, правило автора его не касается."""
    with SyncSessionFactory.begin() as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            raise NotFound(f"Topic {topic_id} not found")
        if topic.status not in TOPIC_FINAL_STATUSES:
            topic.status = TopicStatus.CLOSED
            topic.closed_at = utcnow()


def close_with_summary(
    session_id: int, topic_id: int, text_msg: str, status: TopicStatus, per_role: int = 0
) -> int:
    """Автор закрывает тему письмом-итогом: письмо и статус в одной транзакции.

    Никого не уведомляет: письма закрытой темы не раздаются, поэтому всё, что в ней ждало, закрыто
    само. Участники записываются получателями-слушателями — для журнала. Возвращает id итога.
    """
    _check_text(text_msg)
    with SyncSessionFactory.begin() as db:
        _write_lock(db, session_id)
        sender = _live_session(db, session_id, utcnow())
        topic = _own_topic(db, topic_id, sender.agent_id)
        if topic.status in TOPIC_FINAL_STATUSES:
            done = db.get(Message, topic.closing_message_id or 0)
            if done and done.sender_session_id == session_id and done.text_msg == text_msg:
                return done.id  # повтор запроса
            raise TopicClosed(f"Topic {topic_id} is {topic.status}")
        _need_seat(db, topic_id, sender, utcnow(), per_role)  # итог пишет тот, кто тему вёл
        roles = set(db.scalars(select(Message.sender_id).where(Message.topic_id == topic_id)))
        roles.update(
            db.scalars(
                select(Recipient.agent_id)
                .join(Message, Message.id == Recipient.message_id)
                .where(Message.topic_id == topic_id)
            )
        )
        roles.discard(sender.agent_id)
        msg = Message(
            topic_id=topic_id,
            sender_id=sender.agent_id,
            sender_session_id=session_id,
            text_msg=text_msg,
            tokens=estimate_tokens(text_msg),
            recipients=[Recipient(agent_id=r, need_answer=False) for r in sorted(roles)],
        )
        db.add(msg)
        db.flush()
        topic.status = status
        topic.closed_at = utcnow()
        topic.closing_message_id = msg.id
        return msg.id


def dropped_questions(topic_id: int) -> list[tuple[int, str]]:
    """Вопросы завершённой темы, которые адресат так и не взял: [(письмо, роль)]. Только читает.

    Закрытие их снимает, и адресат о них не узнает. Взятое, но неотвеченное сюда не входит:
    его прочли. У активной темы список пуст.
    """
    q = (
        select(Recipient.message_id, Recipient.agent_id)
        .join(Message, Message.id == Recipient.message_id)
        .join(Topic, Topic.id == Message.topic_id)
        .where(
            Message.topic_id == topic_id,
            Topic.status.in_(TOPIC_FINAL_STATUSES),
            Recipient.need_answer,
            Recipient.read_at.is_(None),
        )
        .order_by(Recipient.message_id, Recipient.agent_id)
    )
    with SyncSessionFactory() as db:
        return [(mid, role) for mid, role in db.execute(q)]


def set_priority(topic_id: int, priority: TopicPriority, by: str) -> None:
    try:
        priority = TopicPriority(priority)
    except ValueError:
        raise Invalid(f"Unknown topic priority {priority!r}") from None
    with SyncSessionFactory.begin() as db:
        _own_topic(db, topic_id, by).priority = priority


def get_topic(topic_id: int, sessions=SyncSessionFactory) -> TopicOut:
    with sessions() as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            raise NotFound(f"Topic {topic_id} not found")
        return TopicOut.model_validate(topic)


def get_message(message_id: int) -> MessageOut:
    with SyncSessionFactory() as db:
        msg = db.scalar(select(Message).where(Message.id == message_id).options(*_LOAD))
        if msg is None:
            raise NotFound(f"Message {message_id} not found")
        return MessageOut.model_validate(msg)


def topics(sessions=SyncSessionFactory) -> list[TopicOut]:
    """sessions — чья база: рабочая по умолчанию или архив (только чтение)."""
    with sessions() as db:
        return [
            TopicOut.model_validate(t) for t in db.scalars(select(Topic).order_by(Topic.id.desc()))
        ]


def topic_views(sessions=SyncSessionFactory) -> list[TopicView]:
    with sessions() as db:
        return [
            TopicView.model_validate(t) for t in db.scalars(select(Topic).order_by(Topic.id.desc()))
        ]


# --- письма ---


def _live_session(db, session_id: int, now: datetime) -> AgentSession:
    """Сессия, от имени которой можно работать: существует, не закрыта, lease не истёк."""
    session = db.get(AgentSession, session_id)
    if session is None:
        raise NotFound(f"Session {session_id} not found")
    if session.ended_at is not None or session.lease_expires_at <= now:
        raise SessionExpired(f"Session {session_id} is offline or its lease has expired")
    return session


def _check_text(text_msg: str) -> None:
    if not text_msg.strip():
        raise Invalid("Message text must not be empty")
    if "\x00" in text_msg:
        raise Invalid("Message text must not contain NUL characters")


def _seats(db, role: str, now: datetime, topic_id: int | None = None) -> dict[int, set[int]]:
    """Кто из живых сессий роли участвует в темах: {тема: {сессии}}.

    Участвует тот, кто писал в тему или за кем закреплено письмо, требующее ответа (слушание
    места не занимает). Всё выводится из писем, отдельно не хранится.
    """
    alive = list(
        db.scalars(
            select(AgentSession.id).where(
                AgentSession.agent_id == role,
                AgentSession.ended_at.is_(None),
                AgentSession.lease_expires_at > now,
            )
        )
    )
    wrote = select(Message.topic_id, Message.sender_session_id).where(
        Message.sender_session_id.in_(alive), Message.sender_id == role
    )
    holds = (
        select(Message.topic_id, Recipient.session_id)
        .join(Recipient, Recipient.message_id == Message.id)
        .where(Recipient.session_id.in_(alive), Recipient.need_answer)
    )
    if topic_id is not None:
        wrote, holds = (
            wrote.where(Message.topic_id == topic_id),
            holds.where(Message.topic_id == topic_id),
        )
    seats: dict[int, set[int]] = defaultdict(set)
    for tid, sid in [*db.execute(wrote.distinct()), *db.execute(holds.distinct())]:
        seats[tid].add(sid)
    return seats


def _taken(db, role: str, me: int, now: datetime, per_role: int) -> list[int]:
    """Темы, где все места моей роли заняты другими сессиями (0 — мест не считаем)."""
    if not per_role:
        return []
    others = select(AgentSession.id).where(
        AgentSession.agent_id == role,
        AgentSession.id != me,
        AgentSession.ended_at.is_(None),
        AgentSession.lease_expires_at > now,
    )
    if db.scalar(others.limit(1)) is None:  # других живых сессий роли нет: занимать места некому
        return []
    return [t for t, who in _seats(db, role, now).items() if me not in who and len(who) >= per_role]


def _need_seat(db, topic_id: int, session: AgentSession, now: datetime, per_role: int) -> None:
    if not per_role:
        return
    who = _seats(db, session.agent_id, now, topic_id).get(topic_id, set())
    if session.id not in who and len(who) >= per_role:
        others = ", ".join(f"#{s}" for s in sorted(who))
        raise TopicSeat(
            f"Topic {topic_id} is already handled by session {others} of role "
            f"{session.agent_id!r}: leave it to that session"
        )


def _write_lock(db, session_id: int) -> None:
    """Первым делом пустая запись: SQLite берёт замок писателя, и проверки ниже (лимит, повтор)
    видят состояние, которое никто не поменяет до конца транзакции."""
    db.execute(
        update(AgentSession)
        .where(AgentSession.id == session_id)
        .values(last_activity_at=AgentSession.last_activity_at)
        .execution_options(synchronize_session=False)
    )


def _repeated(db, topic_id: int, session_id: int, text_msg: str, reply_to, roles, targets):
    """id письма, если это то же самое, что эта сессия уже написала последним в теме.

    Так выглядит повтор запроса после потерянного ответа. Появилось в теме что-то ещё —
    такой же текст снова считается новым письмом.
    """
    last = db.scalar(
        select(Message)
        .where(Message.topic_id == topic_id)
        .order_by(Message.id.desc())
        .limit(1)
        .options(*_LOAD)
    )
    if (
        last is not None
        and last.sender_session_id == session_id
        and last.text_msg == text_msg
        and last.reply_to == reply_to
        and {(r.agent_id, r.need_answer) for r in last.recipients} == roles
        and sorted(a.target for a in last.attachments) == sorted(targets)
    ):
        return last.id
    return None


def send(session_id: int, to: Sequence[str], text_msg: str, **kwargs) -> int:
    """Письмо от сессии, см. send_checked. Возвращает id письма."""
    return send_checked(session_id, to, text_msg, **kwargs)[0]


def send_checked(
    session_id: int,
    to: Sequence[str],
    text_msg: str,
    *,
    topic_id: int | None = None,
    reply_to: int | None = None,
    files: Sequence[str] = (),
    links: Sequence[str] = (),
    to_sessions: Sequence[int] = (),
    limit: int = 0,
    dedupe: bool = False,
    listeners: Sequence[str] = (),
    per_role: int = 0,
) -> tuple[int, bool]:
    """Письмо от сессии. `to` — роли (письмо берёт любая их сессия), `to_sessions` — «дать задачу»:
    письмо сразу закреплено за этими сессиями (read_at появится, когда они получат его через inbox).
    Новой цепочке нужен topic_id, ответу — reply_to. Ответ роли, чья сессия задала вопрос и жива,
    закрепляется за этой сессией: у неё контекст разговора.

    `listeners` — роли, которые получают письмо, но отвечать не должны.
    Возвращает (id письма, повтор ли это). dedupe — не создавать копию при повторе запроса.
    """
    to = list(dict.fromkeys(to))  # повторы убираем, порядок сохраняем
    to_sessions = list(dict.fromkeys(to_sessions))
    listeners = list(dict.fromkeys(listeners))
    if not to and not to_sessions and not listeners:
        raise Invalid("A message needs at least one recipient")
    if set(listeners) & set(to):
        raise Invalid("A role cannot be both a recipient and a listener")
    _check_text(text_msg)
    with SyncSessionFactory.begin() as db:
        _write_lock(db, session_id)
        now = utcnow()
        sender = _live_session(db, session_id, now)
        assigned = [_live_session(db, sid, now) for sid in to_sessions]
        roles = [s.agent_id for s in assigned]
        if len(set(roles)) < len(roles) or set(roles) & (set(to) | set(listeners)):
            raise Invalid(
                "A message can go to one session per role, and not to the same role twice"
            )
        missing = [a for a in [*to, *listeners] if db.get(Agent, a) is None]
        if missing:
            raise NotFound("Unknown recipient(s): " + ", ".join(missing))
        parent = None
        if reply_to is not None:
            parent = db.get(Message, reply_to)
            if parent is None:
                raise NotFound(f"Message {reply_to} not found")
            if topic_id not in (None, parent.topic_id):
                raise Invalid("topic_id does not match the topic of reply_to")
            topic_id = parent.topic_id
        if topic_id is None:
            raise Invalid("topic_id or reply_to is required")
        topic = db.get(Topic, topic_id)
        if topic is None:
            raise NotFound(f"Topic {topic_id} not found")
        if dedupe:
            targets = [*files, *links]
            wanted = {(a, True) for a in [*to, *roles]} | {(a, False) for a in listeners}
            found = _repeated(db, topic_id, session_id, text_msg, reply_to, wanted, targets)
            if found is not None:
                return found, True
        if topic.status in TOPIC_FINAL_STATUSES:
            raise TopicClosed(f"Topic {topic_id} is {topic.status}")
        _need_seat(db, topic_id, sender, now, per_role)
        for target in assigned:  # вторую сессию роли задачей в ту же тему не посадить
            _need_seat(db, topic_id, target, now, per_role)
        if limit and sender.agent_id != topic.opened_by:
            in_topic = db.scalar(select(func.count(Message.id)).where(Message.topic_id == topic_id))
            if in_topic >= limit:
                raise TopicLimit(
                    f"Topic {topic_id} reached the limit of {limit} messages; "
                    "only the agent that opened it can write the conclusion"
                )
        asker = _asker(db, parent, session_id, now)
        if asker is not None and asker.agent_id in to:
            to.remove(asker.agent_id)
            assigned.append(asker)
        msg = Message(
            topic_id=topic_id,
            reply_to=reply_to,
            sender_id=sender.agent_id,
            sender_session_id=session_id,
            text_msg=text_msg,
            tokens=estimate_tokens(text_msg),
            recipients=[Recipient(agent_id=a) for a in to]
            + [Recipient(agent_id=s.agent_id, session_id=s.id) for s in assigned]
            + [Recipient(agent_id=a, need_answer=False) for a in listeners],
            attachments=[Attachment(kind=AttachmentKind.FILE, target=f) for f in files]
            + [Attachment(kind=AttachmentKind.WEB, target=u) for u in links],
        )
        db.add(msg)
        db.flush()
        return msg.id, False


def _asker(db, parent: Message | None, me: int, now: datetime) -> AgentSession | None:
    """Живая сессия, написавшая письмо, на которое отвечают (не моя)."""
    if parent is None or parent.sender_session_id == me:
        return None
    session = db.get(AgentSession, parent.sender_session_id)
    if session.ended_at is not None or session.lease_expires_at <= now:
        return None  # её нет: ответ достанется любой сессии роли
    return session


def remove_recipient(message_id: int, role: str, by: str) -> None:
    """Отправитель убирает получателя, пока тот не взял письмо. Только роль отправителя."""
    with SyncSessionFactory.begin() as db:
        msg = db.get(Message, message_id)
        if msg is None:
            raise NotFound(f"Message {message_id} not found")
        if msg.sender_id != by:
            raise Forbidden("Only the sender's role can remove a recipient")
        rec = db.get(Recipient, (message_id, role))
        if rec is None:
            raise NotFound(f"Message {message_id} has no recipient {role!r}")
        if rec.read_at is not None:  # назначенное, но не полученное отозвать можно
            raise Conflict(f"Message {message_id} is already taken by session {rec.session_id}")
        db.delete(rec)


def add_recipient(
    message_id: int, role: str, by: str, session_id: int, listener: bool = False
) -> None:
    """Ещё один получатель у опубликованного письма: сам текст не меняется. Только роль отправителя."""
    with SyncSessionFactory.begin() as db:
        _write_lock(db, session_id)
        msg = db.get(Message, message_id)
        if msg is None:
            raise NotFound(f"Message {message_id} not found")
        if msg.sender_id != by:
            raise Forbidden("Only the sender's role can add a recipient")
        topic = db.get(Topic, msg.topic_id)
        if topic.status in TOPIC_FINAL_STATUSES:
            raise TopicClosed(f"Topic {topic.id} is {topic.status}")
        if db.get(Agent, role) is None:
            raise NotFound("Unknown recipient(s): " + role)
        if db.get(Recipient, (message_id, role)) is not None:
            raise Conflict(f"{role!r} is already a recipient of message {message_id}")
        db.add(Recipient(message_id=message_id, agent_id=role, need_answer=not listener))


def _wrote_after_claim(*extra):
    """Держатель писал в тему письма после того, как взял его. Коррелируется с Recipient и Message."""
    mine = aliased(Message)
    conditions = [
        mine.topic_id == Message.topic_id,
        mine.sender_session_id == Recipient.session_id,
        mine.created_at >= Recipient.read_at,
    ]
    conditions += [extra_condition(mine) for extra_condition in extra]
    return select(mine.id).where(*conditions).correlate(Recipient, Message).exists()


def _answered():
    """Отвечено ли взятое письмо.

    Просьбу закрывает только письмо тому, кто просил: ответ на неё (`reply_to`) или письмо его роли
    в той же теме. Вопрос третьему её не закрывает. Ответ на моё же письмо ничего от меня не
    требует: он закрыт, как только взят. Иначе сессия, прочитав ответ и не найдя, что написать,
    до часа не получала бы новую почту.
    """
    to_asker = aliased(Recipient)
    parent = aliased(Message)

    def reaches_asker(mine):
        return or_(
            mine.reply_to == Message.id,
            select(to_asker.message_id)
            .where(to_asker.message_id == mine.id, to_asker.agent_id == Message.sender_id)
            .correlate(mine, Message)
            .exists(),
        )

    reply_to_me = (
        select(parent.id)
        .where(parent.id == Message.reply_to, parent.sender_id == Recipient.agent_id)
        .correlate(Recipient, Message)
        .exists()
    )
    return or_(_wrote_after_claim(reaches_asker), and_(Recipient.read_at.is_not(None), reply_to_me))


def _deferred():
    """Взято, в тему после этого писали, но не спросившему: долг остаётся, но сессию не занимает."""
    return and_(Recipient.read_at.is_not(None), _wrote_after_claim(), ~_answered())


def _waiting(
    role: str, me: int, now: datetime, hold: timedelta, limit: int = 0, taken: Sequence[int] = ()
):
    """Письма роли, которые сессия `me` должна обработать: свои, свободные или брошенные.

    Назначенное, но ещё не выданное через inbox письмо имеет read_at = NULL: ответы в теме его не
    закрывают и срок удержания для него не идёт. Другой сессии оно достанется, только если
    назначенная закрыта или её lease истёк.

    - своё: Recipient.session_id == me и срок удержания `hold` ещё не вышел;
    - свободное: session_id пуст;
    - брошенное: письмо ДРУГОЙ сессии, которая закрыта, у которой истёк lease, которая держит
      письмо дольше `hold` или за `hold` так и не взяла назначенное ей (процесс жив и подтверждает
      это, а агент в нём не работает). Своё просроченное письмо сессии не возвращается ни как
      своё, ни как брошенное: иначе она и перехватившая его сессия считали бы письмо своим
      одновременно.
    И во всех случаях письмо ещё не отвечено (см. _answered).
    Тема, набравшая `limit` писем (0 — без лимита), раздаёт вопросы только открывшей её роли: ей
    подводить итог, и пришедшие ответы она должна увидеть. Остальные писать уже не могут, поэтому
    цикл обрывается и никто не остаётся с письмом, на которое нельзя ответить. Письма слушателям
    ответа не требуют и доходят и из полной темы.
    Тема должна быть активной; письма слушателям доходят и из закрытой. `taken` — темы, где места
    роли заняты (см. _taken): их письма мне не идут, кроме слушательских и тех, что за `hold`
    никто не взял или держатель не обработал.
    """
    owner = aliased(AgentSession)
    # без IS NOT NULL сравнение с NULL дало бы NULL, и ~held_too_long отбросил бы письмо
    held_too_long = and_(Recipient.read_at.is_not(None), Recipient.read_at <= now - hold)
    # письмо ждёт дольше hold, и его никто не взял: назначенная сессия или сессия, ведущая тему,
    # может быть живым процессом без агента, и её heartbeat держал бы письмо вечно
    never_taken = and_(Recipient.read_at.is_(None), Message.created_at <= now - hold)
    abandoned = and_(
        Recipient.session_id != me,
        or_(
            owner.ended_at.is_not(None),
            owner.lease_expires_at <= now,
            held_too_long,
            never_taken,
        ),
    )
    query = (
        select(Recipient, Message)
        .join(Message, Message.id == Recipient.message_id)
        .join(Topic, Topic.id == Message.topic_id)
        .outerjoin(owner, owner.id == Recipient.session_id)
        .where(
            Recipient.agent_id == role,
            or_(
                and_(Recipient.session_id == me, ~held_too_long),
                # своё письмо роли отправителю не возвращается: оно для других её сессий
                and_(
                    Message.sender_session_id != me,
                    or_(Recipient.session_id.is_(None), abandoned),
                ),
            ),
            # слушательское письмо доходит и после закрытия темы; итог темы не рассылается
            or_(
                Topic.status.in_(TOPIC_ACTIVE_STATUSES),
                and_(
                    ~Recipient.need_answer,
                    Topic.status.in_(TOPIC_FINAL_STATUSES),
                    Message.id != func.coalesce(Topic.closing_message_id, 0),
                ),
            ),
            ~_answered(),
            # слушатель получил письмо — с ним всё: не держит его и не отдаёт другим
            or_(Recipient.need_answer, Recipient.read_at.is_(None)),
        )
    )
    if taken:
        query = query.where(
            or_(
                Message.topic_id.not_in(taken),
                ~Recipient.need_answer,
                and_(Recipient.session_id != me, held_too_long),
                never_taken,
            )
        )
    if limit:
        other = aliased(Message)
        # «есть ли в теме письмо номер limit» стоит O(limit); count(*) пересчитывал бы всю тему
        # для каждого письма
        last = select(other.id).where(other.topic_id == Message.topic_id).offset(limit - 1).limit(1)
        query = query.where(or_(Topic.opened_by == role, ~Recipient.need_answer, ~last.exists()))
    return query


def inbox(
    session_id: int,
    topic_id: int | None = None,
    hold: timedelta = DEFAULT_HOLD,
    limit: int = 0,
    per_role: int = 0,
) -> MessageOut | None:
    """Одно письмо для сессии (FIFO) или None.

    Сначала письма, уже закреплённые за сессией, потом самое старое свободное или брошенное.
    Взятое письмо закрепляется за сессией (session_id, read_at = момент взятия).
    """
    now = utcnow()
    with SyncSessionFactory.begin() as db:
        _write_lock(db, session_id)  # две сессии роли не должны занять одно место в теме разом
        role = _live_session(db, session_id, now).agent_id
        taken = _taken(db, role, session_id, now, per_role)
        mine = Recipient.session_id == session_id
        # начатое, затем назначенное мне, затем остальные; внутри группы super раньше, потом FIFO
        # отложенное (спросил третьего) идёт последним: иначе ответ на этот вопрос не получить
        mine_first = case(
            (and_(mine, _deferred()), 3),
            (and_(mine, Recipient.read_at.is_not(None)), 0),
            (mine, 1),
            else_=2,
        )
        urgent_first = case((Topic.priority == TopicPriority.SUPER, 0), else_=1)
        q = (
            _waiting(role, session_id, now, hold, limit, taken)
            .order_by(mine_first, urgent_first, Message.id)
            .limit(1)
        )
        if topic_id is not None:
            q = q.where(Message.topic_id == topic_id)
        for _ in range(3):  # конкурент мог забрать письмо между выбором и закреплением
            row = db.execute(q).first()
            if row is None:
                return None
            rec, msg = row
            if rec.session_id != session_id:
                claimed = db.execute(
                    update(Recipient)
                    .where(
                        Recipient.message_id == rec.message_id,
                        Recipient.agent_id == role,
                        Recipient.session_id.is_(None)
                        if rec.session_id is None
                        else Recipient.session_id == rec.session_id,
                    )
                    .values(session_id=session_id, read_at=now)
                    .execution_options(synchronize_session=False)
                ).rowcount
                if not claimed:
                    log.warning(
                        "Claim of message %s lost to another session, retrying", rec.message_id
                    )
                    db.expire_all()
                    continue
            elif rec.read_at is None:  # назначенное письмо получено впервые
                rec.read_at = now
                db.flush()
            return MessageOut.model_validate(
                db.scalar(
                    select(Message)
                    .where(Message.id == msg.id)
                    .options(*_LOAD)
                    .execution_options(
                        populate_existing=True
                    )  # после UPDATE строки в сессии устарели
                )
            )
        log.warning("Session %s could not claim a message after retries", session_id)
        return None


def holds_claim(
    session_id: int, hold: timedelta = DEFAULT_HOLD, limit: int = 0, per_role: int = 0
) -> bool:
    """Занята ли сессия: она получила письмо и ещё не ответила. Назначенное, но не полученное
    письмо занятой не делает, иначе wait и callback о нём бы не сообщали."""
    now = utcnow()
    with SyncSessionFactory() as db:
        role = _live_session(db, session_id, now).agent_id
        taken = _taken(db, role, session_id, now, per_role)
        q = (
            _waiting(role, session_id, now, hold, limit, taken)
            .where(
                Recipient.session_id == session_id,
                Recipient.read_at.is_not(None),
                ~_deferred(),
            )
            .limit(1)
        )
        return db.execute(q).first() is not None


def pending(
    session_id: int, hold: timedelta = DEFAULT_HOLD, limit: int = 0, per_role: int = 0
) -> dict[int, int]:
    """Сколько писем ждёт сессию по темам: {topic_id: количество}. Ничего не закрепляет."""
    queue = queue_state(session_id, hold, limit, per_role)
    return {topic_id: count for topic_id, (count, _) in queue.items()}


def queue_state(
    session_id: int, hold: timedelta = DEFAULT_HOLD, limit: int = 0, per_role: int = 0
) -> dict[int, tuple[int, int]]:
    """Очередь сессии по темам: {topic_id: (писем ждёт, id самого нового из них)}. Без отложенных.

    Одного счётчика мало, чтобы отличить новое письмо от прежнего: «одно ждёт» бывает до и
    после ответа. Ничего не закрепляет.
    """
    now = utcnow()
    with SyncSessionFactory() as db:
        role = _live_session(db, session_id, now).agent_id
        taken = _taken(db, role, session_id, now, per_role)
        # своё отложенное письмо новостью не считаем: сессия о нём знает, а inbox вернёт его, когда
        # другой почты не будет. Иначе wait сообщал бы «ждёт 1» о письме, на которое пока не ответить
        q = _waiting(role, session_id, now, hold, limit, taken).where(
            or_(Recipient.session_id.is_(None), Recipient.session_id != session_id, ~_deferred())
        )
        rows = db.execute(q).all()
    queue: dict[int, tuple[int, int]] = {}
    for _, msg in rows:
        count, newest = queue.get(msg.topic_id, (0, 0))
        queue[msg.topic_id] = (count + 1, max(newest, msg.id))
    return queue


def full_topics(topic_ids: Sequence[int], limit: int) -> set[int]:
    """Какие из тем набрали `limit` писем (0 — без лимита)."""
    if not limit:
        return set()
    full: set[int] = set()
    with SyncSessionFactory() as db:
        for start in range(0, len(topic_ids), 500):  # у SQLite есть предел параметров запроса
            full.update(
                db.scalars(
                    select(Message.topic_id)
                    .where(Message.topic_id.in_(topic_ids[start : start + 500]))
                    .group_by(Message.topic_id)
                    .having(func.count(Message.id) >= limit)
                )
            )
    return full


def unread_fyi(role: str) -> list[dict]:
    """Невзятые письма роли «к сведению» по темам, закрытые темы тоже. Только читает."""
    q = (
        select(Message.topic_id, func.count(Message.id))
        .join(Recipient, Recipient.message_id == Message.id)
        .join(Topic, Topic.id == Message.topic_id)
        .where(
            Recipient.agent_id == role,
            ~Recipient.need_answer,
            Recipient.read_at.is_(None),
            Topic.status.in_([*TOPIC_ACTIVE_STATUSES, *TOPIC_FINAL_STATUSES]),
            Message.id != func.coalesce(Topic.closing_message_id, 0),
        )
        .group_by(Message.topic_id)
        .order_by(Message.topic_id)
    )
    with SyncSessionFactory() as db:
        return [{"topic_id": t, "count": n} for t, n in db.execute(q)]


def role_topics(
    role: str, limit: int, message_limit: int = 0, own_session: int | None = None
) -> tuple[int, list[dict]]:
    """Активные темы роли: (сколько всего, первые `limit`). Только читает.

    Тема относится к роли, если роль её открыла, писала в неё или была получателем (слушателем
    тоже). Сначала super, затем по свежести последнего письма.

    `waiting` считает только то, что `inbox` действительно отдаст: тема, набравшая
    `message_limit` писем, вопросы раздаёт лишь открывшей роли, а своё письмо роли не
    возвращается написавшей его сессии (`own_session` — единственная живая сессия роли).
    """
    wrote = select(Message.id).where(Message.topic_id == Topic.id, Message.sender_id == role)
    got = (
        select(Recipient.message_id)
        .join(Message, Message.id == Recipient.message_id)
        .where(Message.topic_id == Topic.id, Recipient.agent_id == role)
    )
    mine = and_(
        Topic.status.in_(TOPIC_ACTIVE_STATUSES),
        or_(Topic.opened_by == role, wrote.exists(), got.exists()),
    )
    last = select(func.max(Message.id)).where(Message.topic_id == Topic.id).scalar_subquery()
    with SyncSessionFactory() as db:
        total = db.scalar(select(func.count(Topic.id)).where(mine))
        rows = db.execute(
            select(Topic, last)
            .where(mine)
            .order_by(
                case((Topic.priority == TopicPriority.SUPER, 0), else_=1),
                func.coalesce(last, 0).desc(),
                Topic.id.desc(),
            )
            .limit(limit)
        ).all()
        ids = [t.id for t, _ in rows]
        counts = dict(
            db.execute(
                select(Message.topic_id, func.count(Message.id))
                .where(Message.topic_id.in_(ids))
                .group_by(Message.topic_id)
            ).all()
        )
        lasts = {
            m.id: m
            for m in db.scalars(select(Message).where(Message.id.in_([i for _, i in rows if i])))
        }
        waiting = dict(
            db.execute(
                select(Message.topic_id, func.count(Recipient.message_id))
                .join(Recipient, Recipient.message_id == Message.id)
                .where(
                    Message.topic_id.in_(ids),
                    Recipient.agent_id == role,
                    Recipient.need_answer,
                    Recipient.read_at.is_(None),
                    Message.sender_session_id != (own_session or 0),
                )
                .group_by(Message.topic_id)
            ).all()
        )

        def deliverable(topic: Topic) -> int:
            full = message_limit and counts.get(topic.id, 0) >= message_limit
            return 0 if full and topic.opened_by != role else waiting.get(topic.id, 0)

        return total, [
            dict(
                id=t.id,
                title=t.title,
                status=t.status,
                priority=t.priority,
                opened_by=t.opened_by,
                messages=counts.get(t.id, 0),
                last_message_id=last_id,
                last_message_at=lasts[last_id].created_at if last_id else None,
                last_sender_id=lasts[last_id].sender_id if last_id else None,
                waiting=deliverable(t),
            )
            for t, last_id in rows
        ]


# --- просмотр ---


def _filtered(
    q,
    *,
    after_id: int | None = None,
    before_id: int | None = None,
    since: datetime | None = None,
    agent_id: str | None = None,
    topic_id: int | None = None,
):
    """Общие условия выборки писем для журнала и подсчёта токенов."""
    if after_id is not None:
        q = q.where(Message.id > after_id)
    if before_id is not None:
        q = q.where(Message.id < before_id)
    if since is not None:
        q = q.where(Message.created_at >= since)
    if topic_id is not None:
        q = q.where(Message.topic_id == topic_id)
    if agent_id is not None:  # и отправленные, и полученные
        q = q.where(
            or_(
                Message.sender_id == agent_id,
                Message.recipients.any(Recipient.agent_id == agent_id),
            )
        )
    return q


def fetch(*, limit: int | None = None, sessions=SyncSessionFactory, **filters) -> list[MessageOut]:
    """Лог для CLI и монитора, от старых к новым. filters: см. _filtered."""
    q = _filtered(select(Message).options(*_LOAD), **filters)
    with sessions() as db:
        rows = db.scalars(q.order_by(Message.id.desc()).limit(limit)).all()
        return [MessageOut.model_validate(m) for m in reversed(rows)]


def fetch_views(
    *, limit: int | None = None, sessions=SyncSessionFactory, **filters
) -> list[MessageView]:
    """Тот же журнал с пометками для человека: один дополнительный запрос на всю выборку."""
    messages = fetch(limit=limit, sessions=sessions, **filters)
    involved = {m.sender_session_id for m in messages}
    involved |= {r.session_id for m in messages for r in m.recipients if r.session_id}
    ids = sorted(involved)
    attended: set[int] = set()
    with sessions() as db:
        for start in range(0, len(ids), 500):  # у SQLite есть предел параметров запроса
            attended.update(
                db.scalars(
                    select(AgentSession.id).where(
                        AgentSession.id.in_(ids[start : start + 500]), AgentSession.attended
                    )
                )
            )
    topic_ids = sorted({m.topic_id for m in messages})
    done: set[tuple[int, str]] = set()  # (письмо, роль): взято и отвечено
    topic_state: dict[int, tuple[str, int | None, str]] = {}
    reply_ids = sorted({m.reply_to for m in messages if m.reply_to})
    asked: dict[int, str] = {}  # письмо, на которое отвечают -> чьё оно
    with sessions() as db:
        for start in range(0, len(topic_ids), 500):
            chunk = topic_ids[start : start + 500]
            for tid, status, closing, opener in db.execute(
                select(Topic.id, Topic.status, Topic.closing_message_id, Topic.opened_by).where(
                    Topic.id.in_(chunk)
                )
            ):
                topic_state[tid] = (status, closing, opener)
        message_ids = [m.id for m in messages]
        for start in range(0, len(message_ids), 500):
            done.update(
                db.execute(
                    select(Recipient.message_id, Recipient.agent_id)
                    .join(Message, Message.id == Recipient.message_id)
                    .where(Message.id.in_(message_ids[start : start + 500]), _answered())
                ).all()
            )
        for start in range(0, len(reply_ids), 500):
            chunk = reply_ids[start : start + 500]
            rows = db.execute(select(Message.id, Message.sender_id).where(Message.id.in_(chunk)))
            asked.update((mid, sender) for mid, sender in rows)

    def unanswered(m: MessageOut) -> frozenset[str]:
        # ответ, вернувшийся автору темы, ответа не требует: автор закроет тему итогом
        opener = topic_state[m.topic_id][2]
        answered_to = opener if asked.get(m.reply_to) == opener else None
        return frozenset(
            r.agent_id
            for r in m.recipients
            if r.need_answer and r.agent_id != answered_to and (m.id, r.agent_id) not in done
        )

    return [
        MessageView(
            **dict(m),
            attended=m.sender_session_id in attended,
            attended_sessions=frozenset(r.session_id for r in m.recipients) & attended,
            waiting=unanswered(m),
            closed=topic_state[m.topic_id][0] in TOPIC_FINAL_STATUSES,
            summary=topic_state[m.topic_id][1] == m.id,
        )
        for m in messages
    ]


def seats(topic_id: int, role: str) -> set[int]:
    """Живые сессии роли, участвующие в теме."""
    with SyncSessionFactory() as db:
        return _seats(db, role, utcnow(), topic_id).get(topic_id, set())


def token_stats(sessions=SyncSessionFactory, **filters) -> tuple[int, int]:
    """(сумма токенов, число писем) по тем же фильтрам, что и у журнала."""
    q = _filtered(
        select(func.coalesce(func.sum(Message.tokens), 0), func.count(Message.id)), **filters
    )
    with sessions() as db:
        total, count = db.execute(q).one()
        return int(total), int(count)
