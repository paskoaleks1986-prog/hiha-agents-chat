from hiha_agent_chat.config.schema import AppSettings


def test_default_settings() -> None:
    settings = AppSettings()

    assert settings.server.host == "127.0.0.1"
    assert settings.server.port == 8765
