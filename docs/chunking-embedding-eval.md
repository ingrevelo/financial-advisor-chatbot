# Chunking and embedding models: retrieval results

Issue #92. Measured with `scripts/eval_retrieval.py` on 44 gold questions over five
reports (AAPL 2022, CSCO 2020, MSFT 2021, NTAP 2022, PEGA 2020). Raw numbers, including
precision@5, recall@8 and dense-only results, are in `tests/eval/results/retrieval.json`.

## Recommendation

Keep `text-embedding-3-small` and the 500-word chunks. Put a line with the company, ticker and
fiscal year in front of each chunk before embedding it, and store the chunk text as it is today:

```
Apple Inc. (AAPL), fiscal year 2022
```

| | Chunks | EN, all | EN, one | ES, all | ES, one | Mean | numeric@5 |
|---|---|---|---|---|---|---|---|
| Today: `text-embedding-3-small`, 500 words | 819 | 0.750 | 0.886 | 0.545 | 0.568 | 0.687 | 0.756 |
| Same, with the header | 819 | 0.818 | 0.932 | 0.545 | 0.750 | 0.761 | 0.822 |
| Best of the 46 runs: Qwen3-Embedding-0.6B, fixed-300, header | 1218 | 0.886 | 0.932 | 0.545 | 0.727 | 0.772 | 0.850 |

The header raised mean recall@5 in all 23 model and chunking pairs, by 0.077 on average
(from 0.022 to 0.125). `scripts/index_documents.py` now adds it (`embedding_text`).
Documents indexed before this change need to be indexed again. The schema and the retriever stay the same.

The best run beats the proposed setup by 0.011, which is about 2 hits out of 176.
That is too little to justify running our own model server and changing the vector size.

If the team wants to stop depending on OpenAI for embeddings, Qwen3-Embedding-0.6B had the best
average among the open models.

## How to read the tables

recall@5 is the share of questions where at least one of the five chunks returned comes from a gold
evidence page. "All" searches every report. "One" filters by company. The Spanish questions are
translations of the English ones (`tests/eval/questions_es.json`). Chunks never cross a page, and
table pages are chunked the same way in every strategy.

## Every model and chunking, with the header

| Model | Chunking | Chunks | EN, all | EN, one | ES, all | ES, one | Mean |
|---|---|---|---|---|---|---|---|
| bge-small-en-v1.5 | fixed-300 | 1218 | 0.841 | 0.886 | 0.409 | 0.477 | 0.653 |
| bge-small-en-v1.5 | fixed-500 | 819 | 0.795 | 0.864 | 0.432 | 0.545 | 0.659 |
| bge-small-en-v1.5 | fixed-800 | 615 | 0.727 | 0.841 | 0.364 | 0.477 | 0.602 |
| bge-small-en-v1.5 | semantic-p80 | 1716 | 0.841 | 0.909 | 0.273 | 0.409 | 0.608 |
| bge-small-en-v1.5 | semantic-p95 | 1128 | 0.795 | 0.909 | 0.295 | 0.432 | 0.608 |
| bge-m3 | fixed-300 | 1218 | 0.886 | 0.955 | 0.523 | 0.682 | 0.762 |
| bge-m3 | fixed-500 | 819 | 0.841 | 0.932 | 0.500 | 0.682 | 0.739 |
| bge-m3 | fixed-800 | 615 | 0.773 | 0.886 | 0.477 | 0.659 | 0.699 |
| bge-m3 | semantic-p80 | 1733 | 0.795 | 0.909 | 0.409 | 0.659 | 0.693 |
| bge-m3 | semantic-p95 | 1133 | 0.818 | 0.886 | 0.500 | 0.705 | 0.727 |
| Qwen3-Embedding-0.6B | fixed-300 | 1218 | 0.886 | 0.932 | 0.545 | 0.727 | 0.772 |
| Qwen3-Embedding-0.6B | fixed-500 | 819 | 0.864 | 0.864 | 0.477 | 0.773 | 0.744 |
| Qwen3-Embedding-0.6B | fixed-800 | 615 | 0.841 | 0.955 | 0.500 | 0.750 | 0.761 |
| Qwen3-Embedding-0.6B | semantic-p80 | 1714 | 0.818 | 0.841 | 0.636 | 0.750 | 0.761 |
| Qwen3-Embedding-0.6B | semantic-p95 | 1146 | 0.818 | 0.841 | 0.545 | 0.750 | 0.738 |
| harrier-oss-v1-0.6b | fixed-300 | 1218 | 0.795 | 0.886 | 0.523 | 0.659 | 0.716 |
| harrier-oss-v1-0.6b | fixed-500 | 819 | 0.750 | 0.864 | 0.500 | 0.705 | 0.705 |
| harrier-oss-v1-0.6b | fixed-800 | 615 | 0.773 | 0.864 | 0.477 | 0.682 | 0.699 |
| harrier-oss-v1-0.6b | semantic-p80 | 1713 | 0.795 | 0.864 | 0.523 | 0.727 | 0.727 |
| harrier-oss-v1-0.6b | semantic-p95 | 1133 | 0.818 | 0.886 | 0.636 | 0.727 | 0.767 |
| text-embedding-3-small | fixed-300 | 1218 | 0.841 | 0.932 | 0.523 | 0.750 | 0.762 |
| text-embedding-3-small | fixed-500 | 819 | 0.818 | 0.932 | 0.545 | 0.750 | 0.761 |
| text-embedding-3-small | fixed-800 | 615 | 0.773 | 0.909 | 0.477 | 0.682 | 0.710 |

## Semantic chunking

The semantic strategies cut a page where the meaning changes most between neighbouring sentences
(at the 80th or 95th percentile), with 50 to 500 words per chunk. Average over the four open models,
with and without header:

| Chunking | Mean recall@5 | Chunks |
|---|---|---|
| fixed-300 | 0.690 | 1218 |
| fixed-500 | 0.684 | 819 |
| fixed-800 | 0.662 | 615 |
| semantic-p80 | 0.646 | 1716 |
| semantic-p95 | 0.663 | 1128 |

They did not beat the fixed windows, and they cost more: every sentence has to be embedded once
just to decide where to cut. We recommend leaving the chunking as it is.

## The full-text half hurts Spanish questions

| Search | EN, all | EN, one | ES, all | ES, one |
|---|---|---|---|---|
| Hybrid (what ships), mean of 46 runs | 0.775 | 0.881 | 0.445 | 0.593 |
| Dense only, mean of 46 runs | 0.750 | 0.825 | 0.670 | 0.737 |
| Hybrid, today's model with header | 0.818 | 0.932 | 0.545 | 0.750 |
| Dense only, today's model with header | 0.818 | 0.909 | 0.750 | 0.818 |

In English the hybrid search is as good as dense or better. In Spanish it is clearly worse. The
full-text query uses the `english` configuration, so our likely explanation is that Spanish words
survive as search terms and the full-text ranking adds noise to the fusion. We have not tested a fix.
Two candidates: translate the question to English before retrieving, or skip the full-text list
when the question is not in English. This belongs to the retriever, not to ingestion.

## Limits

- 44 questions from five reports. One question moves a column by 0.023, so treat gaps under
  0.05 as noise.
- The same questions were used to compare and to choose. There is no held-out set.
- FLWS and MDRX have gold questions but are not in the company list, so their reports are not here.
- Open models ran on a laptop GPU with 6 GB, in float16 and capped at 2048 tokens.

## Reproduce

The script drops `rag.chunks`, so give it a throwaway database:

```
docker run -d --rm --name eval-db -p 127.0.0.1:5435:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:0.8.1-pg17
pip install -r api/requirements.txt -r scripts/requirements-eval.txt
python scripts/eval_retrieval.py --pdfs data/sample --database-url postgresql://postgres:postgres@127.0.0.1:5435/postgres
```

The default run covers the four open models. Add `--models openai:text-embedding-3-small` (needs
`OPENAI_API_KEY`) for the baseline, with a different `--out` so it does not overwrite the others.
