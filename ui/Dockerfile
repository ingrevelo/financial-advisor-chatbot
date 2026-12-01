# =====================================================================
# Dockerfile for the UI service (Streamlit).
# =====================================================================
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Inside the Docker network the API is reached by its service name.
ENV API_URL=http://api:8000
ENV STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

EXPOSE 8501

# Streamlit serves the chat UI on port 8501.
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
