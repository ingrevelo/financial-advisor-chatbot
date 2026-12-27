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
| Generator | OpenAI `gpt-6-luna` |
| API | FastAPI |
| UI | Chainlit |
| Accounts | `auth` service (FastAPI + Postgres): sign-up, login, saved conversations |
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
│   ├── app/                    # router, schemas, settings, auth, retriever, generator
│   │   └── rag/                # RAG steps: answer, citations, refusals, fusion, prompt
│   ├── tests/                  # API unit tests
│   ├── Dockerfile
│   ├── main.py                 # App entry point (uvicorn)
│   └── requirements.txt
│
├── auth/                       # Accounts service: sign-up, login, tokens (see auth/README.md)
│   ├── auth_app/
│   ├── tests/
│   ├── Dockerfile
│   └── requirements.txt
│
├── ui/                         # Chat front end (Chainlit)
│   ├── app.py                  # Chat page: starters, sources panel, demo mode
│   ├── accounts.py             # Login against the auth service
│   ├── history.py              # Saved conversations per user
│   ├── api_client.py           # HTTP client for the /chat contract
│   ├── mock_api.py             # Sample answers for demo mode
│   ├── public/                 # Theme: colors, fonts, logo
│   ├── .chainlit/config.toml   # Chainlit settings
│   ├── Dockerfile
│   └── requirements.txt
│
├── scripts/                    # Ingestion pipeline (offline), in run order
│   ├── download_sample.py      # download sample PDFs from S3
│   ├── filter_tech_docs.py     # restrict the corpus to tech_companies.csv; download one company
│   ├── download_by_ticker.py   # download PDFs by TICKER:YEAR, outside the tech list
│   ├── extract_text.py         # PDF -> one JSON per document, by page
│   ├── preprocess.py           # clean + chunk text -> JSONL
│   ├── chunk_schema.py         # frozen chunk format shared by chunking and indexing
│   ├── index_documents.py      # embed chunks -> Postgres + pgvector, writes companies.json
│   ├── eda_sample.py, quality_check.py, audit_image_pages.py, compare_extractors.py  # EDA and extraction checks
│   ├── eval_retrieval.py, eval_answers.py   # measure retrieval and answers on the gold questions
│   ├── export_openapi.py       # regenerate docs/openapi.json
│   └── requirements-*.txt      # dependencies per script group
│
├── ingestion/                  # Container for the ingestion job (packages scripts/)
│   ├── Dockerfile
│   └── requirements.txt
│
├── notebooks/                  # Exploration & analysis (EDA of one report, golden questions)
│
├── data/                       # Local data (git-ignored; only .gitkeep tracked)
│
├── tests/                      # UI, ingestion and evaluation tests; eval/ holds the gold questions
│
├── docs/                       # Project documentation (index at the end of this file)
│
├── docker-compose.yml          # ui + api + db (+ ingestion job on demand)
├── docker-compose.override.yml # Local-only: publishes the database port
├── docker-compose.accounts.yml # Adds auth service, login and saved conversations
├── .env.example                # Template for secrets/config (copy to .env)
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

You need Docker with Compose v2.24 or newer (`docker compose version`) and free ports 8000, 8501 and 5432.
Python is needed only to generate the secrets, to run the tests and to run a service without Docker. Use Python 3.11, the version the images use.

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

Paste the secrets into `.env` before step 3. Without them, Compose stops and names the missing variable.

Before starting the stack, generate two different secrets and paste them into
`.env`:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Run it twice. Use one value for `AUTH_JWT_SECRET` and another for `CHAINLIT_AUTH_SECRET`.
The UI requires an account. Open `http://localhost:8501/register`, create one, sign in and ask a question.
With the default `PIPELINE_MODE=mock` the answers are samples, which confirms the stack works.
Conversations are saved per user in Postgres.

| Service | What it is | Open it at |
|---|---|---|
| `ui` | Chainlit chat front end | http://localhost:8501 |
| `api` | FastAPI, with the RAG pipeline inside | http://localhost:8000/health |
| `auth` | Account registration and login | Internal service |
| `db` | Postgres + pgvector, data kept in a Docker volume | `localhost:5432` (local only) |

The API uses `PIPELINE_MODE=mock` by default. OpenAI and AWS keys are only
needed for real generation and the ingestion job. The two auth secrets are
required by the full-stack command above.

> **Current status:** `POST /chat` answers from the indexed reports with
> `PIPELINE_MODE=real` ([how it works](docs/rag-pipeline.md)). It needs an OpenAI
> key and the reports indexed ([indexing](docs/indexing.md)). Without them, use
> demo mode: add `UI_MOCK=true` to `.env` and restart the stack with the same
> Compose files, or turn on the demo switch in the chat settings.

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
| Port 8000 or 8501 is taken | Stop the other program using it, then run the step 3 command again |
| A service stays "unhealthy" or keeps restarting | Run the `logs` command from "Everyday commands" with `--tail 50 <service>` |
| You want an empty database | Run the `down` command from "Everyday commands" with `-v`; it deletes the volume and everything indexed |

### Load real data (needed for `PIPELINE_MODE=real`)

You need the AWS keys from AnyoneAI and an OpenAI key in `.env`. Each step reads what the one before wrote under `data/`. The stack from the first section must be running (`db`).

```bash
# 1. Download one company's reports from S3 into data/tech
docker compose --profile ingestion run --rm ingestion python scripts/filter_tech_docs.py --download NTAP --year 2022

# 2. PDF -> data/extracted/<ticker>_<year>.json
docker compose --profile ingestion run --rm ingestion python scripts/extract_text.py --input data/tech

# 3. Clean and chunk -> data/chunks/*.jsonl
docker compose --profile ingestion run --rm ingestion python scripts/preprocess.py

# 4. Embed and index into Postgres (spends OpenAI credits); writes data/companies.json
docker compose --profile ingestion run --rm ingestion python scripts/index_documents.py
```

Details: [docs/indexing.md](docs/indexing.md).

Then set `PIPELINE_MODE=real` in `.env` and recreate the API with the step 3 command. Ask about the company you indexed.

### Run the tests

From the repo root, in a Python 3.11 virtual environment (the same command CI runs):

```bash
pip install -r ui/requirements.txt -r api/requirements.txt -r auth/requirements.txt -r scripts/requirements-index.txt pytest
pytest -q
```

Expect about 900 passed and 18 skipped. The settings tests read your `.env`, so a filled `.env` makes a few fail (with only the two auth secrets set, 1 fails). Move `.env` aside for the run: `mv .env .env.bak && pytest -q; mv .env.bak .env`.

### Run a single service without Docker

Each command starts from the repo root, in its own terminal:

```bash
# API (needs DATABASE_URL in .env or the environment, or it will not start)
(cd api && pip install -r requirements.txt && uvicorn main:app --reload)

# UI (UI_MOCK=true starts in demo mode, without the API)
(cd ui && pip install -r requirements.txt && chainlit run app.py)
```

Without `AUTH_URL` the UI starts without login. To test login, also run the `auth` service and set `AUTH_URL`, `CHAINLIT_AUTH_SECRET` and `HISTORY_DATABASE_URL` for the UI; the API needs `AUTH_REQUIRED=true` and the same `AUTH_JWT_SECRET` as `auth`.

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
