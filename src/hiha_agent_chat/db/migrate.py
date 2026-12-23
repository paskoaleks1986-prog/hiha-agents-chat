from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "storage" / "migrations"


def _cfg() -> Config:
    cfg = Config()   # без ini-файла
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    return cfg


def upgrade(revision: str = "head") -> None:
    command.upgrade(_cfg(), revision)


def downgrade(revision: str = "-1") -> None:
    command.downgrade(_cfg(), revision)


def make_revision(message: str) -> None:
    command.revision(_cfg(), message=message, autogenerate=True)


def stamp(revision: str = "head") -> None:
    command.stamp(_cfg(), revision)


def check() -> None:
    command.check(_cfg())   # падает, если модели ушли вперёд миграций