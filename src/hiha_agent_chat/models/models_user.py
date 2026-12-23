from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class User(Base):
    __tablename__ = "users"

    login: Mapped[str] = mapped_column(primary_key=True)
    password: Mapped[bytes]  # соль + scrypt-хеш, не сам пароль
