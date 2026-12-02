"""
Chainlit chat page.

Sends the question to the API's /chat endpoint and shows the answer with its
sources (company, year, page).

Run locally with:  chainlit run app.py
Demo mode (no API needed):  set UI_MOCK=true, or use the switch in the chat settings.

Owner: UI role (see README "Role split").
"""

import os
import uuid

import chainlit as cl
from chainlit.input_widget import Switch

import api_client
import mock_api

API_URL = os.getenv("API_URL", "http://localhost:8000")
MOCK_BY_DEFAULT = os.getenv("UI_MOCK", "false").strip().lower() in ("1", "true", "yes")

# Short card titles for the three example questions, in the same order as mock_api.
STARTER_LABELS = (
    "Revenue and growth",
    "Free cash flow and payouts",
    "Is the profit growth sustainable?",
)


@cl.set_starters
async def set_starters():
    return [
        cl.Starter(label=label, message=question)
        for label, question in zip(STARTER_LABELS, mock_api.EXAMPLE_QUESTIONS)
    ]


SOURCE_COLUMNS = (
    ("company", "Company"),
    ("year", "Year"),
    ("page", "Page"),
    ("source_file", "File"),
)


def sources_table(sources) -> tuple[str, str] | None:
    """(name, markdown table) with a row per cited page, or None when nothing was cited."""
    rows = []
    for source in sources:
        row = "| " + " | ".join(str(source.get(key, "")) for key, _ in SOURCE_COLUMNS) + " |"
        if row not in rows:
            rows.append(row)
    if not rows:
        return None
    header = "| " + " | ".join(title for _, title in SOURCE_COLUMNS) + " |"
    divider = "|" + " --- |" * len(SOURCE_COLUMNS)
    return f"Sources ({len(rows)})", "\n".join([header, divider, *rows])


def answer_with_sources(answer: str, name: str | None) -> str:
    """Write the element's name in the text: Chainlit turns a named element into a link."""
    return answer if name is None else f"{answer}\n\n{name}"


@cl.on_chat_start
async def on_chat_start():
    cl.user_session.set("session_id", str(uuid.uuid4()))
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


@cl.on_settings_update
async def on_settings_update(settings):
    cl.user_session.set("demo_mode", settings["demo_mode"])


@cl.on_message
async def on_message(message: cl.Message):
    question = message.content.strip()
    if not question:
        return
    demo_mode = cl.user_session.get("demo_mode")

    failure = None
    async with cl.Step(name="Searching the reports", type="tool"):
        try:
            if demo_mode:
                result = mock_api.ask(question)
            else:
                result = await cl.make_async(api_client.ask)(
                    question, cl.user_session.get("session_id"), API_URL
                )
        except api_client.ChatError as error:
            failure = error
    if failure:
        await cl.Message(content=f"**Could not get an answer**\n\n{failure}").send()
        return

    table = sources_table(result.sources)
    name = table[0] if table else None
    elements = [cl.Text(name=table[0], content=table[1], display="side")] if table else []
    await cl.Message(content=answer_with_sources(result.answer, name), elements=elements).send()
