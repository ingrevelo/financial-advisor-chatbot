# =====================================================================
# Dockerfile for the UI service (Chainlit).
# =====================================================================
FROM python:3.11-slim

# No .pyc files, and logs appear immediately in `docker compose logs`.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Run as an unprivileged user. Chainlit writes at runtime (.files, config),
# so the app directory must belong to that user.
RUN useradd --create-home --uid 1000 app

COPY --chown=app:app . .
RUN chown app:app /app

USER app

# Inside the Docker network the API is reached by its service name.
ENV API_URL=http://api:8000

EXPOSE 8501

# Chainlit serves the chat UI on port 8501.
CMD ["chainlit", "run", "app.py", "--host", "0.0.0.0", "--port", "8501", "--headless"]
