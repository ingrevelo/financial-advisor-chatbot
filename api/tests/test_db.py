"""
Database connection and schema creation (API-7).

The tests that need Postgres run only when TEST_DATABASE_URL points to a server
where the user may create databases (CI sets it). Each one works in its own
throwaway database, so nothing existing is touched.
"""

import asyncio
import logging
import os
import uuid
from urllib.parse import urlsplit

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app import db
from app.settings import get_settings
from main import app

SERVER_URL = os.environ.get("TEST_DATABASE_URL")
needs_postgres = pytest.mark.skipif(not SERVER_URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture
def database_url():
    name = f"test_{uuid.uuid4().hex}"

    async def admin(statement: str) -> None:
        connection = await asyncpg.connect(SERVER_URL)
        try:
            await connection.execute(statement)
        finally:
            await connection.close()

    asyncio.run(admin(f"CREATE DATABASE {name}"))
    yield urlsplit(SERVER_URL)._replace(path=f"/{name}").geturl()
    asyncio.run(admin(f"DROP DATABASE {name} WITH (FORCE)"))


async def _api_schemas(pool) -> int:
    return await pool.fetchval(
        "SELECT count(*) FROM information_schema.schemata WHERE schema_name = 'api'"
    )


@needs_postgres
def test_connect_creates_the_api_schema(database_url):
    async def run():
        pool = await db.connect(database_url)
        try:
            assert await _api_schemas(pool) == 1
            # Unqualified names must not land in public, next to the vectors.
            assert await pool.fetchval("SELECT current_schema()") == "api"
        finally:
            await pool.close()

    asyncio.run(run())


@needs_postgres
def test_connect_again_keeps_the_existing_schema(database_url):
    async def run():
        first = await db.connect(database_url)
        await first.execute("CREATE TABLE api.kept (id int)")
        await first.close()
        second = await db.connect(database_url)
        try:
            assert await second.fetchval("SELECT count(*) FROM api.kept") == 0
        finally:
            await second.close()

    asyncio.run(run())


@needs_postgres
def test_api_starts_connected(monkeypatch, database_url):
    monkeypatch.setattr(get_settings(), "database_url", database_url)

    with TestClient(app):
        assert app.state.db is not None


@pytest.mark.parametrize(
    "url",
    ["postgresql://user:secret@127.0.0.1:1/app", "not-a-database-url"],
    ids=["unreachable", "malformed"],
)
def test_api_starts_and_says_why_when_there_is_no_database(monkeypatch, caplog, url):
    monkeypatch.setattr(get_settings(), "database_url", url)

    with caplog.at_level(logging.ERROR), TestClient(app) as client:
        assert client.get("/health").status_code == 200

    assert "Database not available" in caplog.text
    assert "DATABASE_URL" in caplog.text
    assert "secret" not in caplog.text
