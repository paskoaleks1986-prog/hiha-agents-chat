"""Общее для схем: чтение из ORM и время."""

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

from hiha_agent_chat.clock import as_utc

# в БД лежит naive UTC; в ответах API время всегда с tzinfo=UTC (в JSON «...Z»)
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]


# предел целого в SQLite: больший id в запросе дал бы OverflowError и 500 вместо понятной ошибки
MAX_ID = 2**63 - 1


class ReadModel(BaseModel):
    """Контракт чтения из БД: строится из ORM-объекта, неизменяемый."""

    model_config = ConfigDict(from_attributes=True, frozen=True)
