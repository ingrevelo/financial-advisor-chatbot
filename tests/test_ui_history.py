"""Per-user conversation history: the schema, the data layer on top of it, and the sources storage.

Runs on SQLite (aiosqlite), no server needed:

    pip install -r ui/requirements.txt pytest pytest-asyncio
    pytest tests/test_ui_history.py
"""

import asyncio
import base64
import json
import logging
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CHAINLIT_APP_ROOT", str(ROOT / "ui"))  # before chainlit is imported: it writes config there

import chainlit as cl  # noqa: E402


def _load_history():
    # Same reason as in test_ui.py: ui/ is a flat folder, so load the file by path.
    import importlib.util

    spec = importlib.util.spec_from_file_location("ui_history", ROOT / "ui" / "history.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ui_history"] = module
    spec.loader.exec_module(module)
    return module


history = _load_history()


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture
def url(tmp_path):
    return f"sqlite+aiosqlite:///{(tmp_path / 'history.db').as_posix()}"


async def open_layer(url):
    await history.create_schema(url)
    return history.build_data_layer(url)


async def save_question(layer, thread_id, user, question, answer):
    """The calls Chainlit makes for one exchange, minus the websocket queueing."""
    await layer.update_thread(thread_id=thread_id, user_id=user.id, name=question)
    create_step = layer.create_step.__wrapped__
    await create_step(layer, {"id": f"{thread_id}-q", "threadId": thread_id, "type": "user_message",
                              "name": "user", "output": question, "createdAt": "2026-12-10T10:00:00Z"})
    await create_step(layer, {"id": f"{thread_id}-a", "threadId": thread_id, "type": "assistant_message",
                              "name": "Assistant", "output": answer, "createdAt": "2026-12-10T10:00:05Z",
                              "metadata": {}, "streaming": False, "isError": False})


# ---- URLs --------------------------------------------------------------------


@pytest.mark.parametrize(
    "given, expected",
    [
        ("sqlite:///h.db", "sqlite+aiosqlite:///h.db"),
        ("sqlite+aiosqlite:///h.db", "sqlite+aiosqlite:///h.db"),
        ("postgresql://u:p@db:5432/fact", "postgresql+asyncpg://u:p@db:5432/fact"),
        ("postgres://u:p@db:5432/fact", "postgresql+asyncpg://u:p@db:5432/fact"),
        ("postgresql+asyncpg://u:p@db:5432/fact", "postgresql+asyncpg://u:p@db:5432/fact"),
    ],
)
def test_the_url_is_turned_into_its_async_form(given, expected):
    assert history.async_url(given) == expected


def test_an_unsupported_database_is_refused():
    with pytest.raises(ValueError, match="sqlite or postgresql"):
        history.async_url("mysql://u:p@db/fact")


# ---- schema and data layer ---------------------------------------------------------


def test_creating_the_schema_twice_is_harmless(url):
    async def scenario():
        await history.create_schema(url)
        await history.create_schema(url)

    run(scenario())


def test_each_user_sees_only_their_own_conversations(url, caplog):
    async def scenario():
        layer = await open_layer(url)
        ana = await layer.create_user(cl.User(identifier="ana"))
        luis = await layer.create_user(cl.User(identifier="luis"))
        await save_question(layer, "t-ana", ana, "Apple net sales?", "Apple's net sales were $394,328 million.")
        await save_question(layer, "t-luis", luis, "Cisco EPS?", "Cisco's EPS was $2.51.")

        ana_threads = await layer.get_all_user_threads(user_id=ana.id)
        luis_threads = await layer.get_all_user_threads(user_id=luis.id)
        return ana_threads, luis_threads

    with caplog.at_level(logging.WARNING):
        ana_threads, luis_threads = run(scenario())

    assert [t["id"] for t in ana_threads] == ["t-ana"]
    assert [t["id"] for t in luis_threads] == ["t-luis"]
    assert ana_threads[0]["name"] == "Apple net sales?"
    assert [s["output"] for s in ana_threads[0]["steps"]] == [
        "Apple net sales?",
        "Apple's net sales were $394,328 million.",
    ]
    assert "error occurred" not in caplog.text  # execute_sql logs and swallows SQL errors


def test_a_thread_can_be_loaded_again_with_its_author(url):
    async def scenario():
        layer = await open_layer(url)
        ana = await layer.create_user(cl.User(identifier="ana"))
        await save_question(layer, "t1", ana, "Q?", "A.")
        return await layer.get_thread("t1"), await layer.get_thread("missing")

    thread, missing = run(scenario())

    assert thread["userIdentifier"] == "ana" and len(thread["steps"]) == 2
    assert missing is None


def test_deleting_a_thread_removes_its_steps(url):
    async def scenario():
        layer = await open_layer(url)
        ana = await layer.create_user(cl.User(identifier="ana"))
        await save_question(layer, "t1", ana, "Q?", "A.")
        await layer.delete_thread("t1")
        return await layer.get_all_user_threads(user_id=ana.id)

    assert run(scenario()) == []


def test_timestamps_are_utc_so_the_sidebar_groups_by_the_right_day(url):
    from datetime import datetime, timedelta, timezone

    stamp = run(history.build_data_layer(url).get_current_timestamp())

    assert stamp.endswith("Z")
    written = datetime.fromisoformat(stamp[:-1]).replace(tzinfo=timezone.utc)
    assert abs(datetime.now(timezone.utc) - written) < timedelta(minutes=1)


# ---- sources storage ----------------------------------------------------------------


def test_sources_are_stored_in_the_row_itself(url):
    storage = history.InlineStorage()
    table = "| Company | Page |\n| --- | --- |\n| NetApp | 35 |"

    uploaded = run(storage.upload_file("ana/e1/Sources (1)", table, mime="text/markdown"))

    prefix = "data:text/markdown;base64,"
    assert uploaded["url"].startswith(prefix)
    assert base64.b64decode(uploaded["url"][len(prefix):]).decode() == table
    assert run(storage.delete_file("ana/e1/Sources (1)")) is True


def test_sources_come_back_with_the_conversation(url):
    """Loading a thread asks the storage for each element's URL, so it must give back the content."""
    table = "| Company | Page |\n| --- | --- |\n| NetApp | 35 |"

    async def scenario():
        layer = await open_layer(url)
        ana = await layer.create_user(cl.User(identifier="ana"))
        await save_question(layer, "t1", ana, "Q?", "A.")
        element = cl.Text(name="Sources (1)", content=table, display="side", for_id="t1-a", thread_id="t1")
        create_element = getattr(layer.create_element, "__wrapped__", layer.create_element)
        await create_element(layer, element)
        return await layer.get_thread("t1")

    thread = run(scenario())

    [element] = thread["elements"]
    assert element["url"].startswith("data:")
    assert base64.b64decode(element["url"].split(",", 1)[1]).decode() == table


def test_a_question_asked_with_filters_is_saved(url):
    # Chainlit puts the picker selection in the step as a dict; the column is text.
    async def scenario():
        layer = await open_layer(url)
        await layer.create_user(cl.User(identifier="ana"))
        user = await layer.get_user("ana")
        await layer.update_thread(thread_id="t1", user_id=user.id, name="q")
        await layer.create_step.__wrapped__(layer, {
            "id": "t1-q", "threadId": "t1", "type": "user_message", "name": "user", "output": "Revenue?",
            "createdAt": "2026-12-10T10:00:00Z", "modes": {"company": "NTAP", "year": "all"},
        })
        return await layer.execute_sql('SELECT "output", "modes" FROM steps', {})

    [row] = run(scenario())

    assert row["output"] == "Revenue?"
    assert json.loads(row["modes"]) == {"company": "NTAP", "year": "all"}
