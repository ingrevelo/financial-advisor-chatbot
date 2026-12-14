# Contributing guide

How we work together on the **Financial Advisor Chatbot** repo. The goal is simple:
**never overwrite each other's work, and keep `main` always working.**

If you're new to team Git, read this top to bottom once — it's short.

---

## 1. Branching model (GitHub Flow)

We use two kinds of branch:

- **`main`** → the **stable, official** version. It must always work. **No one pushes directly to `main`.**
- **`feature/*`** → a **temporary branch per task**. You work here, and when it's ready and reviewed, it is merged into `main`.

> ## 🔒 Two hard rules for this repo
> 1. **Every change is implemented on a new branch** (`feature/*` or `fix/*`). **Never** commit or push directly to `main`.
> 2. **Every PR is reviewed before it merges.** All team members are code owners (see [`.github/CODEOWNERS`](.github/CODEOWNERS)), so GitHub requests a review from the team on every PR, and a PR needs **at least one approving review** plus **green CI** before it lands. By team convention, **@ingrevelo coordinates the merge into `main`** to keep integration orderly — but reviewing is everyone's job, and **no one merges their own unreviewed PR.**

```
main        ●────●────────────●────────────●     <- always stable
             \        /         \        /
feature/eda   ●──●──●  (merge)    \      /
                                   \    /
feature/api                         ●──●  (merge)
```

Why not write directly on `main`? Because broken code on `main` breaks the project for all four of us. On your `feature` branch you can break, experiment and fix freely; `main` only ever receives reviewed code.

---

## 2. Roles vs. features (read this)

Two different things that are easy to confuse:

- **Role / area (permanent):** one person owns a part of the project. This **is** assigned 1 person = 1 area.
- **Feature / branch (temporary):** a single, scoped task. **One role produces many features** over the project — a feature is a task, not a permanent property of a person.

> **So 1 role ≠ 1 feature.** You don't "have a feature" — you own an **area**, and inside it you keep opening **several features**, one per task.

**In practice:**
- By default, **align each feature with the owner's area** (the ingestion person opens the ingestion features, etc.). This is our main **conflict-prevention mechanism**: if everyone touches their own folders, we almost never edit the same lines of the same file.
- It's **not a cage.** If you finish your part, you can pick up a feature from another area (coordinate it in the daily sync). Some work is shared on purpose — the `/chat` **interface contract** should be agreed between the API, RAG and UI owners together.

| # | Role (area owner) | Owns | Example features |
|---|---|---|---|
| 1 | Lead / Integration & DevOps | `docker-compose.yml`, Dockerfiles, CI, PR reviews, `/chat` contract | `feature/docker-compose`, `feature/ci-setup` |
| 2 | 🔴 Ingestion – Extraction & EDA | `scripts/download_sample.py`, `scripts/extract_text.py`, `notebooks/` | `feature/eda-dataset`, `feature/pdf-extraction` |
| 3 | 🔴 Ingestion – Cleaning & Chunking | `scripts/preprocess.py` | `feature/text-cleaning`, `feature/chunking` |
| 4 | Indexing & Vector DB / Retriever | `scripts/index_documents.py`, vector store config | `feature/embeddings`, `feature/pgvector-indexing` |
| 5 | RAG pipeline & prompting | `api/app/pipeline.py` | `feature/rag-pipeline`, `feature/prompt-design` |
| 6 | API (FastAPI) | `api/` (`router.py`, `main.py`, `settings.py`) | `feature/fastapi-chat`, `feature/session-history` |
| 7 | UI & Demo | `ui/`, demo prep | `feature/chainlit-ui`, `feature/demo-prep` |

Testing (M9) and documentation are **shared responsibilities** — each role writes the tests and docs for its own area; the Lead consolidates integration tests in `tests/`.

> 🔴 Ingestion (roles 2–3) is the **critical path** — nothing in the real RAG works until documents are indexed. Those roles start first; everyone else works against sample data or mocked endpoints in parallel.

---

## 3. The day-to-day workflow (step by step)

### Once, at the start — clone the repo
```bash
git clone https://github.com/ingrevelo/financial-advisor-chatbot.git
cd financial-advisor-chatbot
```

### Every time you start a new task

**1. Update your local `main`** (start from the latest):
```bash
git checkout main
git pull origin main
```

**2. Create your feature branch** from `main`:
```bash
git checkout -b feature/pdf-extraction
```

**3. Work and save progress in commits** (several are fine):
```bash
git add .
git commit -m "feat: extract text with PyMuPDF"
```

**4. Push your branch to the remote:**
```bash
git push -u origin feature/pdf-extraction
```

**5. Open a Pull Request (PR)** on GitHub.
A PR is a request to merge your branch into `main`. GitHub shows exactly what you changed, lets a teammate review and comment, and only merges once approved. It is our quality gate before anything touches `main`.

**6. Review & merge.** A teammate reviews and requests changes if needed (you push more commits and the PR updates itself). When it's approved (at least one code-owner review) and CI is green, it's merged into `main` — **@ingrevelo coordinates the merge** by convention, and never the PR author on their own unreviewed work.

**7. Start clean for the next task:**
```bash
git checkout main
git pull origin main
```

---

## 4. Conventions

### Branch names
`feature/<short-clear-name>` — e.g. `feature/eda-dataset`, `feature/fastapi-chat`, `feature/chainlit-ui`.

### Commit messages
Short, present tense, with a type prefix:
- `feat:` a new feature
- `fix:` a bug fix
- `docs:` documentation
- `chore:` maintenance / tooling
- `test:` tests

Example: `fix: handle empty PDF pages in extraction`

### Pull Requests
- **Small and frequent** beats one huge PR at the end.
- **One PR = one task.** Don't mix "fixed the UI" with "changed ingestion" in the same PR.
- At least **one teammate reviews** before merge.

---

## 5. Merge conflicts

A **merge conflict** happens when two people edited the **same lines of the same file** on different branches, and Git can't decide which version to keep. It's not a serious error — Git is just asking you to choose.

**How we minimize them:** the role/area split above. If each person mostly touches their own folders, conflicts are rare.

**How to resolve one:** Git marks the conflicting zones in the file (`<<<<<<<`, `=======`, `>>>>>>>`). Edit by hand to keep the correct version, then:
```bash
git add <file>
git commit
```

### 🤝 Team rule — conflicts that touch someone else's branch

If your change conflicts with **another teammate's branch** (you both touched the same files), **do not resolve it alone, and do not rebase or force-merge over their work.** Instead:

1. **Notify** the owner of the other branch right away (team channel / daily sync).
2. **Resolve it together** — agree who rebases onto whom, and review the resolution as a pair so neither side's work is lost.

This matters more now that several features can touch the same modules (for example the API layer): a clean merge for *you* can silently leave someone else's open branch in conflict. When in doubt, pause and coordinate before merging.

---

## 6. Golden rules

1. **Never `push` directly to `main`.** Every change goes on a new branch, through a PR.
2. **Every PR is reviewed before it merges.** All members are code owners, so anyone can review; **@ingrevelo coordinates the merge** into `main`, and no one merges their own unreviewed PR.
3. **Always `git pull` `main`** before creating a new branch.
4. **One PR = one task**, small and reviewed.
5. **Never commit `.env`** (it's in `.gitignore`). Share credentials through a password manager, never in chat or code.
6. **Daily 15-min sync:** say which branch you're on, to avoid two people touching the same files.
7. **Conflicts with another person's branch are resolved _together_.** Notify the branch owner and fix it as a pair — never rebase, overwrite or force-merge over a teammate's branch on your own.

---

## 7. Getting help

Stuck with Git? Ask in the team channel before forcing anything (especially before `git push --force` or `git reset --hard` — those can lose work). It's always cheaper to ask first.
