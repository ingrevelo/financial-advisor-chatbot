"""
Tests for Reciprocal Rank Fusion (api/app/rag/fusion.py).

    pip install -r api/requirements.txt pytest
    pytest api/tests/test_rag_fusion.py
"""

import pytest
from app.rag.fusion import reciprocal_rank_fusion


def test_score_is_the_sum_of_reciprocal_ranks():
    fused = dict(reciprocal_rank_fusion([["a", "b"], ["b", "c"]], k=20))
    assert fused["a"] == pytest.approx(1 / 21)
    assert fused["b"] == pytest.approx(1 / 22 + 1 / 21)
    assert fused["c"] == pytest.approx(1 / 22)


def test_chunk_found_by_both_searches_ranks_first():
    dense = ["a", "b", "c"]
    full_text = ["d", "b", "e"]
    order = [chunk_id for chunk_id, _ in reciprocal_rank_fusion([dense, full_text], k=20)]
    assert order[0] == "b"
    assert set(order) == {"a", "b", "c", "d", "e"}


def test_scores_are_sorted_highest_first():
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["c", "x"]], k=20)
    scores = [score for _, score in fused]
    assert scores == sorted(scores, reverse=True)


def test_ties_keep_first_appearance_order():
    # "a" and "d" are both rank 1 in one list: equal scores, "a" appears first.
    fused = reciprocal_rank_fusion([["a", "b"], ["d", "e"]], k=20)
    assert [chunk_id for chunk_id, _ in fused] == ["a", "d", "b", "e"]


def test_smaller_k_widens_the_gap_between_top_ranks():
    def gap(k):
        fused = dict(reciprocal_rank_fusion([["a", "b"]], k=k))
        return fused["a"] - fused["b"]

    assert gap(10) > gap(60)


def test_repeated_id_in_one_ranking_counts_once():
    fused = dict(reciprocal_rank_fusion([["a", "b", "a"]], k=20))
    assert fused["a"] == pytest.approx(1 / 21)


def test_empty_rankings_give_an_empty_result():
    assert reciprocal_rank_fusion([], k=20) == []
    assert reciprocal_rank_fusion([[], []], k=20) == []


def test_one_empty_ranking_keeps_the_other_order():
    fused = reciprocal_rank_fusion([["a", "b", "c"], []], k=20)
    assert [chunk_id for chunk_id, _ in fused] == ["a", "b", "c"]


@pytest.mark.parametrize("k", [0, -1])
def test_non_positive_k_is_rejected(k):
    with pytest.raises(ValueError, match="k must be positive"):
        reciprocal_rank_fusion([["a"]], k=k)


def test_a_weight_scales_what_its_ranking_adds():
    fused = reciprocal_rank_fusion([["a"], ["b"]], k=1, weights=[3.0, 1.0])

    assert fused == [("a", 3 / 2), ("b", 1 / 2)]


def test_a_heavier_ranking_can_reorder_the_result():
    rankings = [["x", "a"], ["b", "y"]]

    assert [i for i, _ in reciprocal_rank_fusion(rankings, k=20)] == ["x", "b", "a", "y"]
    assert [i for i, _ in reciprocal_rank_fusion(rankings, k=20, weights=[3.0, 1.0])] == [
        "x", "a", "b", "y"
    ]  # fmt: skip


@pytest.mark.parametrize("weights", [[1.0], [1.0, 1.0, 1.0], [1.0, 0.0], [1.0, -2.0]])
def test_weights_must_be_one_positive_number_per_ranking(weights):
    with pytest.raises(ValueError, match="weights"):
        reciprocal_rank_fusion([["a"], ["b"]], k=20, weights=weights)
