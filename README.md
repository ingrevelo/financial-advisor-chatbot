# Financial Advisor Chatbot 🏦🤖

A **RAG (Retrieval-Augmented Generation)** chatbot that answers natural-language
questions about NASDAQ public companies. It searches a database of ~10,000
financial PDF documents (annual reports / 10-K filings), retrieves the most
relevant passages, and passes them to GPT to produce a grounded, cited answer.

> **AnyoneAI — ML Developer Career · Final Project**

---

## 📑 Table of contents
- [Architecture](#-architecture)
- [Tech stack](#-tech-stack)
- [Repository structure](#-repository-structure)
- [Role split (task assignment)](#-role-split-task-assignment)
- [Getting started](#-getting-started)
- [Git workflow](#-git-workflow)
- [Milestones](#-milestones)
- [Documentation](#-documentation)

---

## 🏗 Architecture

```
User question
      │
      ▼
   [ UI ]  (ChatGPT-like — Chainlit)
      │
      ▼
 [ FastAPI ]
      │
      ▼
 [ Retriever ] ──► Vector DB (Pinecone / ElasticSearch)
      │                 ▲
      │                 │ (indexed once at ingestion time)
      ▼            [ PDF documents in S3 ]
 Top-N relevant chunks
      │
      ▼
 [ Generator — OpenAI GPT ]
      │
      ▼
 Final answer + sources ──► User
```

**Two phases:**
- **Ingestion (offline, run once):** `S3 → PDF extraction → chunking → embeddings → vector DB`
- **Inference (online, per question):** `question → retrieve chunks → prompt GPT → answer`

---

## 🧰 Tech stack

| Component | Tool |
|---|---|
| PDF extraction | PyMuPDF / pdfplumber |
| RAG framework | Haystack **2.x** |
| Vector store | Pinecone / ElasticSearch *(pending EDA)* |
| Embeddings | OpenAI `text-embedding-3-small` |
| Generator | OpenAI `gpt-4o-mini` (dev) / `gpt-4o` (demo) |
| API | FastAPI |
| UI | Chainlit |
| Containerization | Docker + Docker Compose |
| Data access | boto3 (AWS S3) |

> ⚠️ **Not all choices are final.** The **UI** uses **Chainlit** (built for LLM chat:
> streaming, message history and a sources panel come with it). The **vector store** (Pinecone / ElasticSearch), **chunking
> strategy** and **embedding dimensions** are **pending the EDA (Milestone 2)**.
> See [`docs/`](docs/) for the full rationale.

---

## 📁 Repository structure

```
financial-advisor-chatbot/
├── api/                        # FastAPI service (inference)
│   ├── app/
│   │   ├── __init__.py
│   │   ├── pipeline.py         # RAG pipeline: retriever + generator
│   │   ├── router.py           # HTTP routes
│   │   ├── schemas.py          # /chat contract: request, stream events, errors
│   │   └── settings.py         # Config loaded from environment variables
│   ├── tests/                  # API unit tests (pytest api/tests)
│   ├── Dockerfile
│   ├── main.py                 # App entry point (uvicorn)
│   └── requirements.txt
│
├── ui/                         # Chat front end (Chainlit)
│   ├── app.py                  # Chat page: starters, sources panel, demo mode
│   ├── api_client.py           # HTTP client for the /chat contract
│   ├── mock_api.py             # Sample answers until the API is ready
│   ├── public/                 # Theme: colors, fonts, logo (custom.css, theme.json)
│   ├── .chainlit/config.toml   # Chainlit settings
│   ├── Dockerfile
│   └── requirements.txt
│
├── scripts/                    # Ingestion pipeline (offline)
│   ├── download_sample.py      # M2 · download sample PDFs from S3 for EDA
│   ├── filter_tech_docs.py     # M2 · restrict the corpus to the tech companies
│   ├── tech_companies.csv      # M2 · technology companies in scope
│   ├── extract_text.py         # M3 · bulk PDF -> text
│   ├── preprocess.py           # M3 · clean + chunk text
│   └── index_documents.py      # M4 · embed chunks -> vector DB
│
├── notebooks/                  # Exploration & analysis
│   ├── 01_eda_netapp_fy2022.ipynb      # M2 · EDA of one report + analyst questions
│   └── golden_questions_ntap_2022.json # Questions, expected answers and evidence
│
├── data/                       # Local data (git-ignored; only .gitkeep tracked)
│   └── .gitkeep
│
├── tests/                      # Unit + integration tests
│   └── __init__.py
│
├── docs/                       # Project documentation
│   ├── FinalProject-FinancialAdvisor-Context.md       # full work route (10 milestones)
│   ├── FinalProject-FinancialAdvisor-Decisions.md     # decision support (EN)
│   └── FinalProject-FinancialAdvisor-Decisions-ES.md  # decision support (ES)
│
├── docker-compose.yml          # Orchestrates api + ui (+ optional vector DB)
├── .env.example                # Template for secrets/config (copy to .env)
├── .gitignore
└── README.md
```

---

## 👥 Role split (task assignment)

The project is split **by pipeline stage** across a **7-person team** so members can work in parallel.
The key is the **interface contract**: the API's `/chat` endpoint takes
`{question, session_id}` and returns `{answer, sources[]}` — agreeing on this
early lets the UI and the RAG pipeline be built against mocks independently.

| Role | Owns (folders/files) | Milestones | Depends on |
|---|---|---|---|
| **1 · Lead / Integration & DevOps** | `docker-compose.yml`, Dockerfiles (coordination), CI, PR reviews, `/chat` interface contract | M0, M8 | — (coordinates) |
| **2 · Ingestion – Extraction & EDA** 🔴 | `scripts/download_sample.py`, `scripts/extract_text.py`, `notebooks/` | M2, M3 | — (starts first) |
| **3 · Ingestion – Cleaning & Chunking** 🔴 | `scripts/preprocess.py` | M3 | Extraction (M3) |
| **4 · Indexing & Vector DB / Retriever** | `scripts/index_documents.py`, vector store config | M4 | Chunking (M3) |
| **5 · RAG pipeline & prompting** | `api/app/pipeline.py` | M5 | Indexed vector DB (M4) |
| **6 · API (FastAPI)** | `api/` (`router.py`, `main.py`, `settings.py`) | M6 | Pipeline (M5), interface contract |
| **7 · UI & Demo** | `ui/`, demo prep | M7, M10 | API contract (can mock early) |

**Testing (M9)** and **documentation** are shared responsibilities — each role writes the tests and docs for its own area; the Lead consolidates integration tests in `tests/`.

> 🔴 **Ingestion (roles 2–3) is the critical path** — nothing in the real RAG works
> until documents are indexed, so those roles start on Milestone 2 immediately.
> Everyone else works against sample data or mocked endpoints in the meantime.
>
> **Phased allocation** (so no one is idle): early (M0–M3) most hands on
> ingestion/EDA while API/RAG/UI do the state-of-the-art review (M1) and build
> against mocks; mid (M4–M6) RAG and API ramp up once indexing is done; final
> (M7–M10) UI, integration, tests and demo converge.

---

## 🚀 Getting started

```bash
# 1. Clone the repo
git clone https://github.com/ingrevelo/financial-advisor-chatbot.git
cd financial-advisor-chatbot

# 2. Create your local secrets file (never committed)
cp .env.example .env
#   -> fill in AWS and OpenAI keys; DATABASE_URL is required or the API won't start

# 3a. Run the whole system with Docker (once the services are implemented)
docker compose up

# 3b. Or run a single service locally for development
#   API:  cd api && pip install -r requirements.txt && uvicorn main:app --reload
#   UI:   cd ui  && pip install -r requirements.txt && chainlit run app.py
#         (UI_MOCK=true starts in demo mode, without the API)
```

> ⚠️ **Never commit the real `.env` file.** It holds API keys; it is listed in
> `.gitignore`. Share secrets with the team through a password manager, not chat.

---

## 🌱 Git workflow

> **Repo rules:** every change is implemented on a **new branch** (never commit directly to
> `main`), and **only the owner (@ingrevelo) merges Pull Requests into `main`**.

- `main` → always stable. **No direct pushes.**
- Feature branches → `feature/<short-name>` (e.g. `feature/pdf-extraction`).
- Open a **Pull Request**; teammates review, and **@ingrevelo** performs the merge.
- Keep PRs small; sync for ~15 min daily to avoid merge conflicts.
- Full workflow in [`CONTRIBUTING.md`](CONTRIBUTING.md).

---

## 🗺 Milestones

| # | Milestone | Risk |
|---|---|---|
| 0 | Setup (repo, structure, Docker skeleton) | Low |
| 1 | State-of-the-art RAG review | Low |
| 2 | **EDA & dataset evaluation** | 🔴 High |
| 3 | **Data processing (extract, clean, chunk)** | 🔴 High |
| 4 | Vector DB indexing | Medium |
| 5 | RAG pipeline (retriever + GPT) | Medium |
| 6 | FastAPI | Low |
| 7 | UI (Chainlit) | Low |
| 8 | Docker Compose integration | Medium |
| 9 | Tests | Optional |
| 10 | Demo & presentation | — |

Full details in [`docs/FinalProject-FinancialAdvisor-Context.md`](docs/FinalProject-FinancialAdvisor-Context.md).

---

## 📚 Documentation

- **Work route (10 milestones):** [`docs/FinalProject-FinancialAdvisor-Context.md`](docs/FinalProject-FinancialAdvisor-Context.md)
- **API reference (`/chat` contract, stream events, errors):** [`docs/api.md`](docs/api.md) · OpenAPI spec: [`docs/openapi.json`](docs/openapi.json) · [Swagger UI online](https://ingrevelo.github.io/financial-advisor-chatbot/api/)
- **Decision support + theory (EN):** [`docs/FinalProject-FinancialAdvisor-Decisions.md`](docs/FinalProject-FinancialAdvisor-Decisions.md)
- **Decision support + theory (ES):** [`docs/FinalProject-FinancialAdvisor-Decisions-ES.md`](docs/FinalProject-FinancialAdvisor-Decisions-ES.md)
- **Meeting notes:** [Google Drive folder](https://drive.google.com/drive/folders/1_5atkVYcP6tmHolvVYcss5c03Uc1onPB?usp=drive_link)
