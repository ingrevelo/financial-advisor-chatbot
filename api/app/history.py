"""
The conversation history the API keeps for each session (contract B, "History").

The UI sends only the question and a `session_id`. Contract B says the pipeline receives the
previous finished turns of the conversation, so the API remembers them here and passes the
last `HISTORY_TURNS` of the session with each question. Without them a follow-up such as
"and its net sales?" reaches the pipeline with no company to refer to.

Two stores share the same two methods:

- `ChatHistory` lives in the memory of the process. A restart starts every conversation again.
  Mock mode and the tests use it.
- `PgChatHistory` writes each turn to `rag.chat_turns`, in the same Postgres the retriever
  reads, so a restart or a second API process keeps the conversations. Real mode uses it. If
  the database fails, it logs the error and keeps answering from its copy in memory.

The key is the user and the session, so two people who send the same `session_id` never read
each other's turns.

Owner: API role.
"""

import logging
from collections import OrderedDict

import psycopg
from psycopg_pool import AsyncConnectionPool

from app.pipeline import ConversationTurn

logger = logging.getLogger(__name__)

# The history must never hold an answer back: after this long without a connection, it
# goes on from memory.
POOL_TIMEOUT_S = 2.0

# Sessions kept at once in memory. A turn is a few KB, so this is a few tens of MB at most.
DEFAULT_MAX_SESSIONS = 1000

_CREATE_SCHEMA = "CREATE SCHEMA IF NOT EXISTS rag"
_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS rag.chat_turns (
    id         BIGSERIAL PRIMARY KEY,
    username   TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL,
    question   TEXT NOT NULL,
    answer     TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""
_CREATE_INDEX = """
CREATE INDEX IF NOT EXISTS chat_turns_session_idx ON rag.chat_turns (username, session_id, id)
"""
# The last `limit` turns of one session, put back in chronological order.
_SELECT_TURNS = """
SELECT question, answer FROM (
    SELECT id, question, answer FROM rag.chat_turns
    WHERE username = %s AND session_id = %s
    ORDER BY id DESC LIMIT %s
) AS last_turns ORDER BY id
"""
_INSERT_TURN = "INSERT INTO rag.chat_turns (username, session_id, question, answer) VALUES (%s, %s, %s, %s)"


class ChatHistory:
    """The last `max_turns` finished turns of each (user, session), in memory."""

    def __init__(self, max_turns: int, max_sessions: int = DEFAULT_MAX_SESSIONS) -> None:
        self._max_turns = max_turns
        self._max_sessions = max_sessions
        self._sessions: OrderedDict[tuple[str | None, str], tuple[ConversationTurn, ...]] = (
            OrderedDict()
        )

    async def turns(self, user: str | None, session_id: str) -> tuple[ConversationTurn, ...]:
        """The turns of the session, oldest first; reading it makes it the most recent."""
        key = (user, session_id)
        if key not in self._sessions:
            return ()
        self._sessions.move_to_end(key)
        return self._sessions[key]

    async def add(self, user: str | None, session_id: str, turn: ConversationTurn) -> None:
        """Append a finished turn, keeping only the last `max_turns` of the session."""
        if self._max_turns <= 0:
            return
        key = (user, session_id)
        kept = (*self._sessions.get(key, ()), turn)[-self._max_turns :]
        self._sessions[key] = kept
        self._sessions.move_to_end(key)
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)

    async def aclose(self) -> None:
        """Nothing to close: it is the same call `PgChatHistory` has."""


class PgChatHistory:
    """Every finished turn in `rag.chat_turns`; the last `max_turns` of a session are read back."""

    def __init__(self, pool: AsyncConnectionPool, max_turns: int) -> None:
        self._pool = pool
        self._max_turns = max_turns
        self._ready = False
        self._memory = ChatHistory(max_turns)

    async def turns(self, user: str | None, session_id: str) -> tuple[ConversationTurn, ...]:
        """The turns of the session, oldest first."""
        if self._max_turns <= 0:
            return ()
        try:
            async with self._pool.connection() as conn:
                await self._ensure_table(conn)
                cursor = await conn.execute(
                    _SELECT_TURNS, (user or "", session_id, self._max_turns)
                )
                rows = await cursor.fetchall()
        except (psycopg.Error, OSError) as error:
            logger.warning("Chat history unavailable, using the copy in memory: %s", error)
            return await self._memory.turns(user, session_id)
        return tuple(ConversationTurn(question, answer) for question, answer in rows)

    async def add(self, user: str | None, session_id: str, turn: ConversationTurn) -> None:
        """Store a finished turn."""
        if self._max_turns <= 0:
            return
        await self._memory.add(user, session_id, turn)
        try:
            async with self._pool.connection() as conn:
                await self._ensure_table(conn)
                await conn.execute(_INSERT_TURN, (user or "", session_id, turn.question, turn.answer))
        except (psycopg.Error, OSError) as error:
            logger.warning("A chat turn was not saved to the database: %s", error)

    async def aclose(self) -> None:
        await self._pool.close()

    async def _ensure_table(self, conn) -> None:
        if self._ready:
            return
        await conn.execute(_CREATE_SCHEMA)
        await conn.execute(_CREATE_TABLE)
        await conn.execute(_CREATE_INDEX)
        self._ready = True


async def open_pg_history(database_url: str, max_turns: int) -> PgChatHistory:
    """A `PgChatHistory` with its own small pool. The pool connects in the background."""
    pool = AsyncConnectionPool(database_url, open=False, min_size=1, max_size=3, timeout=POOL_TIMEOUT_S)
    await pool.open()
    return PgChatHistory(pool, max_turns)
