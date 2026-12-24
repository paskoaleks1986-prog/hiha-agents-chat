
## 1. Для локалки Вебинтерфейс особо не нужен. Поэтому основа это cli агент
Добавил код для CLI что бы можно было наблюдать за чатом в режиме онлайн

## 2. Прекинул логику в core/cli monitor, query распределим в репозитории
Установка зависимостей из toml фаила
pip install -e ".[dev]" 


Как проверить:
python -m build --wheel        # нужен пакет build
unzip -l dist/*.whl | grep templates
В списке должны быть три .html

hiha_agent_chat db create
hiha_agent_chat db check
hiha_agent_chat db drop        # спросит подтверждение
hiha_agent_chat db drop -y
hiha_agent_chat db             # покажет справку по группе

Из корня репозитория, с активированным .venv:
pytest                      # все тесты
pytest -v                   # с именами тестов
pytest tests/test_db.py     # только БД
pytest -k drop              # по имени
ruff check src tests        # линтер


- кли
- монитор
- апи
- mcp
- claude mcp
