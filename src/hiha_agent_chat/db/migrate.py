from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "storage" / "migrations"


def _cfg() -> Config:
    cfg = Config()  # без ini-файла
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    return cfg


def upgrade(revision: str = "head", db_path: Path | None = None) -> None:
    """db_path — обновить не рабочую базу, а этот файл."""
    cfg = _cfg()
    if db_path is not None:
        cfg.attributes["db_path"] = db_path
    command.upgrade(cfg, revision)


def head() -> str:
    return ScriptDirectory.from_config(_cfg()).get_current_head()


def is_known(revision: str) -> bool:
    return revision in {s.revision for s in ScriptDirectory.from_config(_cfg()).walk_revisions()}


def downgrade(revision: str = "-1") -> None:
    command.downgrade(_cfg(), revision)


def make_revision(message: str) -> None:
    command.revision(_cfg(), message=message, autogenerate=True)


def stamp(revision: str = "head") -> None:
    command.stamp(_cfg(), revision)


def check() -> None:
    command.check(_cfg())  # падает, если модели ушли вперёд миграций
