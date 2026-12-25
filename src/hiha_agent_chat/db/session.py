from sqlalchemy.orm import sessionmaker

from .engine import sync_engine

SyncSessionFactory = sessionmaker(
    bind=sync_engine,
    expire_on_commit=False,
)
