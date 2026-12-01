"""
Sample answers in the same shape as the API's, so the UI can be built and shown
before the RAG pipeline exists.

The figures come from NetApp's fiscal 2022 Form 10-K and match the PDF (checked in
notebooks/01_eda_netapp_fy2022.ipynb). Each answer is labelled as a demo.

Owner: UI role.
"""

from api_client import ChatResult

DEMO_LABEL = "**Demo answer, written by hand.**"

EXAMPLE_QUESTIONS = (
    "What were NetApp's net revenues in fiscal 2022 and how much did they grow "
    "compared to fiscal 2021?",
    "How much free cash flow did NetApp generate in fiscal 2022 and 2021, what share "
    "of it was returned to shareholders, and why did it change?",
    "Is NetApp's fiscal 2022 profit growth sustainable? Separate one-off effects from "
    "operating performance, assess the contribution of Public Cloud, and name the main "
    "risks for fiscal 2023.",
)


def _sources(*pages: int) -> tuple[dict, ...]:
    return tuple(
        {
            "company": "NetApp, Inc.",
            "ticker": "NTAP",
            "year": 2022,
            "page": page,
            "source_file": "NASDAQ_NTAP_2022.pdf",
        }
        for page in pages
    )


_ANSWERS = (
    ChatResult(
        answer=(
            "NetApp's net revenues were $6,318 million in fiscal 2022 (year ended "
            "April 29, 2022), up from $5,744 million in fiscal 2021: an increase of 10%."
        ),
        sources=_sources(35, 55),
    ),
    ChatResult(
        answer=(
            "Free cash flow (operating cash flow minus purchases of property and "
            "equipment) was $985 million in fiscal 2022 and $1,171 million in fiscal "
            "2021. Buybacks plus dividends were $1,046 million (106% of free cash flow) "
            "against $552 million (47%) the year before. Operating cash flow fell mainly "
            "because of the timing of receivables collections and compensation payments, "
            "and capital expenditures rose."
        ),
        sources=_sources(35, 57),
    ),
    ChatResult(
        answer=(
            "Only partly. Net income grew 28% while operating income grew 12%: the "
            "effective tax rate fell from 24% to 14% because of one-time benefits. "
            "Fiscal 2021 also included a $156 million gain on property sales, so the "
            "underlying operating improvement is larger than reported. Public Cloud "
            "revenue almost doubled to $396 million, but it is only about 6% of revenue "
            "and includes acquisitions. Main risks for fiscal 2023: component and freight "
            "costs, and two distributors that account for 45% of revenues."
        ),
        sources=_sources(38, 39, 40, 44, 55, 84),
    ),
)


def ask(question: str) -> ChatResult:
    """Return the sample answer for an example question, or say what demo mode can do."""
    for example, result in zip(EXAMPLE_QUESTIONS, _ANSWERS):
        if question.strip().casefold() == example.casefold():
            return ChatResult(f"{DEMO_LABEL}\n\n{result.answer}", result.sources)
    return ChatResult(
        f"{DEMO_LABEL}\n\nDemo mode only knows the three example questions in the "
        "sidebar. Turn it off to send your own question to the API."
    )
