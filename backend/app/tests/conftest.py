import asyncio
import os
import sys
import tempfile
from pathlib import Path
from typing import AsyncGenerator

# Add project root directory to path to resolve backend imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent))

import pytest
import httpx
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.pool import NullPool

# Support optional PostgreSQL integration testing via TEST_DATABASE_URL while
# keeping fast SQLite as the zero-config default for local unit tests.
custom_test_db_url = os.environ.get("TEST_DATABASE_URL", "").strip()
test_db_path: str | None = None

if custom_test_db_url:
    if custom_test_db_url.startswith("postgresql://"):
        custom_test_db_url = custom_test_db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    effective_db_url = custom_test_db_url
else:
    test_db_path = os.path.join(tempfile.gettempdir(), "darkrai_test.db")
    if os.path.exists(test_db_path):
        try:
            os.remove(test_db_path)
        except Exception:
            pass
    effective_db_url = f"sqlite+aiosqlite:///{test_db_path}"

os.environ["DATABASE_URL"] = effective_db_url
os.environ["APP_ENV"] = "testing"
os.environ["GITHUB_WEBHOOK_SECRET"] = "darkrai_test_global_secret"

from backend.app.main import app
from backend.app.api.deps import get_db
from backend.app.core.config import settings
from backend.app.models import Base
import backend.app.db.session as db_session_module

# Point settings and global session maker to test database
settings.DATABASE_URL = effective_db_url
settings.GITHUB_WEBHOOK_SECRET = "darkrai_test_global_secret"

engine_kwargs = {"echo": False}
if effective_db_url.startswith("postgresql"):
    # NullPool prevents cross-loop asyncpg connection reuse errors with function-scoped pytest-asyncio loops
    engine_kwargs["poolclass"] = NullPool

test_engine = create_async_engine(settings.DATABASE_URL, **engine_kwargs)
test_session_maker = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)
db_session_module.engine = test_engine
db_session_module.async_session_maker = test_session_maker


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def _init_tables():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        await test_engine.dispose()

    loop.run_until_complete(_init_tables())
    yield

    async def _cleanup():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await test_engine.dispose()

    loop.run_until_complete(_cleanup())
    loop.close()
    if test_db_path and os.path.exists(test_db_path):
        try:
            os.remove(test_db_path)
        except Exception:
            pass


@pytest.fixture(scope="function")
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with test_session_maker() as session:
        yield session


@pytest.fixture(scope="function")
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def _get_test_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_test_db

    transport = httpx.ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()
