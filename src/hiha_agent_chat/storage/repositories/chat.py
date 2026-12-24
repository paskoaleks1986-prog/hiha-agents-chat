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


def close_topic(topic_id: int) -> None:
    """Закрытие оператором (CLI, монитор): он не участник темы, правило автора его не касается."""
    with SyncSessionFactory.begin() as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            raise NotFound(f"Topic {topic_id} not found")
        if topic.status not in TOPIC_FINAL_STATUSES:
            topic.status = TopicStatus.CLOSED
            topic.closed_at = utcnow()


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


def send(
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
) -> int:
    """Письмо от сессии. `to` — роли (письмо берёт любая их сессия), `to_sessions` — «дать задачу»:
    письмо сразу закреплено за этими сессиями (read_at появится, когда они получат его через inbox). Новой цепочке нужен topic_id, ответу — reply_to."""
    to = list(dict.fromkeys(to))  # повторы убираем, порядок сохраняем
    to_sessions = list(dict.fromkeys(to_sessions))
    if not to and not to_sessions:
        raise Invalid("A message needs at least one recipient")
    if not text_msg.strip():
        raise Invalid("Message text must not be empty")
    with SyncSessionFactory.begin() as db:
        now = utcnow()
        sender = _live_session(db, session_id, now)
        assigned = [_live_session(db, sid, now) for sid in to_sessions]
        roles = [s.agent_id for s in assigned]
        if len(set(roles)) < len(roles) or set(roles) & set(to):
            raise Invalid(
                "A message can go to one session per role, and not to the same role twice"
            )
        missing = [a for a in to if db.get(Agent, a) is None]
        if missing:
            raise NotFound("Unknown recipient(s): " + ", ".join(missing))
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
        if topic.status in TOPIC_FINAL_STATUSES:
            raise TopicClosed(f"Topic {topic_id} is {topic.status}")
        if limit and sender.agent_id != topic.opened_by:
            in_topic = db.scalar(select(func.count(Message.id)).where(Message.topic_id == topic_id))
            if in_topic >= limit:
                raise TopicLimit(
                    f"Topic {topic_id} reached the limit of {limit} messages; "
                    "only the agent that opened it can write the conclusion"
                )
        msg = Message(
            topic_id=topic_id,
            reply_to=reply_to,
            sender_id=sender.agent_id,
            sender_session_id=session_id,
            text_msg=text_msg,
            tokens=estimate_tokens(text_msg),
            recipients=[Recipient(agent_id=a) for a in to]
            + [Recipient(agent_id=s.agent_id, session_id=s.id) for s in assigned],
            attachments=[Attachment(kind=AttachmentKind.FILE, target=f) for f in files]
            + [Attachment(kind=AttachmentKind.WEB, target=u) for u in links],
        )
        db.add(msg)
        db.flush()
        return msg.id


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
        if rec.session_id is not None:
            raise Conflict(f"Message {message_id} is already taken by session {rec.session_id}")
        db.delete(rec)


def _waiting(role: str, me: int, now: datetime, hold: timedelta, limit: int = 0):
    """Письма роли, которые сессия `me` должна обработать: свои, свободные или брошенные.

    Назначенное, но ещё не выданное через inbox письмо имеет read_at = NULL: ответы в теме его не
    закрывают и срок удержания для него не идёт. Другой сессии оно достанется, только если
    назначенная закрыта или её lease истёк.

    - своё: Recipient.session_id == me и срок удержания `hold` ещё не вышел;
    - свободное: session_id пуст;
    - брошенное: письмо ДРУГОЙ сессии, которая закрыта, у которой истёк lease или которая держит
      письмо дольше `hold`. Своё просроченное письмо сессии не возвращается ни как своё, ни как
      брошенное: иначе она и перехватившая его сессия считали бы письмо своим одновременно.
    Тема, набравшая `limit` писем (0 — без лимита), не раздаётся вовсе: так цикл обрывается и
    никто не остаётся с письмом, на которое нельзя ответить.
    и во всех случаях владелец ещё не ответил в этой теме после того, как взял письмо.
    Тема должна быть активной.
    """
    owner = aliased(AgentSession)
    reply = aliased(Message)
    answered = (
        select(reply.id)
        .where(
            reply.topic_id == Message.topic_id,
            reply.sender_session_id == Recipient.session_id,
            reply.created_at >= Recipient.read_at,  # ответ после того, как письмо взято
        )
        .exists()
    )
    # без IS NOT NULL сравнение с NULL дало бы NULL, и ~held_too_long отбросил бы письмо
    held_too_long = and_(Recipient.read_at.is_not(None), Recipient.read_at <= now - hold)
    abandoned = and_(
        Recipient.session_id != me,
        or_(owner.ended_at.is_not(None), owner.lease_expires_at <= now, held_too_long),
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
                Recipient.session_id.is_(None),
                abandoned,
            ),
            Topic.status.in_(TOPIC_ACTIVE_STATUSES),
            ~answered,
        )
    )
    if limit:
        other = aliased(Message)
        # «есть ли в теме письмо номер limit» стоит O(limit); count(*) пересчитывал бы всю тему
        # для каждого письма
        last = select(other.id).where(other.topic_id == Message.topic_id).offset(limit - 1).limit(1)
        query = query.where(~last.exists())
    return query


def inbox(
    session_id: int, topic_id: int | None = None, hold: timedelta = DEFAULT_HOLD, limit: int = 0
) -> MessageOut | None:
    """Одно письмо для сессии (FIFO) или None.

    Сначала письма, уже закреплённые за сессией, потом самое старое свободное или брошенное.
    Взятое письмо закрепляется за сессией (session_id, read_at = момент взятия).
    """
    now = utcnow()
    with SyncSessionFactory.begin() as db:
        role = _live_session(db, session_id, now).agent_id
        mine = Recipient.session_id == session_id
        # начатое, затем назначенное мне, затем остальные; внутри группы super раньше, потом FIFO
        mine_first = case((and_(mine, Recipient.read_at.is_not(None)), 0), (mine, 1), else_=2)
        urgent_first = case((Topic.priority == TopicPriority.SUPER, 0), else_=1)
        q = (
            _waiting(role, session_id, now, hold, limit)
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


def holds_claim(session_id: int, hold: timedelta = DEFAULT_HOLD, limit: int = 0) -> bool:
    """Занята ли сессия: она получила письмо и ещё не ответила. Назначенное, но не полученное
    письмо занятой не делает, иначе wait и callback о нём бы не сообщали."""
    now = utcnow()
    with SyncSessionFactory() as db:
        role = _live_session(db, session_id, now).agent_id
        q = (
            _waiting(role, session_id, now, hold, limit)
            .where(Recipient.session_id == session_id, Recipient.read_at.is_not(None))
            .limit(1)
        )
        return db.execute(q).first() is not None


def pending(session_id: int, hold: timedelta = DEFAULT_HOLD, limit: int = 0) -> dict[int, int]:
    """Сколько писем ждёт сессию по темам: {topic_id: количество}. Ничего не закрепляет."""
    now = utcnow()
    with SyncSessionFactory() as db:
        role = _live_session(db, session_id, now).agent_id
        rows = db.execute(_waiting(role, session_id, now, hold, limit)).all()
    counts: dict[int, int] = defaultdict(int)
    for _, msg in rows:
        counts[msg.topic_id] += 1
    return dict(counts)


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
    return [
        MessageView(
            **dict(m),
            attended=m.sender_session_id in attended,
            attended_sessions=frozenset(r.session_id for r in m.recipients) & attended,
        )
        for m in messages
    ]


def token_stats(sessions=SyncSessionFactory, **filters) -> tuple[int, int]:
    """(сумма токенов, число писем) по тем же фильтрам, что и у журнала."""
    q = _filtered(
        select(func.coalesce(func.sum(Message.tokens), 0), func.count(Message.id)), **filters
    )
    with sessions() as db:
        total, count = db.execute(q).one()
        return int(total), int(count)
