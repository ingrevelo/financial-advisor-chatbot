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
3. RRF merges both lists: each chunk earns `1 / (RRF_K + rank)` per list it appears in.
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

The boost is off by default. The PoC measured 0.03 as the best value with `RRF_K=20` (recall@5 0.836 → 0.869), but with another question classifier. Turn it on after measuring it with the real index.

## Settings

| Variable | Default | What it changes |
|---|---|---|
| `TOP_K` | 5 | Chunks returned per question |
| `RRF_K` | 20 | RRF constant: smaller gives more weight to the first places |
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

`build_retriever` opens the connection pool and returns the retriever. It is not wired into `build_pipeline` yet: the real pipeline also needs the generator (ING-7).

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
