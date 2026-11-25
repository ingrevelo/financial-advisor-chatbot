# =====================================================================
# Dockerfile for the UI service (Chainlit).
# NOTE: Chainlit is the PROPOSED UI framework; the choice (Chainlit /
# Streamlit / Azure demo) is still an open team decision.
# =====================================================================
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8501

# Chainlit serves the chat UI on port 8501.
CMD ["chainlit", "run", "app.py", "--host", "0.0.0.0", "--port", "8501"]
