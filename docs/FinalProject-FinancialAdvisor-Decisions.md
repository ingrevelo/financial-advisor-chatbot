# Final Project — Financial Advisor Chatbot
## Decision Support & Theoretical Background

> Companion document to `FinalProject-FinancialAdvisor-Context.md`.
> Purpose: give the team the **theory and the trade-offs** behind each decision we must make, so the Day-1 decision meeting is informed, not guesswork.
> Created: 2026-11-24 · César Revelo · AnyoneAI Final Project

---

## 0. How to read this document

Every decision below follows the same structure: **what it decides → the theory/terms you need → the options → trade-off table → recommendation + what data is still missing.** Terms are defined the first time they appear.

A RAG system has **two halves**, and almost every decision affects one or both:

- **Ingestion (offline):** runs once. `PDF → text → chunks → embeddings → vector DB`. Dominated by **total cost, storage, and processing time**.
- **Inference (online):** runs on every user question. `question → embed question → retrieve closest chunks → build a prompt with them → GPT answers`. Dominated by **latency, answer quality, and per-query cost**.

> **Core terms used throughout**
> - **Token:** the unit models use to count text. ≈ ¾ of an English word (100 tokens ≈ 75 words). Billing is per token.
> - **Embedding:** turning a piece of text into a list of numbers (a *vector*) that captures its **meaning**. Texts with similar meaning become vectors that sit close together.
> - **Vector / dimension:** the embedding is a vector of, e.g., 1536 numbers. Each number is a **dimension**. More dimensions = more nuance, but more memory.
> - **Chunk:** a fragment of a document (e.g. ~500 tokens). We index fragments, never whole documents.
> - **Retriever / Generator:** the *retriever* finds the relevant fragments; the *generator* (GPT) writes the answer using them.

---

## ⚠️ Corrections to the original route document (verified 2026-11-24)

Three assumptions in `FinalProject-FinancialAdvisor-Context.md` should be updated before we commit to them:

1. **Embeddings:** the route proposes `text-embedding-ada-002`. Today **`text-embedding-3-small`** is ~5× cheaper ($0.02 vs ~$0.10 per 1M tokens) **and** higher quality. There is almost no reason to use ada-002.
2. **Generator:** the route proposes `gpt-3.5-turbo`. Today **`gpt-4o-mini`** ($0.15 / $0.60 per 1M input/output tokens, 128K context) beats it on quality at similar or lower cost.
3. **Corpus sizing:** the route estimates *"50K vectors → fits Pinecone free tier"*, assuming ~5 chunks per document. That is **very optimistic** for 10-K filings (100+ pages). The real number can be **10–30× larger** and may **exceed the free tier**. See Decision 1 and the Appendix.

---

# PART A — The five team decisions

## Decision 1 — Vector database: Pinecone vs ElasticSearch

**What it decides.** Where we store hundreds of thousands of vectors and how we find, on every question, the ~5 most similar to the question's vector — fast.

**Why we need a specialized DB.** Comparing the query vector against *every* stored vector (*exact search*, O(n)) is too slow at scale. A vector DB uses an **ANN index** to do it in milliseconds.

> - **ANN (Approximate Nearest Neighbors):** instead of comparing against all vectors, it checks only a promising subset. Trades a tiny bit of accuracy for being 100–1000× faster.
> - **HNSW** (the most common algorithm): builds a layered "navigation graph" — like a road map with highways (long jumps) and streets (short jumps). Search drops from highways to streets until it reaches the right neighbor. Very fast and accurate; costs RAM.
> - **Similarity metric:** how "closeness" is measured. Most common is **cosine similarity** (the angle between vectors; ignores magnitude, keeps direction/meaning). It must be the **same** at ingestion and at query time.

### Pinecone — managed (SaaS, cloud)
- **Pros:** zero infrastructure. Create an index with an API key; they run the servers, scaling, and backups. Ideal for a team that doesn't want to spend time on DevOps.
- **Free "Starter" limits (verified 2026-11-24):** ~**2 GB storage**, ~1M read units/month, ~2M write units/month, **1 project**, up to **5 serverless indexes** in `us-east-1` (AWS). The old *"100,000 vectors"* figure is **not** on their official pages; the real cap is **storage (2 GB)**.

### ElasticSearch — self-hosted (you run it, e.g. in Docker)
- **Pros:** full control, no plan limits, data on your own machine/server, and it also does **lexical search (BM25)** — exact-word matching — which, combined with vector search, gives **hybrid search** (great when the user asks for an exact ticker like "AAPL" or a literal number). Since v8 it has native dense-vector HNSW.
- **Cons:** you manage the container, RAM (ES is heavy — several GB), indexes, and backups. More operational friction and a heavier `docker compose` for the demo.

> **BM25 (lexical search):** a classic algorithm that scores documents by **word overlap** (term frequency, term rarity, document length). It doesn't understand meaning, but it's unbeatable for proper names, codes, and exact figures — exactly where pure semantic search sometimes fails.

### The storage math that should drive this decision
- One `text-embedding-3-small` vector = **1536 dims × 4 bytes ≈ 6 KB** (before metadata).
- 2 GB / 6 KB ≈ **~300,000 vectors** as a comfortable free-tier ceiling.
- At **5 chunks/doc** → 50K vectors (~0.3 GB) → **fits easily**.
- A 100-page 10-K ≈ 60–65K tokens ≈ **~130 chunks** at 500 tokens. Even at **50 chunks/doc** average → **500K vectors ≈ 3 GB → does NOT fit** the free tier.
- **Escape lever:** `text-embedding-3-small` lets you **shorten dimensions** (the `dimensions` parameter, e.g. to 512) thanks to *Matryoshka Representation Learning* — the model is trained so the first numbers of the vector already hold the essentials, so you can truncate with little quality loss. At 512 dims each vector drops to ~2 KB → **~1M vectors in 2 GB**.

### Note on Haystack (it affects this decision)
The stack uses **Haystack** as an abstraction layer: our code talks to a `DocumentStore` and Haystack handles the backend (Pinecone *or* ElasticSearch *or* others). So **the backend choice is not a lock-in** — we can start with one and migrate with little code change.
**But:** the route document uses **Haystack 1.x** names (`PreProcessor`, `EmbeddingRetriever`, `PromptNode`). The current line is **Haystack 2.x** (~2.28), a rewrite with a different API (`DocumentSplitter`, `DocumentCleaner`, embedders, `OpenAIGenerator`, connection-based pipelines). **Follow 2.x tutorials** or we'll waste hours on examples that no longer run. (See Decision 8.)

| Criterion | Pinecone | ElasticSearch |
|---|---|---|
| Setup effort | Very low | Medium–high |
| Infra cost | Free (2 GB cap) | Free software, consumes your RAM |
| Data ceiling | ~300K vectors (~1M at dims=512) | Your disk |
| Hybrid search (lexical+vector) | Not native | Yes |
| `docker compose` demo | Lighter (external service) | Heavier (+1 large container) |

**Recommendation:** Pinecone **if** the EDA (Milestone 2) confirms the corpus fits in ~300K chunks (or if we use reduced dimensions); ElasticSearch if we want full control, hybrid search, or the corpus is large. **This decision must wait for the real size figure from Milestone 2 — do not decide blind.**

> **Outcome (2026-12-09): Postgres + pgvector.** Neither option above was kept. The vector store is the `db` service in `docker-compose.yml` (image `pgvector/pgvector`, data in a named volume):
> - It is the same Postgres the API already connects to through `DATABASE_URL`, so the stack needs no extra service and no external account.
> - It runs locally, so `docker compose up` works on a fresh clone without any key.
> - Metadata filters (`company`, `year`) are plain SQL.
>
> The comparison above is kept as the record of the original analysis.

---

## Decision 2 — User interface: Chainlit vs Streamlit vs Azure demo

**What it decides.** The ChatGPT-like front end: input box, conversation history, streaming answers (text appearing word by word), and a "sources" panel (company, year, page).

> - The UI is the *client* and talks to our *server* (FastAPI).
> - **Streaming** (text appearing token by token) improves perceived speed; it uses **WebSocket** or **SSE** (channels that keep the connection open to push data as it is generated, instead of waiting for the full response).
> - **Session state:** remembering each user's history separately.

### Chainlit — purpose-built for LLM chat apps
- **Pros:** chat UI, streaming, intermediate "steps", and the sources panel (`cl.Element`) come **out of the box** with very little code. Async (fits slow API calls). Looks professional with no frontend effort.
- **Cons:** less flexible for non-chat screens (dashboards, tables); smaller ecosystem than Streamlit.

### Streamlit — general-purpose data-app framework
- **Pros:** the team already knows it (Sprint 4), huge ecosystem, and since 1.24 it has `st.chat_message` / `st.chat_input` for decent chats.
- **Cons — important theory:** its execution model is **"full re-run"** — Streamlit **re-executes the whole script top to bottom on every interaction**. To keep history you must store it by hand in `st.session_state`, and token-by-token streaming is clumsier than in Chainlit. For a chat, you row against the framework.

### Azure Search OpenAI demo — React UI, copy-paste
- **Pros:** the most polished visually.
- **Cons:** it's React (another stack for the team), built for Azure infrastructure; adapting it to our own backend can cost more than writing one from scratch. Only worth it if someone is strong in React.

**Recommendation:** **Chainlit**, unless the team strongly values reusing Streamlit know-how. For "ChatGPT-like chatbot with a sources panel", Chainlit delivers more with less.

---

## Decision 3 — Chunking strategy

Probably the decision with the **biggest impact on answer quality**, and it's core RAG theory.

**Why chunk instead of indexing the whole document?**
1. **Embedding model limit:** it processes a maximum number of tokens per call.
2. **Semantic dilution:** putting 100 pages into **one** vector makes the embedding an "average" of everything and loses detail. A vector should represent **one idea**, not a book.
3. **Retriever precision:** handing GPT a focused 500-token fragment beats handing it 100 pages that are 99% noise (and the prompt has a limited **context window** and costs per token).

> - **Central trade-off (precision vs recall):** **small** chunks = very **precise** retrieval but **fragmented** (an idea can be cut in half). **Large** chunks = more **complete context** but more **noise** and blurrier embeddings.
> - **Overlap:** neighboring chunks **share** the last ~50 tokens of the previous one, so a sentence sitting on a boundary isn't lost — it appears whole in at least one chunk.

**Strategies, simplest to most sophisticated:**
- **Fixed size (tokens/characters) with overlap:** "every 500 tokens, 50 overlap". Simple, predictable, a good starting point. Ignores structure (can split a table).
- **By sentence / by paragraph:** respects natural text boundaries; irregular chunk sizes.
- **By page:** easy with PDFs, and the page number is useful metadata for citing — **but** 10-Ks have **financial tables** that split across pages, and breaking them destroys their meaning.
- **Recursive character splitting:** cuts at the "cleanest" separators first (section breaks → paragraphs → sentences → words) until the target size is reached. Good balance and the de-facto standard.
- **Semantic / structural:** cuts where the topic changes (by sentence similarity) or by document structure (10-K sections: *MD&A*, *Risk Factors*, *Financial Statements*). Best for structured docs like 10-Ks, but more complex.

**Metadata (not optional):** each chunk must store `{company, ticker, year, page, source_file}`. Used to (a) **cite** the source in the answer, and (b) **filter** the search ("only Apple 2022 documents") before the vector step — which sharply improves precision.

> **10-K specifics:** long, structured, full of numeric tables. A naive fixed-size cut can separate a number from its column header ("Revenue") and make it useless. Worth testing **structural/recursive** chunking and evaluating.

**How to decide it properly:** by **measuring**, not opinion. Build ~20 real questions with known answers, try 2–3 strategies (e.g. 300/50, 500/50, 800/100 tokens), and see which retrieves the correct chunks most often. Done in **Milestone 3/4**.

---

## Decision 4 — Team role split

Here the "theory" is software architecture + project management: how to split the work so people progress **in parallel** without blocking each other.

**Two classic ways to split a RAG project:**
- **By pipeline stage:** (1) Ingestion [S3 → extraction → chunking → indexing], (2) RAG pipeline [retriever + prompt + GPT], (3) API [FastAPI], (4) UI [Chainlit], (5) Infra [Docker Compose + orchestration].
- **By horizontal layer:** data / retrieval / generation / service / presentation.

**The key is the *interface contract*.** If we agree early on **how components talk** (e.g. "`/chat` takes `{question, session_id}` and returns `{answer, sources[]}`"; "the DocumentStore holds chunks with this metadata schema"), everyone can build **against that contract** without waiting for the others (using *mocks* — temporary fake responses — in the meantime).

> **Critical path:** the chain of tasks that **cannot** be parallelized because each depends on the previous one. Here it is: EDA → extraction → chunking → **indexing** → retriever. Nothing in the real RAG works until data is indexed — so **ingestion must start first**, and everyone else works against sample data or mocks in parallel.

**Git workflow (prevents team chaos):** `main` (always stable) + feature branches + Pull Requests with review. No direct pushes to `main`. Short 15-min daily sync. This is in the route's risk register for a reason: merge conflicts are the #1 problem in group projects.

**Suggested split (4 people):** 1 Ingestion+Indexing · 1 RAG pipeline+prompting · 1 API (FastAPI)+Docker · 1 UI (Chainlit)+tests+demo. The ingestion person owns the critical path and should start immediately.

---

## Decision 5 — OpenAI API key: security + cost

Two sub-topics: **handling the secret** and **controlling spend**.

### Secret handling
> **API key:** a password that identifies your account to OpenAI. Whoever holds it **spends your money.**
- **Never** in code or Git. A key leaked to a repo (even a private one) gets scraped by bots and abused within minutes.
- It lives in a **`.env`** file (local environment variables), which is in `.gitignore`. Only **`.env.example`** (variable names, empty values) goes to the repo.
- > **Environment variable:** a value that lives in the system/container, outside the code; the program reads it at runtime. Separates *configuration* from *code*.
- Share it within the team over a secure channel (password manager), **never** via chat or commit.
- In the OpenAI dashboard: set a **hard spending limit** so a buggy loop can't produce a surprise bill.

### Cost (two sources, verified 2026-11-24)
> **Two different price schemes:** **embedding** models bill only for **input** tokens (they return vectors, not text). **Generative** models bill for **both input AND output** tokens, at different rates.

- **Ingestion phase (one-time) — embeddings:**
  - `text-embedding-3-small`: **$0.02 / 1M tokens** (vs ~$0.10 for ada-002).
  - Example: 500K chunks × ~300 tokens = 150M tokens → **~$3** with 3-small (would be ~$15 with ada-002). Cheap even with a large corpus. → strong reason to use 3-small.
- **Inference phase (per query) — generation:**
  - `gpt-4o-mini`: **$0.15 / 1M input**, **$0.60 / 1M output**.
  - Example per question: ~2,500 input tokens (system + question + 5 chunks) + ~300 output ≈ **$0.0006** → **~1,600 questions per dollar**. Development spend is minimal.

> **Rate limits — RPM / TPM** = *requests per minute* / *tokens per minute*. OpenAI caps how many calls/tokens per minute your account allows. During bulk ingestion (thousands of chunks) **you will hit them**, so index **in batches** with retries and backoff. This affects ingestion time.

---

# PART B — Coupled technical decisions (decide on purpose, not by inertia)

These aren't in the "five", but they're real decisions worth deciding deliberately.

### Decision 6 — Embedding model: `ada-002` vs `text-embedding-3-small` vs `-3-large`
- `3-small` (1536 dims): better and ~5× cheaper than ada-002, and supports **dimension shortening** (less storage). **Default choice.**
- `3-large` (3072 dims): slightly higher quality, more expensive, double the storage. Only if the EDA shows `small` retrieves poorly.
- **Golden rule:** the **same** model and **same** dimensions must be used at ingestion and at query time; changing model means **reindexing everything**.

### Decision 7 — Generator model: `gpt-3.5-turbo` vs `gpt-4o-mini` vs `gpt-4o`
- `gpt-4o-mini`: excellent quality/price, 128K context → **the workhorse** for development and demo. *Note:* one 2026 guide mentions a possible retirement of the 4o family around Jan 2027 — far from the delivery date, but **confirm on OpenAI's official deprecations page** before finalizing.
- `gpt-4o` (the large one): for the final demo if we want maximum quality and the budget allows.
- **Recommended pattern:** develop and test with the *mini*; switch to the large one only for the demo.

### Decision 8 — Framework & version: Haystack 2.x (vs LangChain)
- Use **Haystack 2.x** (not 1.x): follow Deepset's official docs, not old tutorials. Component names differ from the route document.
- **Haystack vs LangChain:** Haystack is more oriented to production search/RAG *pipelines* (tidier); LangChain is broader with more examples, but more volatile. The route already chose Haystack; keeping it avoids scatter. Decide it **consciously** as a team.

---

# Decision matrix (for the Day-1 meeting)

| # | Decision | Recommendation | Missing data / condition |
|---|---|---|---|
| 1 | Vector store | **Decided: Postgres + pgvector** (originally Pinecone, or ES if corpus is large) | — |
| 2 | UI | Chainlit | — |
| 3 | Chunking | Recursive/structural, evaluate 2–3 sizes | Measure with 20 real questions |
| 4 | Roles | By stage; ingestion starts first | Number of members |
| 5 | API key / cost | `.env` + spending limit; real cost is low | Who provides the key |
| 6 | Embeddings | `text-embedding-3-small` (not ada-002) | — |
| 7 | Generator | `gpt-4o-mini` dev, `gpt-4o` demo | Verify deprecations |
| 8 | Framework | Haystack **2.x** | Confirm vs LangChain |

**The figure that unblocks almost everything is Milestone 2 (EDA):** real corpus size, % of scanned PDFs, and estimated chunk count. Decisions 1, 3, and 6 get firm answers from it.

---

# Appendix — Sizing & cost math

**Vector storage**
- 1 vector `3-small` = 1536 dims × 4 bytes ≈ **6 KB** (before metadata).
- 2 GB free tier ≈ **~300K vectors** comfortably.
- At `dimensions=512` → ~2 KB/vector → **~1M vectors in 2 GB**.
- Chunk-count scenarios (10K docs): 5/doc = 50K vec (~0.3 GB) · 50/doc = 500K vec (~3 GB) · 130/doc = 1.3M vec (~8 GB).

**Embedding (ingestion, one-time), `3-small` @ $0.02/1M tokens, ~300 tok/chunk**
- 50K chunks → 15M tok → **~$0.30**
- 500K chunks → 150M tok → **~$3**
- 1.3M chunks → ~400M tok → **~$8**

**Generation (inference), `gpt-4o-mini` @ $0.15/1M in, $0.60/1M out**
- Per query ≈ 2,500 in + 300 out ≈ **$0.0006** → **~1,600 queries/$**

---

# Sources (verified 2026-11-24)
- OpenAI API pricing — https://openai.com/api/pricing/
- text-embedding-3-small pricing (economize) — https://www.economize.cloud/resources/open-ai/pricing/text-embedding-3-small/
- Pinecone pricing — https://www.pinecone.io/pricing/
- Pinecone quotas & cost — https://docs.pinecone.io/guides/manage-cost
- Haystack 2.x docs (Deepset) — https://docs.haystack.deepset.ai/
- Haystack 2.0 RAG pipeline walkthrough — https://blog.gopenai.com/creating-a-simple-rag-pipeline-using-haystack-2-0-c84c7c660569
