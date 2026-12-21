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
 [ Retriever ] ──► Vector DB (Postgres + pgvector)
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
| Vector store | Postgres + pgvector (runs as the `db` container) |
| Embeddings | OpenAI `text-embedding-3-small` |
| Generator | OpenAI `gpt-4o-mini` (dev) / `gpt-4o` (demo) |
| API | FastAPI |
| UI | Chainlit |
| Containerization | Docker + Docker Compose |
| Data access | boto3 (AWS S3) |

> ⚠️ **Not all choices are final.** The **UI** uses **Chainlit** (built for LLM chat:
> streaming, message history and a sources panel come with it) and the **vector store** is **pgvector**. The **chunking
> strategy** and **embedding dimensions** are still **pending the EDA (Milestone 2)**.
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
├── ingestion/                  # Container for the ingestion job (packages scripts/)
│   ├── Dockerfile
│   └── requirements.txt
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
├── docker-compose.yml          # Orchestrates ui + api + db (+ ingestion job on demand)
├── docker-compose.override.yml # Local-only extras (publishes the database port)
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

| Role | Owner | Owns (folders/files) | Milestones | Depends on |
|---|---|---|---|---|
| **1 · Lead / Integration & DevOps** | Manuel ([@mfigueroa-dev](https://github.com/mfigueroa-dev)) | `docker-compose.yml`, Dockerfiles (coordination), CI, PR reviews, `/chat` interface contract | M0, M8 | — (coordinates) |
| **2 · Ingestion – Extraction & EDA** 🔴 | Everyone | `scripts/download_sample.py`, `scripts/extract_text.py`, `notebooks/` | M2, M3 | — (starts first) |
| **3 · Ingestion – Cleaning & Chunking** 🔴 | Juan Pablo ([@JuanPabloS1610](https://github.com/JuanPabloS1610)) | `scripts/preprocess.py` | M3 | Extraction (M3) |
| **4 · Indexing & Vector DB / Retriever** | Albano ([@Albanog](https://github.com/Albanog)) | `scripts/index_documents.py`, vector store config | M4 | Chunking (M3) |
| **5 · RAG pipeline & prompting** | Franccesco ([@Franccesco1907](https://github.com/Franccesco1907)) & César ([@ingrevelo](https://github.com/ingrevelo)) | `api/app/pipeline.py` | M5 | Indexed vector DB (M4) |
| **6 · API (FastAPI)** | Leo ([@leomerlo](https://github.com/leomerlo)) | `api/` (`router.py`, `main.py`, `settings.py`) | M6 | Pipeline (M5), interface contract |
| **7 · UI & Demo** | Darío ([@dariovillar1902](https://github.com/dariovillar1902)) | `ui/`, demo prep | M7, M10 | API contract (can mock early) |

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

### Run everything locally with Docker

You need Docker with Compose v2.24 or newer (`docker compose version`).

```bash
# 1. Clone the repo
git clone https://github.com/ingrevelo/financial-advisor-chatbot.git
cd financial-advisor-chatbot

# 2. Create your local secrets file (never committed)
cp .env.example .env
#   -> generate AUTH_JWT_SECRET and CHAINLIT_AUTH_SECRET as described below
#   -> add AWS and OpenAI keys only when you need real ingestion or generation

# 3. Build and start the stack
docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.accounts.yml up -d --build

# 4. Check that the services report "(healthy)"
docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.accounts.yml ps
```

Before starting the stack, generate two different secrets and paste them into
`.env`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Use one value for `AUTH_JWT_SECRET` and another for `CHAINLIT_AUTH_SECRET`.
The UI requires an account; register at `http://localhost:8501/register`, then
sign in. Conversations are saved per user in Postgres.

| Service | What it is | Open it at |
|---|---|---|
| `ui` | Chainlit chat front end | http://localhost:8501 |
| `api` | FastAPI, with the RAG pipeline inside | http://localhost:8000/health |
| `auth` | Account registration and login | Internal service |
| `db` | Postgres + pgvector, data kept in a Docker volume | `localhost:5432` (local only) |

The API uses `PIPELINE_MODE=mock` by default. OpenAI and AWS keys are only
needed for real generation and the ingestion job. The two auth secrets are
required by the full-stack command above.

> **Current status:** the containers start and answer health checks, but
> `POST /chat` is not implemented yet, so a real question returns an error.
> Until it is, use demo mode: add `UI_MOCK=true` to `.env` and restart the stack
> with the same Compose files, or turn on the demo switch in the chat settings.
> In `scripts/`, the S3 download and EDA scripts work; text extraction, chunking
> and indexing are still stubs.

Optional settings in `.env` for the Docker stack (the defaults work as they are):

| Variable | Default | Purpose |
|---|---|---|
| `UI_MOCK` | `false` | `true` starts the UI in demo mode |
| `COMPANIES_PATH` | `data/companies.json` | Company list for the UI's pickers, written by the ingestion job |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `fact` | Database credentials and name; avoid `@`, `/` and `:` in the password, it is placed inside a URL |
| `DB_PORT` | `5432` | Port where the database is published on your machine |

### Everyday commands

```bash
docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.accounts.yml logs -f auth
docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.accounts.yml up -d --build ui auth
docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.accounts.yml down

# Demo mode only: start the UI alone, without waiting for the API or the database
UI_MOCK=true docker compose up -d --no-deps ui

# Ingestion is a one-off job: it never starts with `up`
docker compose --profile ingestion run --rm ingestion
docker compose --profile ingestion run --rm ingestion python scripts/<script>.py
```

### If something does not start

| Symptom | Fix |
|---|---|
| `db` fails with "port is already allocated" | You already run Postgres on 5432: set `DB_PORT=5433` in `.env` |
| Port 8000 or 8501 is taken | Stop the other program using it, then `docker compose up -d` again |
| A service stays "unhealthy" or keeps restarting | `docker compose logs --tail 50 <service>` shows the error |
| You want an empty database | `docker compose down -v` deletes the volume; everything indexed is lost |

### Run a single service without Docker

Each command starts from the repo root, in its own terminal:

```bash
# API (needs DATABASE_URL in .env or the environment, or it will not start)
(cd api && pip install -r requirements.txt && uvicorn main:app --reload)

# UI (UI_MOCK=true starts in demo mode, without the API)
(cd ui && pip install -r requirements.txt && chainlit run app.py)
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
