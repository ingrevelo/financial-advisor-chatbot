"""
Tests for the conversation history the API keeps per session (api/app/history.py) and passes
to the pipeline on every question (contract B, "History").

    pytest api/tests/test_chat_history.py
"""

import asyncio
from contextlib import asynccontextmanager

import httpx

from app.history import ChatHistory, PgChatHistory
from app.pipeline import ConversationTurn, Done, RagError, Sources, Token
from main import app


def turn(n: int) -> ConversationTurn:
    return ConversationTurn(question=f"q{n}", answer=f"a{n}")


# ---- ChatHistory ------------------------------------------------------------


def test_an_unknown_session_has_no_turns():
    assert asyncio.run(ChatHistory(max_turns=5).turns("u1", "s1")) == ()


def test_turns_come_back_oldest_first_and_only_the_last_ones_are_kept():
    async def scenario():
        history = ChatHistory(max_turns=2)
        for n in (1, 2, 3):
            await history.add("u1", "s1", turn(n))
        return await history.turns("u1", "s1")

    assert asyncio.run(scenario()) == (turn(2), turn(3))


def test_two_users_with_the_same_session_id_do_not_share_turns():
    async def scenario():
        history = ChatHistory(max_turns=5)
        await history.add("u1", "s1", turn(1))
        await history.add(None, "s1", turn(2))
        return (
            await history.turns("u1", "s1"),
            await history.turns("u2", "s1"),
            await history.turns(None, "s1"),
        )

    assert asyncio.run(scenario()) == ((turn(1),), (), (turn(2),))


def test_zero_max_turns_keeps_nothing():
    async def scenario():
        history = ChatHistory(max_turns=0)
        await history.add("u1", "s1", turn(1))
        return await history.turns("u1", "s1")

    assert asyncio.run(scenario()) == ()


def test_the_least_recently_used_session_is_dropped_first():
    async def scenario():
        history = ChatHistory(max_turns=5, max_sessions=2)
        await history.add("u1", "a", turn(1))
        await history.add("u1", "b", turn(2))
        await history.turns("u1", "a")  # reading "a" makes "b" the oldest
        await history.add("u1", "c", turn(3))
        return (
            await history.turns("u1", "b"),
            await history.turns("u1", "a"),
            await history.turns("u1", "c"),
        )

    assert asyncio.run(scenario()) == ((), (turn(1),), (turn(3),))


# ---- PgChatHistory ----------------------------------------------------------


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    async def fetchall(self):
        return self.rows


class FakeConnection:
    """Records each statement; answers a SELECT with `rows`; raises `error` if set."""

    def __init__(self, rows=(), error=None):
        self.rows = list(rows)
        self.error = error
        self.statements: list[tuple[str, tuple | None]] = []

    async def execute(self, query, params=None):
        if self.error is not None:
            raise self.error
        self.statements.append((" ".join(query.split()), params))
        return FakeCursor(self.rows if query.lstrip().upper().startswith("SELECT") else [])


class FakePool:
    def __init__(self, conn):
        self.conn = conn
        self.closed = False

    @asynccontextmanager
    async def connection(self):
        yield self.conn

    async def close(self):
        self.closed = True


def pg(conn, max_turns=5):
    return PgChatHistory(FakePool(conn), max_turns=max_turns)


def sql_of(conn, verb):
    return [(text, params) for text, params in conn.statements if text.upper().startswith(verb)]


def test_pg_creates_its_table_once_before_the_first_use():
    conn = FakeConnection()
    history = pg(conn)

    async def scenario():
        await history.turns("u1", "s1")
        await history.turns("u1", "s1")

    asyncio.run(scenario())

    assert len(sql_of(conn, "CREATE TABLE")) == 1
    assert "rag.chat_turns" in sql_of(conn, "CREATE TABLE")[0][0]


def test_pg_returns_the_stored_turns_oldest_first():
    conn = FakeConnection(rows=[("q1", "a1"), ("q2", "a2")])

    result = asyncio.run(pg(conn).turns("u1", "s1"))

    assert result == (turn(1), turn(2))
    [(text, params)] = sql_of(conn, "SELECT")
    assert params == ("u1", "s1", 5)
    assert "ORDER BY id DESC" in text and "LIMIT" in text


def test_pg_stores_a_user_less_session_under_an_empty_user():
    conn = FakeConnection()

    asyncio.run(pg(conn).add(None, "s1", turn(1)))

    [(_, params)] = sql_of(conn, "INSERT")
    assert params == ("", "s1", "q1", "a1")


def test_pg_with_zero_turns_does_not_touch_the_database():
    conn = FakeConnection()
    history = pg(conn, max_turns=0)

    async def scenario():
        await history.add("u1", "s1", turn(1))
        return await history.turns("u1", "s1")

    assert asyncio.run(scenario()) == ()
    assert conn.statements == []


def test_pg_keeps_working_from_memory_when_the_database_fails(caplog):
    conn = FakeConnection(error=OSError("database down"))
    history = pg(conn)

    async def scenario():
        await history.add("u1", "s1", turn(1))
        return await history.turns("u1", "s1")

    with caplog.at_level("WARNING"):
        result = asyncio.run(scenario())

    assert result == (turn(1),)
    assert "database down" in caplog.text


def test_pg_close_closes_the_pool():
    pool = FakePool(FakeConnection())

    asyncio.run(PgChatHistory(pool, max_turns=5).aclose())

    assert pool.closed


# ---- the routes -------------------------------------------------------------


class Recorder:
    """A pipeline that answers `a<N>` to its N-th question and remembers what it was sent."""

    def __init__(self, fail_on: int | None = None):
        self.seen: list[tuple[str, tuple]] = []
        self.fail_on = fail_on

    async def stream_answer(self, question, history, filters=None):
        self.seen.append((question, tuple(history)))
        number = len(self.seen)
        yield Sources(sources=())
        yield Token(f"a{number}")
        if number == self.fail_on:
            raise RagError("llm_error", "The model failed.")
        yield Done(answer_type="grounded")


def run(monkeypatch, pipeline, *requests, history=None):
    monkeypatch.setattr(app.state, "pipeline", pipeline, raising=False)
    monkeypatch.setattr(app.state, "history", history or ChatHistory(max_turns=5), raising=False)
    codes = []

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            async with asyncio.timeout(5):
                for question, session in requests:
                    reply = await client.post(
                        "/chat/sync", json={"question": question, "session_id": session}
                    )
                    codes.append(reply.status_code)

    asyncio.run(main())
    return codes


def test_the_second_question_of_a_session_carries_the_first_turn(monkeypatch):
    pipeline = Recorder()

    run(monkeypatch, pipeline, ("q1", "s1"), ("q2", "s1"), ("q3", "s1"))

    assert [history for _, history in pipeline.seen] == [
        (),
        (ConversationTurn("q1", "a1"),),
        (ConversationTurn("q1", "a1"), ConversationTurn("q2", "a2")),
    ]


def test_another_session_starts_without_history(monkeypatch):
    pipeline = Recorder()

    run(monkeypatch, pipeline, ("q1", "s1"), ("q2", "s2"))

    assert pipeline.seen[1] == ("q2", ())


def test_a_turn_that_failed_is_not_part_of_the_conversation(monkeypatch):
    pipeline = Recorder(fail_on=1)

    codes = run(monkeypatch, pipeline, ("q1", "s1"), ("q2", "s1"))

    assert codes[0] != 200
    assert pipeline.seen[1] == ("q2", ())


def test_without_a_store_the_pipeline_gets_no_history(monkeypatch):
    pipeline = Recorder()
    monkeypatch.delattr(app.state, "history", raising=False)
    monkeypatch.setattr(app.state, "pipeline", pipeline, raising=False)

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            for question in ("q1", "q2"):
                await client.post("/chat/sync", json={"question": question, "session_id": "s1"})

    asyncio.run(main())

    assert [history for _, history in pipeline.seen] == [(), ()]


def test_history_turns_zero_turns_it_off(monkeypatch):
    pipeline = Recorder()

    run(monkeypatch, pipeline, ("q1", "s1"), ("q2", "s1"), history=ChatHistory(max_turns=0))

    assert pipeline.seen[1] == ("q2", ())
