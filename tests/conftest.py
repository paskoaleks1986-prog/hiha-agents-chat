import os
import tempfile
from pathlib import Path

# Должно выполниться ДО импорта hiha_agent_chat: движки создаются при импорте.
_TMP = Path(tempfile.mkdtemp(prefix="hiha_test_"))
os.environ["HIHA_STORAGE__PATH"] = str(_TMP / "sub" / "test.db")
