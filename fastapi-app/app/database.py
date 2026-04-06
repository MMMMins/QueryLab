from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.config import (
    DATABASE_URL, QUERYLAB_MODE, POOL_SIZE,
    POOL_MAX_OVERFLOW, POOL_RECYCLE, POOL_PRE_PING, POOL_TIMEOUT,
)

engine = create_async_engine(
    DATABASE_URL,
    echo=(QUERYLAB_MODE == "debug"),
    pool_size=POOL_SIZE,
    max_overflow=POOL_MAX_OVERFLOW,
    pool_recycle=POOL_RECYCLE,
    pool_pre_ping=POOL_PRE_PING,
    pool_timeout=POOL_TIMEOUT,
)

async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db():
    async with async_session() as session:
        yield session
