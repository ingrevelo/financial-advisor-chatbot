"""The chat flow in ui/app.py: streaming, Stop, interrupted answers and sessions.

Chainlit needs a live websocket for Message, Step and user_session, so these tests
swap them for small fakes and drive on_message with a scripted stream.
"""

import asyncio
from types import SimpleNamespace

import pytest

from tests.test_ui import api_client, app, mock_api

SOURCES = [{"company": "NetApp, Inc.", "year": 2022, "page": 35, "source_file": "NASDAQ_NTAP_2022.pdf"}]


def words(*pieces):
    return [api_client.StreamEvent("token", {"text": piece}) for piece in pieces]


class ScriptedStream:
    """Plays a list of events, then raises `end` if it is an exception. close() is recorded."""

    def __init__(self, events, end=None):
        self._events, self._end = list(events), end
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._events:
            return self._events.pop(0)
        if self._end is not None:
            raise self._end
        raise StopAsyncIteration

    async def aclose(self):
        self.closed = True


class BlockedStream(ScriptedStream):
    """Delivers its events, then waits forever, like an API that stopped answering."""

    async def __anext__(self):
        if self._events:
            return self._events.pop(0)
        await asyncio.Event().wait()


class FakeMessage:
    sent = []

    def __init__(self, content="", elements=None):
        self.content, self.elements, self.updates, self.shown = content, elements or [], 0, False

    def _show(self):
        if not self.shown:  # like Chainlit, a message only exists on screen once it is sent or streamed
            self.shown = True
            FakeMessage.sent.append(self)

    async def stream_token(self, token):
        self._show()
        self.content += token

    async def send(self):
        self._show()
        return self

    async def update(self):
        self._show()
        self.updates += 1


class FakeStep:
    def __init__(self, name, type):
        self.name = name

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession(dict):
    set = dict.__setitem__


@pytest.fixture
def chat(monkeypatch):
    FakeMessage.sent = []
    session = FakeSession(demo_mode=True, session_id="thread-1")
    monkeypatch.setattr(app.cl, "Message", FakeMessage)
    monkeypatch.setattr(app.cl, "Step", FakeStep)
    monkeypatch.setattr(app.cl, "Text", lambda name, content, display: SimpleNamespace(name=name, content=content))
    monkeypatch.setattr(app.cl, "user_session", session)
    sidebar = []  # what the app put in the sources sidebar; [] closes it

    async def set_elements(elements, key=None):
        sidebar.append(list(elements))

    monkeypatch.setattr(app.cl, "ElementSidebar", SimpleNamespace(set_elements=set_elements))

    return SimpleNamespace(session=session, messages=FakeMessage.sent, sidebar=sidebar)


def say(question):
    return asyncio.run(app.on_message(SimpleNamespace(content=question)))


def use_demo_stream(monkeypatch, stream):
    monkeypatch.setattr(app.mock_api, "ask_stream", lambda question: stream)


def test_the_answer_grows_word_by_word_and_ends_with_a_link_to_its_sources(chat, monkeypatch):
    stream = ScriptedStream([*words("Net ", "revenues ", "grew."), api_client.StreamEvent("sources", SOURCES),
                             api_client.StreamEvent("done", {})])
    use_demo_stream(monkeypatch, stream)

    say("What were NetApp's revenues?")

    [answer] = chat.messages
    assert answer.content == "Net revenues grew.\n\nSources (1)"
    assert [element.name for element in answer.elements] == ["Sources (1)"]
    assert "NASDAQ_NTAP_2022.pdf" in answer.elements[0].content
    assert answer.updates == 1 and stream.closed


def test_the_files_of_a_real_answer_link_to_the_reports(chat, monkeypatch):
    chat.session["demo_mode"] = False
    monkeypatch.setattr(app, "REPORTS_URL", "http://localhost:8000")
    stream = ScriptedStream([*words("Grew."), api_client.StreamEvent("sources", SOURCES), api_client.StreamEvent("done", {})])
    monkeypatch.setattr(app.api_client, "ask_stream", lambda *args, **kwargs: stream)

    say("What were NetApp's revenues?")

    [answer] = chat.messages
    assert "](http://localhost:8000/documents/NASDAQ_NTAP_2022.pdf#page=" in answer.elements[0].content


def test_a_demo_answer_has_no_links_because_it_does_not_need_the_api(chat, monkeypatch):
    monkeypatch.setattr(app, "REPORTS_URL", "http://localhost:8000")
    use_demo_stream(monkeypatch, ScriptedStream([api_client.StreamEvent("sources", SOURCES), *words("Grew.")]))

    say("What were NetApp's revenues?")

    [answer] = chat.messages
    assert "](" not in answer.elements[0].content
    assert "NASDAQ_NTAP_2022.pdf" in answer.elements[0].content


def test_an_answer_with_no_sources_has_no_link(chat, monkeypatch):
    use_demo_stream(monkeypatch, ScriptedStream([api_client.StreamEvent("sources", []), *words("I can't advise.")]))

    say("Should I buy Apple stock right now?")

    [answer] = chat.messages
    assert answer.content == "I can't advise." and answer.elements == []


@pytest.mark.parametrize("answer_type", ["not_found", "out_of_scope"])
def test_a_refusal_does_not_show_retrieved_sources(chat, monkeypatch, answer_type):
    stream = ScriptedStream(
        [
            api_client.StreamEvent("sources", SOURCES),
            *words("I can't answer that from the reports."),
            api_client.StreamEvent("done", {"answer_type": answer_type}),
        ]
    )
    use_demo_stream(monkeypatch, stream)

    say("question?")

    [answer] = chat.messages
    assert "Sources" not in answer.content and answer.elements == []


@pytest.mark.parametrize(
    "answer_type, expected_label",
    [
        ("out_of_scope", "**Out of scope**"),
        ("not_found", "**Not found in the reports**"),
    ],
)
def test_a_refusal_is_labelled_and_explains_what_can_be_asked(chat, monkeypatch, answer_type, expected_label):
    stream = ScriptedStream(
        [
            api_client.StreamEvent("sources", SOURCES),
            *words("I cannot answer that."),
            api_client.StreamEvent("done", {"answer_type": answer_type}),
        ]
    )
    use_demo_stream(monkeypatch, stream)

    say("question?")

    [answer] = chat.messages
    assert answer.content.startswith(f"{expected_label}\n\nI cannot answer that.")
    assert answer.content.endswith(f"\n\n*{app.REFUSAL_GUIDANCE}*")
    assert "Sources" not in answer.content and answer.elements == []


@pytest.mark.parametrize("done_data", [{"answer_type": "grounded"}, {}])
def test_grounded_or_untyped_answers_keep_sources_without_refusal_banner(chat, monkeypatch, done_data):
    stream = ScriptedStream(
        [
            api_client.StreamEvent("sources", SOURCES),
            *words("Net revenues grew."),
            api_client.StreamEvent("done", done_data),
        ]
    )
    use_demo_stream(monkeypatch, stream)

    say("question?")

    [answer] = chat.messages
    assert answer.content == "Net revenues grew.\n\nSources (1)"
    assert app.REFUSAL_GUIDANCE not in answer.content
    assert [element.name for element in answer.elements] == ["Sources (1)"]


def test_a_failure_before_any_word_shows_one_error_message(chat, monkeypatch):
    use_demo_stream(monkeypatch, ScriptedStream([], end=api_client.ChatError("The assistant is not ready yet.")))

    say("question?")

    [message] = chat.messages
    assert message.content == "**Could not get an answer**\n\nThe assistant is not ready yet."


def test_a_failure_halfway_keeps_the_words_and_the_sources(chat, monkeypatch):
    stream = ScriptedStream(
        [api_client.StreamEvent("sources", SOURCES), *words("Net revenues were")],
        end=api_client.ChatError("The answer took too long."),
    )
    use_demo_stream(monkeypatch, stream)

    say("question?")

    [answer] = chat.messages  # no separate error message: the note goes under the words already shown
    assert answer.content.startswith("Net revenues were")
    assert "**The answer was interrupted.** The answer took too long." in answer.content
    assert answer.content.endswith("Sources (1)") and stream.closed


def test_an_empty_stream_says_so(chat, monkeypatch):
    use_demo_stream(monkeypatch, ScriptedStream([api_client.StreamEvent("sources", []), api_client.StreamEvent("done", {})]))

    say("question?")

    assert [m.content for m in chat.messages][-1] == "The API sent no answer. Try asking again."


def test_pressing_stop_keeps_what_was_written_saves_it_and_closes_the_stream(chat, monkeypatch):
    stream = BlockedStream([api_client.StreamEvent("sources", SOURCES), *words("Net revenues were")])
    use_demo_stream(monkeypatch, stream)

    async def scenario():
        task = asyncio.create_task(app.on_message(SimpleNamespace(content="question?")))
        await asyncio.sleep(0.3)  # the words are out and the next read is waiting
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    [answer] = chat.messages
    assert answer.content.startswith("Net revenues were") and answer.content.endswith("Sources (1)")
    assert "Stopped. The answer is incomplete." in answer.content
    assert answer.updates == 1 and stream.closed


def test_a_failure_before_the_sources_says_they_are_missing_and_closes_the_sidebar(chat, monkeypatch):
    # The sources arrive after the last word: an answer cut before that has citation marks only.
    stream = ScriptedStream(words("Net revenues were [2"), end=api_client.ChatError("The answer took too long."))
    use_demo_stream(monkeypatch, stream)

    say("question?")

    [answer] = chat.messages
    assert "**The answer was interrupted.** The answer took too long." in answer.content
    assert answer.content.endswith(app.NO_SOURCES_NOTE) and answer.elements == []
    assert chat.sidebar == [[]]  # closed: it would show the sources of an earlier answer


def test_pressing_stop_before_the_sources_says_they_are_missing_and_closes_the_sidebar(chat, monkeypatch):
    stream = BlockedStream(words("Net revenues were [2"))
    use_demo_stream(monkeypatch, stream)

    async def scenario():
        task = asyncio.create_task(app.on_message(SimpleNamespace(content="question?")))
        await asyncio.sleep(0.3)  # the words are out and the next read is waiting
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    [answer] = chat.messages
    assert "Stopped. The answer is incomplete." in answer.content
    assert answer.content.endswith(app.NO_SOURCES_NOTE) and answer.elements == []
    assert chat.sidebar == [[]] and stream.closed


def test_a_blank_question_does_nothing(chat, monkeypatch):
    use_demo_stream(monkeypatch, ScriptedStream([]))

    say("   ")

    assert chat.messages == []


def test_without_demo_mode_the_question_goes_to_the_api_with_the_session_id(chat, monkeypatch):
    chat.session["demo_mode"] = False
    seen = {}

    def ask_stream(question, session_id, api_url, token):
        seen.update(question=question, session_id=session_id, api_url=api_url, token=token)
        return ScriptedStream([api_client.StreamEvent("sources", []), *words("ok")])

    monkeypatch.setattr(app.api_client, "ask_stream", ask_stream)

    say("Revenue?")

    assert seen == {"question": "Revenue?", "session_id": "thread-1", "api_url": app.API_URL, "token": None}


def test_the_question_carries_the_token_of_the_signed_in_person(chat, monkeypatch):
    chat.session["demo_mode"] = False
    chat.session["user"] = SimpleNamespace(identifier="ana")
    monkeypatch.setitem(app._tokens, "ana", "jwt-1")
    seen = {}

    def ask_stream(question, session_id, api_url, token):
        seen["token"] = token
        return ScriptedStream([api_client.StreamEvent("sources", []), *words("ok")])

    monkeypatch.setattr(app.api_client, "ask_stream", ask_stream)

    say("Revenue?")

    assert seen == {"token": "jwt-1"}


def test_a_person_the_ui_has_no_token_for_asks_without_one(chat, monkeypatch):
    """After a UI restart the token is gone: the API answers 401 and the person signs in again."""
    chat.session["demo_mode"] = False
    chat.session["user"] = SimpleNamespace(identifier="ana")
    monkeypatch.setattr(app, "_tokens", {})
    seen = {}

    def ask_stream(question, session_id, api_url, token):
        seen["token"] = token
        return ScriptedStream([api_client.StreamEvent("sources", []), *words("ok")])

    monkeypatch.setattr(app.api_client, "ask_stream", ask_stream)

    say("Revenue?")

    assert seen == {"token": None}


def test_an_expired_session_says_to_log_in_again(chat, monkeypatch):
    use_demo_stream(monkeypatch, ScriptedStream([], end=api_client.SessionExpired("Your session expired.")))

    say("question?")

    [message] = chat.messages
    assert message.content.startswith("**Session expired**")
    assert "sign in again" in message.content


def test_a_new_or_reopened_conversation_uses_the_thread_id_as_session_id(chat, monkeypatch):
    class Settings:
        def __init__(self, widgets):
            pass

        async def send(self):
            return {"demo_mode": False}

    monkeypatch.setattr(app.cl, "ChatSettings", Settings)

    async def nothing(*args):
        return []

    monkeypatch.setattr(app.api_client, "get_companies", nothing)
    context = SimpleNamespace(session=SimpleNamespace(thread_id="thread-42"), emitter=SimpleNamespace(set_modes=nothing))
    monkeypatch.setattr(app.cl, "context", context)

    asyncio.run(app.on_chat_start())
    assert chat.session["session_id"] == "thread-42" and chat.session["demo_mode"] is False

    chat.session["session_id"] = None
    asyncio.run(app.on_chat_resume({"id": "thread-42"}))
    assert chat.session["session_id"] == "thread-42"


def test_login_keeps_the_token_in_memory_and_out_of_the_user_metadata(monkeypatch):
    """The password callback only exists with AUTH_URL, so load a second copy of app.py with it."""
    import importlib.util
    import sys

    from tests.test_ui import UI_DIR

    monkeypatch.setenv("AUTH_URL", "http://auth:8001")
    monkeypatch.setenv("CHAINLIT_AUTH_SECRET", "s" * 40)
    monkeypatch.setattr(app.cl, "password_auth_callback", lambda function: function)
    spec = importlib.util.spec_from_file_location("ui_app_with_accounts", UI_DIR / "app.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "ui_app_with_accounts", module)
    spec.loader.exec_module(module)
    account = module.accounts.Account(id="u1", username="ana", display_name="Ana", token="jwt-1")
    monkeypatch.setattr(module.accounts, "login", lambda *args: account)

    user = asyncio.run(module.authenticate("ana", "secret-pass"))

    assert user.identifier == "ana"
    assert user.metadata == {"user_id": "u1", "display_name": "Ana"}
    assert "jwt-1" not in str(user.to_dict())
    assert module._tokens == {"ana": "jwt-1"}


def test_the_default_run_needs_neither_the_accounts_nor_the_history_modules():
    assert app.AUTH_URL == "" and app.HISTORY_DATABASE_URL == ""
    assert not hasattr(app, "accounts") and not hasattr(app, "history")
    assert mock_api.ask_stream  # the demo stream is what the default run uses with UI_MOCK


@pytest.mark.parametrize("demo_mode, expected", [(False, [("thread-1", app.API_URL, "jwt-1")]), (True, [])])
def test_the_stop_button_cancels_the_answer_in_the_api(chat, monkeypatch, demo_mode, expected):
    chat.session["demo_mode"] = demo_mode
    chat.session["user"] = SimpleNamespace(identifier="ana")
    monkeypatch.setitem(app._tokens, "ana", "jwt-1")
    cancelled = []

    async def cancel(session_id, api_url, token):
        cancelled.append((session_id, api_url, token))

    monkeypatch.setattr(app.api_client, "cancel", cancel)

    asyncio.run(app.on_stop())

    assert cancelled == expected
