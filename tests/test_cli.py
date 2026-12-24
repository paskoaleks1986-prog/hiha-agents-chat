import pytest

from hiha_agent_chat.cli import main
from hiha_agent_chat.config import get_settings


@pytest.fixture
def run(monkeypatch, capsys):
    def _run(*argv: str) -> str:
        monkeypatch.setattr("sys.argv", ["hiha", *argv])
        main()
        return capsys.readouterr().out

    return _run


def test_registry_commands(db, run, capsys):
    run("agent", "add", "dev", "--role", "developer")
    run("session", "start", "dev", "--pid", "7")
    run("session", "start", "dev")  # второй инстанс того же агента
    assert run("session", "list", "--online").count("online") == 2

    assert "offline" in run("session", "stop", "1")
    assert run("session", "list", "--online").count("#") == 1
    assert run("session", "list").count("#") == 2  # история остаётся

    # ошибки: одна строка в stderr и код 1, без трейса
    for argv, text in (
        (("session", "heartbeat", "1"), "Error: Session 1 is offline"),
        (("agent", "show", "nope"), "Error: Agent 'nope' not found"),
    ):
        with pytest.raises(SystemExit) as e:
            run(*argv)
        assert e.value.code == 1
        err = capsys.readouterr().err
        assert err.startswith(text) and "Traceback" not in err


def test_log_and_unknown_args(db, run):
    assert "No messages" in run("log", "-n", "3")
    with pytest.raises(SystemExit):
        run("db", "check", "--bad")


def test_chat_commands(db, run, capsys):
    run("agent", "add", "dev", "--role", "developer")
    run("agent", "add", "tester", "--role", "tester")
    run("session", "start", "dev")
    run("session", "start", "tester")

    assert "Topic #1 opened" in run("topic", "open", "1", "Задача 12")
    assert "Message #1" in run("send", "1", "проверь модуль", "--to", "tester", "-t", "1")
    assert "topic #1: 1" in run("pending", "2")

    got = run("inbox", "2")  # письмо закрепилось за сессией 2 (tester)
    assert "проверь модуль" in got and "tester@2" in got
    assert "Message #2" in run("send", "2", "готово", "--to", "dev", "-r", "1")
    assert "No messages" in run("inbox", "2")

    with pytest.raises(SystemExit) as e:  # статус чужой темы
        run("topic", "status", "2", "1", "closed")
    assert e.value.code == 1 and "Error: Only the agent that opened" in capsys.readouterr().err
    assert "closed" in run("topic", "status", "1", "1", "closed")
    assert "Задача 12" in run("topic", "list")
    assert "in 2 messages" in run("tokens") and "in 0 messages" in run("tokens", "--agent", "ghost")


def test_log_of_one_topic_reads_in_order(db, run) -> None:
    run("agent", "add", "dev", "--role", "r")
    run("session", "start", "dev")
    run("topic", "open", "1", "первая")
    run("topic", "open", "1", "вторая")
    run("send", "1", "начало", "--to", "dev", "-t", "1")
    run("send", "1", "постороннее", "--to", "dev", "-t", "2")
    run("send", "1", "конец", "--to", "dev", "-t", "1")

    out = run("log", "-t", "1")
    assert "постороннее" not in out
    assert out.index("начало") < out.index("конец")
    everything = run("log")  # без темы по-прежнему новые сверху
    assert everything.index("конец") < everything.index("начало")


def test_database_commands_name_the_topics_that_leave(db, run, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(get_settings().storage, "archive_dir", tmp_path / "archive")
    run("agent", "add", "dev", "--role", "r")
    run("session", "start", "dev")
    run("topic", "open", "1", "старый вопрос")
    run("send", "1", "x", "--to", "dev", "-t", "1")
    assert "archived on the next run" in run("db", "topic", "close", "1")
    status = run("db", "status")
    assert "#1  старый вопрос" in status and "To be archived" in status
    assert "#1  старый вопрос" in run("db", "archive")
    assert "test-" in run("db", "archive", "list")
