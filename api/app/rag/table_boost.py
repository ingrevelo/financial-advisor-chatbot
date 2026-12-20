"""
Table boost for the hybrid retriever (ING-6).

Indexing labels each financial statement table with `statement_type`
(scripts/preprocess.py): income_statement, balance_sheet, cash_flow or equity.
When a question asks for figures of one of those statements, its tables get
TABLE_BOOST added to their RRF score, so a table that was close to the top
moves up. The boost does not filter: text chunks stay in the ranking, because
the answer is often in the narrative ("net sales increased 8%...").

The question is classified with keyword lists, in English and Spanish. A
question that matches no class, or more than one, gets no boost.

The retriever applies it only when TABLE_BOOST_ENABLED is true (off by default).

Standard library only, like the rest of `app.rag`.

Owner: RAG pipeline role.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence

# Points added to the RRF score of a matching table. With RRF k=20, first place
# in one search is worth 1/21 = 0.048, so 0.03 moves a table up a few places but
# does not bring in one the searches ranked low. The PoC measured 0.03 as the
# best value with k=20: recall@5 went from 0.836 to 0.869 (docs/poc-parte3/).
# That PoC used another question classifier, so re-measure before relying on it.
TABLE_BOOST = 0.03

# Patterns run on the question lower-cased, without accents and with straight
# apostrophes. \b keeps "sales" from matching inside "wholesalers".
_KEYWORDS = {
    "income_statement": [
        r"revenues?",
        r"(?:net )?sales",
        r"net (?:income|loss|earnings)",
        r"operating (?:income|loss|expenses?)",
        r"gross (?:margin|profit)",
        r"cost of (?:revenues?|sales|goods sold)",
        r"earnings per share",
        r"eps",
        r"research and development",
        r"income statements?",
        r"statements? of operations",
        r"ingresos",
        r"ventas",
        r"factur\w*",
        r"(?:ganancia|utilidad|perdida|beneficio) neta",
        r"margen bruto",
        r"(?:ganancia|utilidad|beneficio) por accion",
        r"estado de resultados",
    ],
    "balance_sheet": [
        r"(?:total )?assets",
        r"liabilities",
        r"(?:long-term )?debt",
        r"cash and cash equivalents",
        r"inventor(?:y|ies)",
        r"accounts (?:receivable|payable)",
        r"goodwill",
        r"working capital",
        r"balance sheets?",
        r"activos",
        r"pasivos",
        r"deudas?",
        r"inventarios?",
        r"capital de trabajo",
        r"balance general",
    ],
    "cash_flow": [
        r"cash flows?",
        r"(?:operating|investing|financing) activities",
        r"capital expenditures?",
        r"capex",
        r"purchases? of property",
        r"flujos? de (?:caja|efectivo)",
        r"actividades (?:operativas|de operacion|de inversion|de financiacion|de financiamiento)",
    ],
    "equity": [
        r"(?:stockholders|shareholders|shareowners)'? equity",
        r"dividends?",
        r"(?:share|stock) repurchases?",
        r"buybacks?",
        r"repurchased",
        r"treasury stock",
        r"patrimonio",
        r"dividendos?",
        r"recompras?",
    ],
}

_PATTERNS = {
    statement_type: re.compile(r"\b(?:" + "|".join(words) + r")\b")
    for statement_type, words in _KEYWORDS.items()
}


def classify_question(question: str) -> str | None:
    """The `statement_type` a question asks about, or None.

    None when no class matches or when several do ("revenue and debt"): a
    boost on the wrong tables would push down the right chunks.
    """
    text = _normalize(question)
    found = [t for t, pattern in _PATTERNS.items() if pattern.search(text)]
    return found[0] if len(found) == 1 else None


def boost_tables(
    fused: Sequence[tuple[str, float]],
    statement_types: Mapping[str, str | None],
    route: str,
    boost: float = TABLE_BOOST,
) -> list[tuple[str, float]]:
    """Add `boost` to the chunks whose statement type is `route` and sort again.

    Args:
        fused: `(chunk_id, score)` pairs, as `reciprocal_rank_fusion` returns them.
        statement_types: the `statement_type` of each chunk id; ids missing or
            with None are not boosted.
        route: the class `classify_question` returned.
        boost: points to add.

    Returns:
        `(chunk_id, score)` pairs, highest first. Ties keep the order of `fused`.
    """
    boosted = [
        (chunk_id, score + boost if statement_types.get(chunk_id) == route else score)
        for chunk_id, score in fused
    ]
    # sorted() is stable, so equal scores keep the fused order.
    return sorted(boosted, key=lambda item: item[1], reverse=True)


def _normalize(text: str) -> str:
    text = text.lower().replace("\u2019", "'")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))
