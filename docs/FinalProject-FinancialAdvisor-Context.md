# Final Project — Financial Advisor Chatbot
## AnyoneAI ML Developer Career · Context & Work Route

---

## 1. What we are building

A **RAG (Retrieval-Augmented Generation)** chatbot that answers questions about NASDAQ public companies. The user asks a question in natural language; the system searches a database of ~10,000 financial PDF documents, retrieves the most relevant passages, and passes them to GPT to produce a grounded, accurate answer.

This is the same pattern used by enterprise financial platforms like FinChat.io.

---

## 2. Architecture (RAG pattern)

```
User question
      │
      ▼
  [FastAPI]  ◄──── UI (ChatGPT-like interface)
      │
      ▼
  [Retriever]  ──► Vector DB (Pinecone / ElasticSearch)
      │                 ▲
      │                 │  (indexed at ingestion time)
      │            [PDF documents]
      │              S3 bucket
      ▼
  Top-N relevant text chunks
      │
      ▼
  [Generator — OpenAI GPT]
      │
      ▼
  Final answer  ──► User
```

**Two separate phases:**
- **Ingestion** (run once / periodically): S3 → PDF extraction → chunking → embeddings → vector DB
- **Inference** (real-time): question → retrieve chunks → prompt GPT → answer

---

## 3. Technology stack decisions

| Component | Chosen tool | Rationale |
|-----------|-------------|-----------|
| PDF extraction | PyMuPDF (`fitz`) or `pdfplumber` | Best text quality vs speed tradeoff |
| Chunking & indexing | **Haystack** `DocumentStore` pipeline | Native RAG support, integrates with OpenAI |
| Vector store | **Pinecone** (cloud) or **ElasticSearch** (local) | Pinecone = zero infra; ES = full control |
| Embeddings | `text-embedding-ada-002` (OpenAI) or `sentence-transformers` | ada-002 is highest quality |
| Generator | **OpenAI GPT-3.5-turbo / GPT-4** | Required by project brief |
| API | **FastAPI** | Established in sprint 4 |
| UI | **Chainlit** or **Streamlit** | Chainlit gives native ChatGPT-like UX out of the box |
| Containerization | **Docker + Docker Compose** | Required deliverable |
| Data access | `boto3` (AWS S3) | Dataset in S3 |
| Optional search | **SerpAPI** or **DuckDuckGo Search** | Internet news enrichment |

**Recommended first choice:** Pinecone (free tier covers ~10K docs) + Chainlit UI + Haystack pipeline.

---

## 4. Dataset

- **Location:** `s3://anyoneai-datasets/nasdaq_annual_reports/`
- **Contents:** Annual reports + 10-K statements, last 5 years, ~2,600 NASDAQ companies (~10,000 PDFs)
- **Access credentials:** Stored in `.env` file (provided by AnyoneAI — do NOT commit to git)

`.env.example`:
```
AWS_ACCESS_KEY_ID=<provided_by_anyoneai>
AWS_SECRET_ACCESS_KEY=<provided_by_anyoneai>
AWS_S3_BUCKET=anyoneai-datasets
AWS_S3_PREFIX=nasdaq_annual_reports/
OPENAI_API_KEY=<your_openai_key>
PINECONE_API_KEY=<your_pinecone_key>
PINECONE_ENV=<your_pinecone_environment>
```

---

## 5. Work route — Milestones breakdown

### Milestone 0 — Setup (Day 1-2)
**Goal:** Everyone can run the project skeleton.

- [ ] Create GitHub repo (name: `financial-advisor-chatbot`)
- [ ] Define branch strategy: `main` (stable) + `develop` + feature branches
- [ ] Create folder structure (see section 6)
- [ ] Add `.gitignore`, `.env.example`, `README.md`
- [ ] Set up Docker Compose skeleton (services: api, ui, vectordb)
- [ ] Distribute roles among team members
- [ ] Draw architecture diagram together and commit it

**Risk:** Low. Skip over-engineering the structure.

---

### Milestone 1 — State-of-the-art review (Day 2-4, parallel with M0)
**Goal:** Understand RAG before coding it.

Key reads (prioritized):
1. Haystack Tutorial: Generative QA with RAG (most directly relevant)
2. Lil'Log: Open-Domain Question Answering System
3. Haystack Tutorial: Preprocessing Documents
4. Papers with Code: Generative QA

**Output:** 1-page internal decision doc: chosen stack + architecture justification.

**Risk:** Low. Timebox to 2 days max — do not get lost in papers.

---

### Milestone 2 — EDA & Dataset evaluation (Day 3-5) ⚠️ HIGH RISK
**Goal:** Understand the data before building anything on top of it.

- [ ] Write `scripts/download_sample.py` — download 50-100 PDFs from S3 to explore
- [ ] Measure: total files, size distribution, page count distribution
- [ ] Test PDF extraction on a sample: PyMuPDF vs pdfplumber
- [ ] Identify bad PDFs: scanned images (need OCR?), corrupted files, empty pages
- [ ] Understand folder/file naming structure in S3
- [ ] Measure extraction speed → estimate total ingestion time for all 10K docs

**Output:** EDA notebook with stats + chosen extraction library justified.

**Risk:** HIGH. Scanned PDFs require OCR (Tesseract) which is 10-100x slower.
If >20% are scanned images, flag to mentor immediately and add OCR to the plan.

---

### Milestone 3 — Data processing pipeline (Day 5-10) ⚠️ HIGH RISK
**Goal:** All documents extracted, cleaned, chunked, and ready to index.

- [ ] `scripts/extract_text.py` — download all PDFs from S3, extract text, save as `.json`
- [ ] `scripts/preprocess.py` — clean text: remove headers/footers, page numbers, boilerplate
- [ ] `scripts/chunk.py` — split into chunks of ~500 tokens with ~50-token overlap
  - Strategies to test: by page, by paragraph, fixed-size sliding window
  - Haystack `PreProcessor` handles this natively
- [ ] Save chunks with metadata: `{company, ticker, year, page, source_file}`
- [ ] Run on the full dataset — this will take hours; run overnight

**Output:** Processed chunks folder + ingestion time benchmark.

**Risk:** HIGH. Chunking strategy directly impacts retrieval quality.
Test 2-3 strategies with 10 real questions before full ingestion.

---

### Milestone 4 — Search database / indexing (Day 8-12)
**Goal:** All chunks indexed in the vector store with embeddings.

- [ ] Set up Pinecone index (or ElasticSearch via Docker)
- [ ] `scripts/index_documents.py` — load chunks → generate embeddings → upsert to vector DB
- [ ] Configure Haystack `DocumentStore` + `EmbeddingRetriever`
- [ ] Test retrieval: ask 10 real financial questions, check if the passages are relevant
- [ ] Tune `top_k` parameter (how many chunks to retrieve)

**Output:** Populated vector DB + retrieval quality test report.

**Cost estimate:** 10K docs × 5 chunks/doc × 300 tokens/chunk ≈ 15M tokens → ~$1.50 with ada-002.
Budget for $5-10 total API cost during development.

---

### Milestone 5 — Financial Advisor Chatbot / RAG pipeline (Day 10-15)
**Goal:** End-to-end Q&A working in a Python script before the API.

- [ ] Build Haystack or LangChain RAG pipeline:
  - `Retriever` → fetch top-K chunks from vector DB
  - `PromptNode` / `LLMChain` → build prompt with question + chunks → call GPT
- [ ] Design the system prompt:
  ```
  You are a financial advisor assistant. Answer questions about NASDAQ companies
  using only the provided document excerpts. If the answer is not in the documents,
  say so clearly. Always cite the source document (company, year, page).
  ```
- [ ] Test with 20+ real financial questions:
  - "What was Apple's revenue in fiscal year 2022?"
  - "What are the main risks mentioned in Tesla's 10-K?"
  - "What is Microsoft's cloud revenue growth rate?"
- [ ] Handle edge cases: question not in documents, ambiguous company names
- [ ] Optional: conversation memory (store last N exchanges per session)

**Output:** Working `pipeline.py` that takes a question and returns answer + source citations.

**Risk:** Medium. Prompt engineering takes iteration.
Use GPT-3.5-turbo for all testing; switch to GPT-4 only for final demo if budget allows.

---

### Milestone 6 — FastAPI (Day 13-16)
**Goal:** HTTP API wrapping the RAG pipeline.

Endpoints:
```
POST /chat          → { question, session_id } → { answer, sources }
GET  /health        → { status: "ok" }
GET  /companies     → list of indexed companies (optional, good for UI autocomplete)
```

- [ ] Wire RAG pipeline into FastAPI app
- [ ] Add session/conversation history (Redis or in-memory dict keyed by `session_id`)
- [ ] Add input validation with Pydantic
- [ ] Containerize API with Dockerfile

---

### Milestone 7 — UI (Day 15-18)
**Goal:** ChatGPT-like interface connected to the API.

**Option A — Chainlit (recommended):** Native chat UI for LLM apps, minimal code.
**Option B — Streamlit:** Familiar from previous work; works well.
**Option C — Azure Search OpenAI demo UI:** React-based, copy-paste as instructed.

Must show:
- [ ] Conversation history
- [ ] Source documents panel (company, year, page number)
- [ ] Loading indicator while waiting for answer
- [ ] Containerized with Dockerfile

---

### Milestone 8 — Docker Compose integration (Day 16-19)
**Goal:** `docker compose up` starts the entire system.

```yaml
services:
  api:            # FastAPI RAG pipeline
  ui:             # Chainlit or Streamlit
  elasticsearch:  # Only if using local vector DB instead of Pinecone
```

- [ ] All services communicate over Docker network
- [ ] `.env` file holds all secrets (never committed to git)
- [ ] `docker compose up` → system ready in under 2 minutes

---

### Milestone 9 — Tests (Optional but recommended)
- [ ] Unit test: PDF extraction on a known document
- [ ] Unit test: chunking produces expected number of chunks
- [ ] Integration test: retriever returns relevant results for a known question
- [ ] Integration test: API `/chat` endpoint returns 200 with an answer

---

### Milestone 10 — Demo prep & presentation (Final days)
- [ ] Record a 5-min backup demo video
- [ ] Prepare 5-10 showcase questions that demonstrate the system well
- [ ] Final adjustments based on peer feedback session
- [ ] Build slide deck: problem → architecture → demo → results → learnings

---

## 6. Recommended repository structure

```
financial-advisor-chatbot/
├── api/
│   ├── app/
│   │   ├── pipeline.py        # RAG pipeline (retriever + generator)
│   │   ├── router.py          # FastAPI routes
│   │   └── settings.py        # Config loaded from env vars
│   ├── Dockerfile
│   ├── main.py
│   └── requirements.txt
├── ui/
│   ├── app.py                 # Chainlit or Streamlit UI
│   ├── Dockerfile
│   └── requirements.txt
├── scripts/
│   ├── download_sample.py     # Download N PDFs from S3 for EDA
│   ├── extract_text.py        # Bulk PDF → text extraction
│   ├── preprocess.py          # Cleaning and chunking
│   └── index_documents.py     # Push chunks to vector DB
├── notebooks/
│   └── 01_EDA.ipynb           # Dataset exploration and analysis
├── data/
│   └── .gitkeep               # Folder tracked; content in .gitignore
├── tests/
├── docker-compose.yml
├── .env.example               # Template — never commit the real .env
├── .gitignore
└── README.md
```

---

## 7. Risk register

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Many PDFs are scanned images (no selectable text) | Medium | High | Test on 100-doc sample first; if >20% scanned, add pytesseract OCR or skip them |
| Extraction takes >8h for all 10K docs | Medium | Medium | Run overnight with multiprocessing; process in batches with checkpointing |
| Retrieval quality is poor (wrong chunks returned) | Medium | High | Experiment with chunk size, overlap, and top_k; evaluate with 20+ test questions |
| OpenAI API costs exceed budget | Low | Medium | Use GPT-3.5-turbo for dev; set spending limit in OpenAI dashboard |
| Pinecone free tier limits (100K vectors) | Low | Medium | ~10K docs × 5 chunks = 50K vectors — within free tier |
| Team coordination / merge conflicts | Medium | Medium | Feature branches + PR reviews; daily 15-min sync |

---

## 8. Key decisions to make with the team (Day 1)

1. **Vector store:** Pinecone (cloud, free, easy setup) vs ElasticSearch (local, full control)
2. **UI framework:** Chainlit (fastest) vs Streamlit (most familiar) vs Azure demo UI (most polished)
3. **Chunk strategy:** by page vs fixed-size sliding window (evaluate in EDA)
4. **Role split:** who owns ingestion pipeline / RAG pipeline / API / UI
5. **OpenAI key:** who provides it; share securely via `.env` — never via chat or code

---

## 9. Minimum viable demo (what must work for Demo Day)

1. User types a question about a NASDAQ company in the UI
2. System retrieves relevant passages from the indexed documents
3. GPT generates a coherent answer citing the source documents
4. Response appears in the chat interface within ~10 seconds
5. The whole system runs with `docker compose up`

Everything else (internet search, conversation memory, company autocomplete) is bonus.

---

*Created: 2026-11-24 | César Revelo | AnyoneAI Final Project*
