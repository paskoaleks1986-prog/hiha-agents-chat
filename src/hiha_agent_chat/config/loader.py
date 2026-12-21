import os
from pathlib import Path

import yaml

from hiha_agent_chat.config.schema import AppSettings


def load_settings(config_path: str | Path | None = None) -> AppSettings:
    # YAML config is optional for the first scaffold.
    data: dict = {}
    path = Path(config_path) if config_path else Path("config.yaml")
    if path.is_file():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded

    server = data.setdefault("server", {})
    if "HIHA_AGENT_CHAT_HOST" in os.environ:
        server["host"] = os.environ["HIHA_AGENT_CHAT_HOST"]
    if "HIHA_AGENT_CHAT_PORT" in os.environ:
        server["port"] = int(os.environ["HIHA_AGENT_CHAT_PORT"])

    return AppSettings.model_validate(data)
