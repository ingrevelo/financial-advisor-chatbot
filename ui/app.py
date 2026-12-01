"""
Streamlit chat page.

Sends the question to the API's /chat endpoint and shows the answer with its
sources (company, year, page).

Run locally with:  streamlit run app.py
Demo mode (no API needed):  set UI_MOCK=true, or use the sidebar switch.

Owner: UI role (see README "Role split").
"""

import os
import uuid

import streamlit as st

import api_client
import mock_api

API_URL = os.getenv("API_URL", "http://localhost:8000")
MOCK_BY_DEFAULT = os.getenv("UI_MOCK", "false").strip().lower() in ("1", "true", "yes")

SOURCE_COLUMNS = {
    "company": "Company",
    "ticker": "Ticker",
    "year": "Year",
    "page": "Page",
    "source_file": "File",
}


def escape_dollars(text: str) -> str:
    """Streamlit renders text between two '$' as LaTeX, which breaks money amounts."""
    return text.replace("\\$", "$").replace("$", "\\$")


def start_new_conversation() -> None:
    st.session_state.messages = []
    st.session_state.session_id = str(uuid.uuid4())


def render_message(message: dict) -> None:
    with st.chat_message(message["role"]):
        if message.get("is_error"):
            st.error(message["content"])
            return
        st.markdown(escape_dollars(message["content"]))
        sources = message.get("sources")
        if sources:
            with st.expander(f"Sources ({len(sources)})"):
                st.dataframe(
                    [
                        {label: source.get(key) for key, label in SOURCE_COLUMNS.items()}
                        for source in sources
                    ],
                    hide_index=True,
                )


def render_sidebar() -> tuple[bool, str | None]:
    """Draw the sidebar. Returns (demo mode on, example question that was clicked)."""
    with st.sidebar:
        st.button("New conversation", on_click=start_new_conversation, width="stretch")

        demo_mode = st.toggle(
            "Demo mode",
            value=MOCK_BY_DEFAULT,
            help="Uses built-in sample answers, so you can try the page without the API.",
        )
        if not demo_mode:
            if api_client.is_api_up(API_URL):
                st.success("API connected")
            else:
                st.warning(f"API not reachable at {API_URL}")

        st.subheader("Example questions")
        clicked = None
        for number, question in enumerate(mock_api.EXAMPLE_QUESTIONS, start=1):
            if st.button(question, key=f"example_{number}", width="stretch"):
                clicked = question

        st.divider()
        st.caption(
            "Answers come from the annual reports of NASDAQ technology companies. "
            "Nothing here is investment advice. Check each figure against the cited page."
        )
    return demo_mode, clicked


def answer_for(question: str, demo_mode: bool) -> dict:
    """Get the assistant message for a question, turning failures into error messages."""
    try:
        if demo_mode:
            result = mock_api.ask(question)
        else:
            result = api_client.ask(question, st.session_state.session_id, API_URL)
    except api_client.ChatError as error:
        return {"role": "assistant", "content": str(error), "is_error": True}
    return {"role": "assistant", "content": result.answer, "sources": list(result.sources)}


def main() -> None:
    st.set_page_config(page_title="Financial Advisor Chatbot", page_icon="📈")
    if "session_id" not in st.session_state:
        start_new_conversation()

    demo_mode, clicked_example = render_sidebar()

    st.title("Financial Advisor Chatbot")
    st.caption("Ask about a NASDAQ technology company. Each answer lists the pages it came from.")
    if demo_mode:
        st.info(
            "Demo mode: these answers were written by hand from NetApp's 10-K. "
            "Turn it off in the sidebar to use the API."
        )

    for message in st.session_state.messages:
        render_message(message)

    typed = st.chat_input("Ask about a company's annual report")
    question = (typed or clicked_example or "").strip()
    if not question:
        return

    user_message = {"role": "user", "content": question}
    st.session_state.messages.append(user_message)
    render_message(user_message)

    with st.spinner("Searching the reports..."):
        reply = answer_for(question, demo_mode)
    st.session_state.messages.append(reply)
    render_message(reply)


main()
