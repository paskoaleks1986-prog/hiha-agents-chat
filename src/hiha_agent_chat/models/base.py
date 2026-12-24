from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase  # type: ignore

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """
    Зачем. SQLite не умеет менять ограничения через ALTER.
    Alembic пересобирает таблицу целиком и находит ограничение по имени.
    Безымянные ограничения он найти не может.
    С соглашением все PRIMARY KEY, UNIQUE и FOREIGN KEY получают имена автоматически
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
