FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY housing_navigator ./housing_navigator

EXPOSE 8080

# Serves the ADK web UI + REST API on Cloud Run's $PORT.
CMD ["sh", "-c", "adk web --host 0.0.0.0 --port ${PORT:-8080} --allow_origins 'regex:https://.*\\.run\\.app' /app"]
