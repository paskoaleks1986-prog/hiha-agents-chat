import pytest

from hiha_agent_chat.cli import main


@pytest.fixture
def run(monkeypatch, capsys):
    def _run(*argv: str) -> str:
        monkeypatch.setattr("sys.argv", ["hiha_agent_chat", *argv])
        main()
        return capsys.readouterr().out

    return _run


def test_registry_commands(db, run):
    run("agent", "add", "dev", "--role", "developer", "--cwd", "/p")
    run("session", "start", "dev", "--pid", "7")
    run("session", "start", "dev")  # второй инстанс того же агента
    assert run("session", "list", "--online").count("online") == 2

    assert "offline" in run("session", "stop", "1")
    assert run("session", "list", "--online").count("#") == 1
    assert run("session", "list").count("#") == 2  # история остаётся

    with pytest.raises(SystemExit, match="offline"):
        run("session", "heartbeat", "1")
    with pytest.raises(SystemExit, match="not found"):
        run("agent", "show", "nope")


def test_log_and_unknown_args(db, run):
    assert "Писем нет" in run("log", "-n", "3")
    with pytest.raises(SystemExit):
        run("db", "check", "--bad")
