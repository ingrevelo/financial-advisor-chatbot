"""
Reciprocal Rank Fusion (RRF) for the hybrid retriever.

The retriever runs two searches over `rag.chunks`: dense (embedding distance)
and full-text (`content_tsv`). Each returns chunk ids ordered best first. RRF
merges them into one order: a chunk earns `1 / (k + rank)` from every list it
appears in, with ranks starting at 1, and the scores add up. A ranking can carry a weight
that multiplies what it adds (1 for all by default).

A smaller `k` gives more weight to the first positions of each list. The API
reads it from `settings.rrf_k` (default 20, chosen in docs/poc-parte3/).

Standard library only, like the rest of `app.rag`.

Owner: RAG pipeline role.
"""

from collections.abc import Sequence


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[str]], k: int, weights: Sequence[float] | None = None
) -> list[tuple[str, float]]:
    """Fuse several rankings of chunk ids into one, best first.

    Args:
        rankings: each ranking is a sequence of chunk ids, best first. An id
            repeated inside one ranking counts only at its first position.
        k: the RRF constant. Must be positive.
        weights: one positive number per ranking, to make a ranking count more (or less)
            than the others. `None` weighs every ranking 1.

    Returns:
        `(chunk_id, score)` pairs sorted by score, highest first. Ties keep the
        order in which the ids first appear, reading the rankings in order. The
        scores are returned so a later step can adjust them (for example, a
        boost for table chunks) and sort again.

    Raises:
        ValueError: if `k` is not positive, or `weights` is not one positive number per ranking.
    """
    if k <= 0:
        raise ValueError(f"k must be positive, got {k}")
    if weights is None:
        weights = [1.0] * len(rankings)
    if len(weights) != len(rankings) or any(weight <= 0 for weight in weights):
        raise ValueError(f"weights must be one positive number per ranking, got {list(weights)}")

    # dicts keep insertion order: that order is the tie-break.
    scores: dict[str, float] = {}
    for ranking, weight in zip(rankings, weights):
        seen: set[str] = set()
        for rank, chunk_id in enumerate(ranking, start=1):
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (k + rank)

    # sorted() is stable, so equal scores keep the insertion order.
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)
