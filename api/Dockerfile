# =====================================================================
# Dockerfile for the FastAPI service.
# A Dockerfile is a recipe that builds a container image: a self-contained
# box with Python + our code + dependencies, so it runs the same anywhere.
# =====================================================================
FROM python:3.11-slim

WORKDIR /app

# Install dependencies first (better layer caching: deps change less often).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the application code into the image.
COPY . .

EXPOSE 8000

# Start the API server. 0.0.0.0 makes it reachable from outside the container.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
