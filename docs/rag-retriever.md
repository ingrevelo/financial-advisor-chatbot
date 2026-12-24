# Hybrid retriever (ING-6)

The retriever finds the `top_k` passages of `rag.chunks` that best answer a question. It runs two searches in Postgres and merges them with Reciprocal Rank Fusion (RRF). The PoC that chose this design is in [`poc-parte3/`](poc-parte3/).

| Module | What it holds |
|---|---|
| [`api/app/retriever.py`](../api/app/retriever.py) | `HybridRetriever`: the SQL, the fusion and the result |
| [`api/app/embedding.py`](../api/app/embedding.py) | `QueryEmbedder`: the question's embedding, with OpenAI |
| [`api/app/rag/fusion.py`](../api/app/rag/fusion.py) | `reciprocal_rank_fusion` |
| [`api/app/rag/table_boost.py`](../api/app/rag/table_boost.py) | The question classifier and the table boost |
| [`api/app/pipeline.py`](../api/app/pipeline.py) | `build_retriever(settings)`: builds it at startup |

## How a question is searched

1. The question is embedded once, with the same model and dimensions used to index (`OPENAI_EMBEDDING_MODEL`, `OPENAI_EMBEDDING_DIMENSIONS`).
2. Two searches run in one transaction, with the same `ticker`/`year` filters. Each returns 50 candidates.
   - **Dense:** cosine distance to `embedding`, on the HNSW index.
   - **Full text:** `content_tsv` against the question's words joined with OR, ranked with `ts_rank`. A chunk needs at least one word, not all of them, as with BM25 in the PoC.
3. RRF merges both lists: each chunk earns `RRF_DENSE_WEIGHT / (RRF_K + rank)` in the dense list and `1 / (RRF_K + rank)` in the full-text one.
4. With the table boost on, matching tables get 0.03 more (see below).
5. The best `TOP_K` are read back. Each `RetrievedChunk` carries `company`, `ticker`, `year`, `page` and `source_file` for the citations. `score` is the cosine similarity, also for chunks only the full-text search found, as [`rag-contract.md`](rag-contract.md) defines it.

Before searching, the transaction runs `SET LOCAL hnsw.iterative_scan = relaxed_order`. Without it, a filtered search can return fewer chunks than asked ([`indexing.md`](indexing.md)). It needs pgvector 0.8 or later.

## Table boost

Indexing labels each financial statement table with `statement_type`: `income_statement`, `balance_sheet`, `cash_flow` or `equity` ([`FACT-Chunk-Schema.md`](FACT-Chunk-Schema.md)). A keyword list classifies the question, in English and Spanish:

| The question mentions | Class |
|---|---|
| revenue, net sales, net income, EPS, ingresos, facturó | `income_statement` |
| assets, liabilities, debt, inventory, deuda, activos | `balance_sheet` |
| cash flow, capital expenditures, operating activities, flujo de caja | `cash_flow` |
| stockholders' equity, dividends, buybacks, dividendos | `equity` |

Tables of that class get 0.03 added to their RRF score. With `RRF_K=20`, first place in one search is worth 1/21 ≈ 0.048. The boost moves up a table that was close to the top. It does not filter: text chunks stay in the ranking. A question with no class, or with two ("revenue and debt"), gets no boost.

The boost is off by default. The PoC measured 0.03 as the best value with `RRF_K=20` (recall@5 0.836 → 0.869), but with another question classifier.

### Measured with the real index (2026-12-23)

`scripts/eval_answers.py` over the full index (203 reports, 54,007 chunks, 936 table chunks with `statement_type`), 65 questions, judge `gpt-6-sol`. `TABLE_BOOST_ENABLED` and `TOP_K` were set in the environment. With `--filters ui` each configuration ran twice; with `--filters none`, once. The verdict of every question is in [`tests/eval/results/boost_topk_grid.json`](../tests/eval/results/boost_topk_grid.json).

| Configuration | Judge score, `ui` (run 1 / 2) | Evidence page returned | Judge score, `none` |
|---|---|---|---|
| `TOP_K=5`, boost off (default) | 89.2% / 89.2% | 90.8% | 66.2% |
| `TOP_K=5`, boost on | 88.5% / 87.7% | 90.8% | 63.8% |
| `TOP_K=8`, boost off | 88.5% / 87.7% | 93.8% | 64.6% |
| `TOP_K=8`, boost on | 88.5% / 89.2% | 95.4% | 63.8% |

No configuration beats the default. The same configuration moves up to 1 point between two runs, and no difference in the table is larger than that.

- `TOP_K=8` returns the evidence page of two more questions (`msft_2021_q9`, `csco_2020_q4`). The first is still answered wrong, and the second was already correct.
- With `TOP_K=5`, the boost lowers three questions in both runs: `ntap_2022_q2` loses its evidence page, and `ntap_2022_q5` and `qcom_2021_q3` go from correct to partially correct.
- `msft_2021_q8` (cash flow statement) does not get its evidence page with any of the four.

Both defaults stay: `TOP_K=5` and `TABLE_BOOST_ENABLED=false`. Limits: two runs per configuration, and few of the 65 questions depend on a table, so a small effect would not show.

## Why the dense list weighs double, and the full-text search skips the company and the year

Measured on 2026-12-21 over the real index (203 reports, 54,007 chunks), with the company and year of each question as filters. The gold questions of the five reports that are indexed (48 grounded questions, hit = an evidence page among the first *k* chunks), and five questions that failed in the demo with the mentor (rank of the chunk that holds the figure):

| Fusion | gold hit@1 | hit@3 | hit@5 | hit@10 | demo cases (ranks) |
|---|---|---|---|---|---|
| Before: equal weights, full text over the whole question | 48% | 75% | 92% | 96% | 12, 4, 6, 9, 5 |
| Dense only | 44% | 71% | 88% | 94% | 1, 1, 1, 6, 3 |
| Dense x2, full text without company and year (now) | 52% | 79% | **94%** | 94% | **2, 1, 1, 1, 1** |

The full-text search ORs every word of the question, so "Pega", "2016", "total" or "countries" match thousands of chunks of the same report and push the passage that has the figure down. Both words are already filters (see `resolve_filters` in [rag-pipeline.md](rag-pipeline.md)), so the full-text search gets the question without them (`CompanyDirectory.without_mentions`). The dense search still embeds the whole question. Without a filter the same questions reach only hit@5 = 56%, which is why the company and year of the question matter more than any setting here.

## Settings

| Variable | Default | What it changes |
|---|---|---|
| `TOP_K` | 5 | Chunks returned per question |
| `RRF_K` | 20 | RRF constant: smaller gives more weight to the first places |
| `RRF_DENSE_WEIGHT` | 2.0 | How many times more the dense ranking counts than the full-text one |
| `TABLE_BOOST_ENABLED` | `false` | `true` turns on the table boost |
| `DATABASE_URL` | required | Postgres with `rag.chunks` |
| `OPENAI_API_KEY` | required in real mode | For the question's embedding |

## Errors

| Failure | `RagError` code |
|---|---|
| OpenAI rate limit | `upstream_rate_limited` |
| Embedding takes longer than 10 s | `upstream_timeout` |
| Any other OpenAI failure | `retrieval_error` |
| Database error, or no free connection in 10 s | `retrieval_error` |

The message tells the user what to do. The error detail goes to the log only.

## Use

`build_retriever` opens the connection pool and returns the retriever. The [real pipeline](rag-pipeline.md) calls it on its first question.

```python
retriever = await build_retriever(get_settings())
chunks = await retriever.retrieve("What were Apple's net sales in 2022?", RetrievalFilters(ticker="AAPL", year=2022))
await retriever.aclose()  # at shutdown
```

## Tests

```bash
pytest api/tests/test_retriever.py api/tests/test_rag_table_boost.py api/tests/test_rag_fusion.py api/tests/test_embedding.py
```

They fake Postgres and OpenAI: no database or API key needed.

[`test_retriever_pg.py`](../api/tests/test_retriever_pg.py) runs the SQL against a real pgvector, with hand-made vectors and no OpenAI. It runs only when `TEST_DATABASE_URL` is set, and it drops `rag.chunks`: use a throwaway container.

```bash
docker run -d --name fact-retriever-test -p 5434:5432 -e POSTGRES_PASSWORD=postgres pgvector/pgvector:0.8.1-pg17
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5434/postgres pytest api/tests/test_retriever_pg.py
docker rm -f fact-retriever-test
```

## Pending

- Measure recall@5 and numeric@5 over [`tests/eval/`](../tests/eval/), with the 7 companies indexed. ING-6 asks for recall@5 ≥ 0.82 and numeric@5 ≥ 0.83. Compare with the boost on and off. It needs a real `OPENAI_API_KEY`.
