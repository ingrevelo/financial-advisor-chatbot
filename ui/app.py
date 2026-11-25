"""
Chat UI (Chainlit) — ChatGPT-like front end.

NOTE: Chainlit is the PROPOSED default. The UI framework (Chainlit / Streamlit /
Azure demo) is still an OPEN TEAM DECISION (see docs/*Decisions*). Replace this
file if the team picks a different framework.

Sends the user's question to the API's /chat endpoint and renders the answer
together with a "sources" panel (company, year, page).

Run locally with:  chainlit run app.py -w

Owner: UI role (see README "Role split").
"""

# import os
# import httpx
# import chainlit as cl

# API_URL = os.getenv("API_URL", "http://localhost:8000")


# @cl.on_message
# async def on_message(message: "cl.Message") -> None:
#     """Called every time the user sends a message."""
#     # TODO (Milestone 7):
#     #   1. POST {question, session_id} to f"{API_URL}/chat"
#     #   2. Stream/display the answer
#     #   3. Show sources via cl.Element
#     ...
