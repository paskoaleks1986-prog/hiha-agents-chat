from sqlalchemy.ext.asyncio import async_sessionmaker  # type: ignore
from sqlalchemy.orm import sessionmaker  # type: ignore

from .engine import async_engine, sync_engine

SyncSessionFactory = sessionmaker(
    bind=sync_engine,
    expire_on_commit=False,
)

AsyncSessionFactory = async_sessionmaker(
    bind=async_engine,
    expire_on_commit=False,
)


# Для CLI & FastAPI
def get_sync_session():
    with SyncSessionFactory() as session:
        yield session


# Для FastAPI
async def get_async_session():
    async with AsyncSessionFactory() as session:
        yield session
