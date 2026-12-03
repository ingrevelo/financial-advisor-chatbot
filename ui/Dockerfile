# =====================================================================
# Dockerfile for the UI service (Chainlit).
# =====================================================================
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Inside the Docker network the API is reached by its service name.
ENV API_URL=http://api:8000

EXPOSE 8501

# Chainlit serves the chat UI on port 8501 (same port as before, so
# docker-compose.yml does not change).
CMD ["chainlit", "run", "app.py", "--host", "0.0.0.0", "--port", "8501", "--headless"]
