"""
Configures the core database engine, session management, and declarative base
for the SQLAlchemy ORM, optimized for an async production environment.
"""

import logging
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import QueuePool

from app.core.config import settings

#  To enable SQL query logging for debugging, controlled by an environment variable.
logging.basicConfig()
logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO if settings.SQL_ECHO else logging.WARNING)


#  The engine is configured with a connection pool for performance and resilience.
engine = create_async_engine(
    settings.database_url,
    future=True,
    echo=settings.SQL_ECHO,
    pool_size=3,           # Steady: low for local
    max_overflow=7,        # Burst: total 10/worker
    pool_timeout=15,       # Fail fast (new)
    pool_recycle=1800,     # 30min (more aggressive)
    pool_pre_ping=True,
    pool_reset_on_return=True,  # Hard reset returned conns (new)
    connect_args={
        "server_settings": {"application_name": "asset_management_backend"},
        "timeout": 20,
    }
)

#  The session factory is configured with expire_on_commit=False,
# which is critical for preventing errors in async applications.
AsyncSessionLocal = sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False
)


#  All database models must inherit from this Base to be mapped by the ORM.
Base = declarative_base()


#  This FastAPI dependency provides a managed, transactional session per request
# and ensures failed transactions are automatically rolled back.
async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
 