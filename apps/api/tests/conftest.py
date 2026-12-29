from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Base, create_engine_and_sessionmaker, get_db
from app.core.storage import get_storage
from app.main import app


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> str:
        self.objects[key] = data
        return key

    async def get_bytes(self, key: str) -> bytes:
        return self.objects[key]

    async def delete_object(self, key: str) -> None:
        self.objects.pop(key, None)


@pytest.fixture
async def raw_client() -> AsyncGenerator[AsyncClient, None]:
    engine, session_factory = create_engine_and_sessionmaker("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    fake_storage = FakeStorage()

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_storage] = lambda: fake_storage

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
async def client(raw_client: AsyncClient) -> AsyncClient:
    reg = await raw_client.post(
        "/api/v1/auth/register",
        json={"email": "owner@jobpilot.local", "password": "strong-password-123"},
    )
    assert reg.status_code == 200
    token = reg.json()["access_token"]
    raw_client.headers["Authorization"] = f"Bearer {token}"
    return raw_client
