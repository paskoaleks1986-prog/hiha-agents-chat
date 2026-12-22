import sqlite3
from contextlib import closing
from datetime import date, datetime

from hiha_agent_chat.core.cli.msglog import Message, run

DB = "handoff.db"


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id   TEXT NOT NULL,
            text_msg   TEXT NOT NULL,
            date       TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    return con


def add(agent_id: str, text_msg: str) -> int | None:
    now = datetime.now()
    with closing(connect()) as con, con:
        cur = con.execute(
            "INSERT INTO messages (agent_id, text_msg, date, created_at) "
            "VALUES (?, ?, ?, ?)",
            (agent_id, text_msg, now.date().isoformat(),
             now.isoformat(sep=" ", timespec="seconds")),
        )
        return cur.lastrowid


def fetch(*, limit=None, after_id=None, since=None, agent_id=None) -> list[Message]:
    where, params = [], []
    if after_id is not None:
        where.append("id > ?")
        params.append(after_id)
    if since is not None:
        where.append("created_at >= ?")
        params.append(since.isoformat(sep=" ", timespec="seconds"))
    if agent_id is not None:
        where.append("agent_id = ?")
        params.append(agent_id)

    sql = "SELECT id, agent_id, text_msg, date, created_at FROM messages"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(-1 if limit is None else limit)  # -1 в SQLite: без лимита

    with closing(connect()) as con:
        rows = con.execute(sql, params).fetchall()

    return [
        Message(
            id=r["id"],
            agent_id=r["agent_id"],
            text_msg=r["text_msg"],
            date=date.fromisoformat(r["date"]),
            created_at=datetime.fromisoformat(r["created_at"]),
        )
        for r in reversed(rows)  # наружу от старых к новым
    ]


if __name__ == "__main__":
    run(fetch)