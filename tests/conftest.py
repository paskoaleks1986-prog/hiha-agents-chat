import os
import tempfile
from pathlib import Path

# Должно выполниться ДО импорта hiha_agent_chat: движки создаются при импорте.
_TMP = Path(tempfile.mkdtemp(prefix="hiha_test_"))
os.environ["HIHA_STORAGE__PATH"] = str(_TMP / "sub" / "test.db")
os.environ["HIHA_SERVER__REQUIRE_TOKEN"] = "false"  # токены проверяет отдельный тест test_auth


import pytest  # noqa: E402


@pytest.fixture
def db():
    """Чистая БД с миграциями на время теста."""
    from hiha_agent_chat.db.init import drop_db, init_db

    drop_db()
    init_db()
    yield
    drop_db()
