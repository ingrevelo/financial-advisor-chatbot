# =====================================================================
# Dockerfile for the ingestion job (one-off batch, not a server).
# Build context is the REPO ROOT so the image can package scripts/.
# Run it with:
#   docker compose --profile ingestion run --rm ingestion [command]
# =====================================================================
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY ingestion/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# uid 1000 usually matches the host user, so files written to the
# bind-mounted ./data stay owned by you.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/data \
    && chown app:app /app/data

COPY --chown=app:app scripts/ ./scripts/

USER app

# The scripts resolve data/ as <parent of scripts>/data, i.e. /app/data
# (the folder mounted by docker-compose.yml).

# Harmless default: lists the available scripts, touches no network.
# Real runs override it, e.g.:
#   docker compose --profile ingestion run --rm ingestion python scripts/index_documents.py
CMD ["python", "-c", "import pathlib; print('ingestion image ready. Scripts:'); [print(' -', p.name) for p in sorted(pathlib.Path('scripts').glob('*.py'))]"]
