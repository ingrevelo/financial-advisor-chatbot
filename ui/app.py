"""
Chainlit chat page.

Sends the question to the API's /chat endpoint and shows the answer with its
sources (company, year, page).

Run locally with:  chainlit run app.py
Demo mode (no API needed):  set UI_MOCK=true, or use the switch in the chat settings.
Accounts (optional):  set AUTH_URL and CHAINLIT_AUTH_SECRET to ask for a login.
History (optional):  set HISTORY_DATABASE_URL to keep each user's conversations.
Both are off by default, so a plain `chainlit run app.py` behaves as before.

Owner: UI role (see README "Role split").
"""

import asyncio
import logging
import os
from dataclasses import replace
from urllib.parse import quote

import chainlit as cl
from chainlit.input_widget import Switch
from chainlit.mode import Mode, ModeOption

import api_client
import mock_api

logger = logging.getLogger(__name__)

API_URL = os.getenv("API_URL", "http://localhost:8000")
# Where the browser opens the report PDFs (GET /documents/{file_name}). It is not
# API_URL: inside Docker or Railway that address can be private, and the browser
# cannot reach it. Set API_PUBLIC_URL to the API's public address there.
REPORTS_URL = os.getenv("API_PUBLIC_URL", "").strip().rstrip("/") or API_URL
MOCK_BY_DEFAULT = os.getenv("UI_MOCK", "false").strip().lower() in ("1", "true", "yes")
AUTH_URL = os.getenv("AUTH_URL", "").strip().rstrip("/")
HISTORY_DATABASE_URL = os.getenv("HISTORY_DATABASE_URL", "").strip()

# The API token of each signed-in person, by username. Chainlit saves a user's
# metadata in the database (and in its cookie), so the token is kept here, in
# memory, instead. It is lost when the UI restarts: the API then answers 401 and
# the person signs in again. One UI process only.
_tokens: dict[str, str] = {}

if AUTH_URL:
    from chainlit.server import app as chainlit_app

    import accounts

    accounts.require_strong_secret(os.getenv("CHAINLIT_AUTH_SECRET", ""))

    @cl.password_auth_callback
    async def authenticate(username: str, password: str):
        try:
            account = await cl.make_async(accounts.login)(username, password, AUTH_URL)
        except accounts.AuthUnavailable:
            logger.exception("The auth service at %s failed", AUTH_URL)
            raise  # the login form then says "Unable to sign in", not "wrong password"
        if account is None:
            return None
        _tokens[account.username] = account.token
        return cl.User(
            identifier=account.username,
            metadata={"user_id": account.id, "display_name": account.display_name},
        )

    # Chainlit ends its route table with a catch-all that serves the app, so the
    # sign-up page has to go in front of it.
    chainlit_app.router.routes[0:0] = accounts.build_router(AUTH_URL).routes

if HISTORY_DATABASE_URL:
    import history  # only imported when used: it needs the database drivers

    @cl.on_app_startup
    async def create_history_tables():
        await history.create_schema(HISTORY_DATABASE_URL)

    @cl.data_layer
    def history_data_layer():
        return history.build_data_layer(HISTORY_DATABASE_URL)


# One starter card per example question, titled as in mock_api.
STARTER_LABELS = tuple(example.label for example in mock_api.EXAMPLES)
# A card sends this command with its question, which tells a click apart from the
# same words typed by hand. custom.css hides it in the chat.
EXAMPLE_COMMAND = "example"


@cl.set_starters
async def set_starters():
    return [
        cl.Starter(label=label, message=question, command=EXAMPLE_COMMAND)
        for label, question in zip(STARTER_LABELS, mock_api.EXAMPLE_QUESTIONS)
    ]


SOURCE_COLUMNS = (
    ("company", "Company"),
    ("year", "Year"),
    ("page", "Page"),
    ("source_file", "File"),
)


def file_cell(source: dict, reports_url: str | None) -> str:
    """The file name, as a link to the PDF on the cited page when there is an address for it."""
    name = source.get("source_file")
    if name in (None, ""):
        return "n/a"
    if not reports_url:
        return str(name)
    link = f"{reports_url.rstrip('/')}/documents/{quote(str(name), safe='')}"
    page = source.get("page")
    if isinstance(page, int) and page > 0:
        link += f"#page={page}"  # the browser's PDF viewer opens on that page
    label = str(name).replace("[", "\\[").replace("]", "\\]")
    return f"[{label}]({link})"


def sources_table(sources, reports_url: str | None = None) -> tuple[str, str] | None:
    """(name, markdown table) with a row per cited page, or None when nothing was cited.

    With `reports_url`, the File column links to the report PDF. When the API says which
    `[n]` of the answer each page backs, a first column shows them.
    """
    marked = any(source.get("marks") for source in sources)
    rows = []
    for source in sources:
        cells = [
            file_cell(source, reports_url)
            if key == "source_file"
            else "n/a" if source.get(key) in (None, "") else str(source[key])
            for key, _ in SOURCE_COLUMNS
        ]
        if marked:
            cells.insert(0, "".join(f"[{n}]" for n in source.get("marks") or ()) or "n/a")
        row = "| " + " | ".join(cells) + " |"
        if row not in rows:
            rows.append(row)
    if not rows:
        return None
    titles = [title for _, title in SOURCE_COLUMNS]
    if marked:
        titles.insert(0, "Cited")
    header = "| " + " | ".join(titles) + " |"
    divider = "|" + " --- |" * len(titles)
    return f"Sources ({len(rows)})", "\n".join([header, divider, *rows])


def answer_with_sources(answer: str, name: str | None) -> str:
    """Write the element's name in the text: Chainlit turns a named element into a link."""
    return answer if name is None else f"{answer}\n\n{name}"


NO_FILTER = "all"


def with_picked(options: list[ModeOption], value: str) -> list[ModeOption]:
    """`options` with `value` picked, or "all" when the list does not have it."""
    value = value if any(option.id == value for option in options) else NO_FILTER
    return [replace(option, default=option.id == value) for option in options]


def filter_pickers(companies: list[dict], selected: dict | None = None) -> list[Mode]:
    """The company and report year pickers for the message box, from GET /companies.

    `selected` holds the `ticker` and `year` to show as picked; the default is "all".
    """
    if not companies:
        return []
    selected = selected or {}
    every_company = ModeOption(id=NO_FILTER, name=f"All companies ({len(companies)})")
    every_year = ModeOption(id=NO_FILTER, name="All years")
    years = sorted({year for company in companies for year in company["years"]}, reverse=True)
    company_options = [every_company] + [
        ModeOption(id=c["ticker"], name=c["ticker"], description=c["company"]) for c in companies
    ]
    year_options = [every_year] + [ModeOption(id=str(y), name=str(y)) for y in years]
    return [
        Mode(
            id="company",
            name="Company",
            options=with_picked(company_options, selected.get("ticker", NO_FILTER)),
        ),
        Mode(
            id="year",
            name="Report year",
            options=with_picked(year_options, str(selected.get("year", NO_FILTER))),
        ),
    ]


def chosen_filters(modes: dict | None) -> dict:
    """The `ticker` and `year` picked for a message, leaving out "all"."""
    modes = modes or {}
    filters = {}
    if modes.get("company", NO_FILTER) != NO_FILTER:
        filters["ticker"] = modes["company"]
    if modes.get("year", NO_FILTER) != NO_FILTER:
        filters["year"] = int(modes["year"])
    return filters


def card_filters(message) -> dict:
    """The company and report year of the starter card that sent `message`, or {}."""
    if getattr(message, "command", None) != EXAMPLE_COMMAND:
        return {}
    question = message.content.strip()
    for example in mock_api.EXAMPLES:
        if example.question == question:
            return {"ticker": example.ticker, "year": example.year}
    return {}


async def show_filters(demo_mode: bool, selected: dict | None = None) -> None:
    """Show the pickers, or remove them: demo answers are fixed, and the API may have no list."""
    companies = [] if demo_mode else await api_client.get_companies(API_URL)
    await cl.context.emitter.set_modes(filter_pickers(companies, selected))


async def start_session():
    # The API keys its chat history on session_id, and the contract says to send
    # Chainlit's thread id: a resumed conversation then keeps its context.
    cl.user_session.set("session_id", cl.context.session.thread_id)
    settings = await cl.ChatSettings(
        [
            Switch(
                id="demo_mode",
                label="Demo mode",
                initial=MOCK_BY_DEFAULT,
                description="Uses built-in sample answers, so you can try the page without the API.",
            )
        ]
    ).send()
    cl.user_session.set("demo_mode", settings["demo_mode"])
    await show_filters(settings["demo_mode"])


@cl.on_chat_start
async def on_chat_start():
    await start_session()


@cl.on_chat_resume
async def on_chat_resume(thread):
    await start_session()


@cl.on_settings_update
async def on_settings_update(settings):
    cl.user_session.set("demo_mode", settings["demo_mode"])
    await show_filters(settings["demo_mode"])


@cl.on_stop
async def on_stop():
    # Only the Stop button gets here. The API keeps generating when a connection
    # drops (a closed window), so stopping it takes an explicit request.
    if not cl.user_session.get("demo_mode"):
        await api_client.cancel(cl.user_session.get("session_id"), API_URL, session_token())


def session_token() -> str | None:
    """The auth service's token of the signed-in person; None without accounts."""
    user = cl.user_session.get("user")
    return _tokens.get(user.identifier) if user else None


STOPPED_NOTE = "\n\n*Stopped. The answer is incomplete.*"
INTERRUPTED_NOTE = "\n\n**The answer was interrupted.** "
# The sources arrive after the last word, so an answer cut before that has none to show.
NO_SOURCES_NOTE = "\n\n*Its sources are not shown, because they arrive when the answer ends.*"
REFUSAL_LABELS = {
    "out_of_scope": "**Out of scope**",
    "not_found": "**Not found in the reports**",
}
REFUSAL_GUIDANCE = (
    "You can ask about revenue, margins, cash flow or risks from the 2016 to 2022 "
    "annual reports (Form 10-K) of covered NASDAQ technology companies."
)


async def finish_answer(answer: cl.Message, sources, answer_type: str | None = None) -> None:
    """Format a finished answer (refusal banner or cited sources) and save it."""
    if answer_type in REFUSAL_LABELS:
        answer.content = (
            f"{REFUSAL_LABELS[answer_type]}\n\n{answer.content}\n\n*{REFUSAL_GUIDANCE}*"
        )
        answer.elements = []
    else:
        demo = cl.user_session.get("demo_mode")
        table = sources_table(sources, None if demo else REPORTS_URL)  # a demo has no API to link to
        if table is not None:
            answer.content = answer_with_sources(answer.content, table[0])
            answer.elements = [cl.Text(name=table[0], content=table[1], display="side")]
    await answer.update()


async def finish_cut_answer(answer: cl.Message, sources) -> None:
    """Save an answer that was stopped or failed halfway.

    Its text can hold citation marks whose sources never arrived. The answer then says so,
    and the sidebar is closed: it would still show the sources of an earlier answer.
    """
    if not sources:
        answer.content += NO_SOURCES_NOTE
        await cl.ElementSidebar.set_elements([])
    await finish_answer(answer, sources)


@cl.on_message
async def on_message(message: cl.Message):
    question = message.content.strip()
    if not question:
        return
    if cl.user_session.get("demo_mode"):
        events = mock_api.ask_stream(question)
    else:
        card = card_filters(message)
        if card:  # picked on screen too, so the follow-up questions keep the same report
            await show_filters(False, card)
        events = api_client.ask_stream(
            question,
            cl.user_session.get("session_id"),
            API_URL,
            session_token(),
            **(card or chosen_filters(getattr(message, "modes", None))),
        )

    answer = cl.Message(content="")
    sources = []
    answer_type = None
    try:
        async with cl.Step(name="Searching the reports", type="tool"):
            event = await anext(events, None)  # the first token, or the refusal text
        while event is not None:
            if event.kind == "sources":
                sources = event.data
            elif event.kind == "token":
                await answer.stream_token(event.data["text"])
            elif event.kind == "done":
                answer_type = event.data.get("answer_type")
            event = await anext(events, None)
    except api_client.SessionExpired as failure:
        await cl.Message(
            content=f"**Session expired**\n\n{failure} Use the menu to log out, then sign in again."
        ).send()
        return
    except api_client.ChatError as failure:
        if answer.content:  # part of the answer is already on screen: keep it and say what happened
            answer.content += INTERRUPTED_NOTE + str(failure)
            await finish_cut_answer(answer, sources)
        else:
            await cl.Message(content=f"**Could not get an answer**\n\n{failure}").send()
        return
    except asyncio.CancelledError:  # the Stop button: keep what was written, and save it in the history
        if answer.content:
            answer.content += STOPPED_NOTE
            await finish_cut_answer(answer, sources)
        raise
    finally:
        await events.aclose()  # closes the HTTP response, including when Stop cancels a read

    if not answer.content:
        await cl.Message(content="The API sent no answer. Try asking again.").send()
        return
    await finish_answer(answer, sources, answer_type)
