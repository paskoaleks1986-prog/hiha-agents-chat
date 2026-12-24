import hashlib
import hmac
import os

from hiha_agent_chat.db import SyncSessionFactory
from hiha_agent_chat.models import User

SALT_LEN = 16


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def add_user(login: str, password: str) -> None:
    """Создаёт пользователя или меняет ему пароль. В БД лежит соль + scrypt-хеш."""
    salt = os.urandom(SALT_LEN)
    with SyncSessionFactory.begin() as db:
        db.merge(User(login=login, password=salt + _scrypt(password, salt)))


def check_password(login: str, password: str) -> bool:
    with SyncSessionFactory() as db:
        user = db.get(User, login)
    if user is None:
        # хеш считаем и для неизвестного логина: по времени ответа его не отличить от неверного пароля
        _scrypt(password, bytes(SALT_LEN))
        return False
    salt, digest = user.password[:SALT_LEN], user.password[SALT_LEN:]
    return hmac.compare_digest(_scrypt(password, salt), digest)
