"""Per-user conversation history: tables, data layer and sources storage.

Chainlit keeps threads, steps and elements through a "data layer". This file
gives it a database (SQLite for a local run, Postgres in Docker) and the tables
it expects. Which conversations a user sees is decided by Chainlit from the
logged-in user: a thread belongs to the user who started it.

Everything is TEXT except the booleans and the indent: SQLite and Postgres then
take the same statements, and Chainlit already json-encodes and decodes the
metadata columns itself.
"""

import base64
import json
from datetime import datetime, timezone
from typing import Any

from chainlit.data.sql_alchemy import SQLAlchemyDataLayer
from chainlit.data.storage_clients.base import BaseStorageClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SCHEMA_NAME = "ui"  # Postgres only: keeps these tables apart from the API's own

TABLES = (
    """CREATE TABLE IF NOT EXISTS users (
        "id" TEXT PRIMARY KEY,
        "identifier" TEXT NOT NULL UNIQUE,
        "metadata" TEXT NOT NULL,
        "createdAt" TEXT)""",
    """CREATE TABLE IF NOT EXISTS threads (
        "id" TEXT PRIMARY KEY,
        "createdAt" TEXT,
        "name" TEXT,
        "userId" TEXT,
        "userIdentifier" TEXT,
        "tags" TEXT,
        "metadata" TEXT)""",
    """CREATE TABLE IF NOT EXISTS steps (
        "id" TEXT PRIMARY KEY,
        "name" TEXT NOT NULL,
        "type" TEXT NOT NULL,
        "threadId" TEXT NOT NULL,
        "parentId" TEXT,
        "command" TEXT,
        "modes" TEXT,
        "streaming" BOOLEAN NOT NULL DEFAULT FALSE,
        "waitForAnswer" BOOLEAN,
        "isError" BOOLEAN,
        "metadata" TEXT,
        "tags" TEXT,
        "input" TEXT,
        "output" TEXT,
        "createdAt" TEXT,
        "start" TEXT,
        "end" TEXT,
        "generation" TEXT,
        "showInput" TEXT,
        "defaultOpen" BOOLEAN,
        "autoCollapse" BOOLEAN,
        "language" TEXT,
        "icon" TEXT,
        "indent" INTEGER)""",
    """CREATE TABLE IF NOT EXISTS elements (
        "id" TEXT PRIMARY KEY,
        "threadId" TEXT,
        "type" TEXT,
        "chainlitKey" TEXT,
        "url" TEXT,
        "objectKey" TEXT,
        "name" TEXT NOT NULL,
        "display" TEXT,
        "size" TEXT,
        "language" TEXT,
        "page" INTEGER,
        "autoPlay" BOOLEAN,
        "playerConfig" TEXT,
        "forId" TEXT,
        "mime" TEXT,
        "props" TEXT)""",
    """CREATE TABLE IF NOT EXISTS feedbacks (
        "id" TEXT PRIMARY KEY,
        "forId" TEXT NOT NULL,
        "threadId" TEXT,
        "value" INTEGER NOT NULL,
        "comment" TEXT)""",
    'CREATE INDEX IF NOT EXISTS threads_user ON threads ("userId")',
    'CREATE INDEX IF NOT EXISTS steps_thread ON steps ("threadId")',
    'CREATE INDEX IF NOT EXISTS elements_thread ON elements ("threadId")',
)


def async_url(url: str) -> str:
    """The URL with an async driver, for the common ways of writing it."""
    for plain, driver in (
        ("sqlite:", "sqlite+aiosqlite:"),
        ("postgresql:", "postgresql+asyncpg:"),
        ("postgres:", "postgresql+asyncpg:"),
    ):
        if url.startswith(plain):
            return driver + url[len(plain):]
    if url.startswith(("sqlite+aiosqlite:", "postgresql+asyncpg:")):
        return url
    raise ValueError("HISTORY_DATABASE_URL must be a sqlite or postgresql URL")


def _connect_args(url: str) -> dict[str, Any]:
    return {"server_settings": {"search_path": SCHEMA_NAME}} if url.startswith("postgresql") else {}


async def create_schema(url: str) -> None:
    """Create the tables that are missing. Safe to run on every start."""
    url = async_url(url)
    engine = create_async_engine(url, connect_args=_connect_args(url))
    try:
        async with engine.begin() as connection:
            if url.startswith("postgresql"):
                await connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA_NAME}"))
            for statement in TABLES:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


class InlineStorage(BaseStorageClient):
    """Keeps an element's content inside its own row, as a data: URL.

    Chainlit only saves elements when a storage client exists. The sources table
    is a few hundred bytes, so there is no need for S3 or a file server: the
    browser reads the content straight from the URL stored in the row.

    When a thread is loaded, Chainlit replaces each element's stored URL with
    whatever `get_read_url` returns, so that method reads the row back.
    """

    def __init__(self):
        self._data_layer: SQLAlchemyDataLayer | None = None

    def attach(self, data_layer: SQLAlchemyDataLayer) -> None:
        self._data_layer = data_layer

    async def upload_file(self, object_key, data, mime="application/octet-stream", overwrite=True, content_disposition=None):
        raw = data.encode() if isinstance(data, str) else data
        return {"object_key": object_key, "url": f"data:{mime};base64,{base64.b64encode(raw).decode()}"}

    async def delete_file(self, object_key):
        return True

    async def get_read_url(self, object_key):
        if self._data_layer is None:
            return ""
        rows = await self._data_layer.execute_sql(
            'SELECT "url" FROM elements WHERE "objectKey" = :key', {"key": object_key}
        )
        return rows[0]["url"] if isinstance(rows, list) and rows else ""

    async def close(self):
        return None


class UtcDataLayer(SQLAlchemyDataLayer):
    async def execute_sql(self, query, parameters):
        # Chainlit passes a step's picker selection (`modes`) as a dict, and the
        # column is text: without this, a question asked with filters is not saved.
        if isinstance(parameters.get("modes"), dict):
            parameters = {**parameters, "modes": json.dumps(parameters["modes"])}
        return await super().execute_sql(query=query, parameters=parameters)

    async def get_current_timestamp(self) -> str:
        # Chainlit writes local time followed by "Z", which shifts every thread by the
        # UTC offset and files evening conversations under the wrong day.
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


def build_data_layer(url: str) -> SQLAlchemyDataLayer:
    url = async_url(url)
    storage = InlineStorage()
    layer = UtcDataLayer(conninfo=url, connect_args=_connect_args(url), storage_provider=storage)
    storage.attach(layer)
    return layer
